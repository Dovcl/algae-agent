"""Validate the forecast service against the original evaluation.

1. Reproduction: rerun the 2023 test exactly as CODE/TFT_TL_PLOT.py does (Kalman on the full
   series) and compare R2 / stage accuracy with MODEL3_LOC_final_results.csv.
2. Leak test: an as-of forecast must not change when the target week's observed values change.
3. As-of vs batch: compare as-of forecasts (data up to t only) with the batch evaluation.
"""
import argparse

import numpy as np
import pandas as pd
from sklearn.metrics import r2_score

import config
import forecast_service as fs


def evaluate_2023(site):
    df = fs.load_site_csv(site)
    feat = fs.prepare_features(df)
    X_test = feat["X"].truncate(before="2023-01-01", after="2023-12-31")
    y_test = fs.log10_1p(feat["y"].truncate(before="2023-01-01", after="2023-12-31")).values.flatten()
    flags = feat["flags"].truncate(before="2023-01-01", after="2023-12-31")[feat["out_var"]].values
    Xs = fs.scale(feat, X_test)

    n = config.INPUT_SEQUENCE + config.OUTPUT_SEQUENCE
    windows = [Xs.values[i:i + n] for i in range(len(Xs) - n + 1)]
    targets, target_flags, dates = y_test[n - 1:], flags[n - 1:], Xs.index[n - 1:]
    model, _ = fs.load_model(site)
    pred = np.maximum(fs.predict_log(model, windows)[:, 1], 0)

    real = target_flags == 0
    stage = lambda v: np.array([fs.classify_stage(x) for x in v])
    return {
        "r2": r2_score(targets[real], pred[real]),
        "stage_acc": (stage(targets[real]) == stage(pred[real])).mean(),
        "pred": pd.Series(pred, index=dates),
    }


def leak_test(site, asof):
    base = fs.forecast_asof(site, asof)["q_log10"]
    df = fs.load_site_csv(site)
    target = df.index[df.index > pd.Timestamp(asof)][0]
    original = df.loc[target].copy()
    cols = [c for c in df.columns if "Forecast" not in c]
    try:
        df.loc[target, cols] = original[cols] * 100   # absurd "future" observations
        perturbed = fs.forecast_asof(site, asof)["q_log10"]
    finally:
        df.loc[target] = original                       # load_site_csv is cached; restore it
    return base == perturbed, base, perturbed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="CGB")
    ap.add_argument("--dates", nargs="+", default=["2023-07-31", "2023-08-07", "2023-08-14"])
    args = ap.parse_args()

    ref = pd.read_csv(config.TFT_RESULTS_CSV, encoding="utf-8-sig").set_index("Location")
    row = ref.loc[f"{args.site}_final"]
    ev = evaluate_2023(args.site)
    print(f"[1] {args.site} 2023 reproduction: R2 {ev['r2']:.4f} (reported {row['R2']:.4f}), "
          f"stage acc {ev['stage_acc']:.4f} (reported {row['Stage_Accuracy']:.4f})")

    same, base, pert = leak_test(args.site, args.dates[0])
    print(f"[2] leak test as of {args.dates[0]}: unchanged={same} {base} vs {pert}")

    print("[3] as-of vs batch (log10 cells, q0.5):")
    for d in args.dates:
        f = fs.forecast_asof(args.site, d)
        batch = ev["pred"].get(pd.Timestamp(f["target_date"]), float("nan"))
        print(f"    as of {d} -> {f['target_date']}: as-of {f['q_log10']['q0.5']:.3f}, batch {batch:.3f}, "
              f"stage {f['stage']}, cells q0.5 {f['q_cells']['q0.5']:,}")


if __name__ == "__main__":
    main()
