"""TFT forecast service: next-week cyanobacteria forecast for a site, using only data up to an as-of date.

Preprocessing reproduces CODE/TFT_TL_PLOT.py: Kalman-filter gap filling, log10(1+x) on the
target, MinMaxScaler fitted on rows up to 2021-12-31, season as a static covariate, and a
3-row window (2 past weeks + the target week, whose only usable inputs are Forecast_* columns).

Faithful quirk: like the training and evaluation code, the scaled frame puts the Cyanocell
column first while the model's stored col_to_idx keeps the CSV order. The models were trained
this way, so it is reproduced unchanged here.
"""
import sys
from functools import lru_cache

import numpy as np
import pandas as pd
import torch
from pykalman import KalmanFilter
from sklearn.preprocessing import LabelEncoder, MinMaxScaler

import config
import tft_defs


def register_tft_classes():
    """The .pt files pickle classes from __main__; expose ours there before torch.load."""
    main = sys.modules["__main__"]
    for name in ("GLU", "TemporalLayer", "GatedResidualNetwork", "VariableSelectionNetwork",
                 "ScaledDotProductAttention", "InterpretableMultiHeadAttention", "QuantileLoss", "TFT"):
        setattr(main, name, getattr(tft_defs, name))


def river_of(site):
    for river, sites in config.SITES.items():
        if site in sites:
            return river
    raise KeyError(f"No final TFT model for site '{site}'. Available: {config.SITES}")


@lru_cache(maxsize=None)
def load_site_csv(site):
    river = river_of(site)
    path = config.DATA_DIR / river / f"{site}_{river.lower()}_total.csv"
    df = pd.read_csv(path, encoding="cp949", index_col="Date")
    df.index = pd.to_datetime(df.index).normalize()
    return df.sort_index()


@lru_cache(maxsize=None)
def load_model(site):
    torch.set_num_threads(config.TFT_CPU_THREADS)
    register_tft_classes()
    files = sorted((config.PICKLE_DIR / river_of(site) / f"{site}_final").glob("*.pt"))
    if len(files) != 1:
        raise FileNotFoundError(f"Expected one .pt for {site}, found {len(files)}")
    model = torch.load(files[0], map_location="cpu", weights_only=False)
    model.device = torch.device("cpu")
    model.eval()
    return model, files[0].name


# ---- preprocessing (same steps as CODE/TFT_TL_PLOT.py) ----

def log10_1p(x):
    return np.log10(1 + x)


def inverse_log10_1p(x):
    return 10 ** np.clip(x, a_min=None, a_max=8) - 1


def classify_stage(value):
    for stage, bound in enumerate(config.STAGE_BOUNDS_LOG10):
        if value < bound:
            return stage
    return len(config.STAGE_BOUNDS_LOG10)


def filter_columns(df, variables):
    return df[[col for col in df.columns if any(var in col for var in variables)]]


def kalman_filter_interpolation(df):
    df_copy = df.copy()
    flags = pd.DataFrame(0, index=df_copy.index, columns=df_copy.columns)
    for column in df_copy.columns:
        values = df_copy[column].values.astype(float)
        if np.isnan(values).any():
            masked = np.ma.masked_invalid(values)
            kf = KalmanFilter(initial_state_mean=np.nanmean(values), n_dim_obs=1,
                              transition_matrices=[1], observation_matrices=[1],
                              transition_covariance=np.eye(1), observation_covariance=np.eye(1))
            kf = kf.em(masked, n_iter=10)
            filled, _ = kf.smooth(masked)
            df_copy[column] = np.where(np.isnan(values), filled.flatten(), values)
            flags[column] = np.where(np.isnan(values), 1, 0)
    return df_copy, flags


def prepare_features(df):
    """Kalman fill, season encoding and a scaler fitted on the training period."""
    filled, flags = kalman_filter_interpolation(df)
    temp_df2 = filter_columns(filled, config.INPUT_VARIABLES).copy()
    flags_df = filter_columns(flags, config.INPUT_VARIABLES)
    temp_df2["season"] = ["여름" if m in [6, 7, 8, 9, 10] else "이외" for m in temp_df2.index.month]

    transform_df = temp_df2.copy()
    encoder = LabelEncoder().fit(transform_df["season"].apply(str).values)
    transform_df["season"] = encoder.transform(transform_df["season"].apply(str))

    columns = [col for col in temp_df2.columns if col != "date"]
    out_var = [col for col in temp_df2.columns if "Cyanocell" in col][0]
    X = transform_df[columns]
    y = transform_df[[out_var]]
    real_columns = [col for col in X.columns if any(var in col for var in config.INPUT_VARIABLES)]
    other_columns = [col for col in X.columns if col not in real_columns]

    train_real = X.truncate(after=config.TRAIN_END)[real_columns].copy()
    train_real[out_var] = log10_1p(train_real[out_var])
    scaler = MinMaxScaler().fit(train_real)
    return {"X": X, "y": y, "flags": flags_df, "out_var": out_var,
            "real": real_columns, "other": other_columns, "scaler": scaler}


def scale(feat, X_part):
    real = X_part[feat["real"]].copy()
    real[feat["out_var"]] = log10_1p(real[feat["out_var"]])
    scaled = pd.DataFrame(feat["scaler"].transform(real), index=real.index, columns=feat["real"])
    Xs = pd.concat([scaled, X_part[feat["other"]]], axis=1)
    if config.TFT_COLUMN_ORDER == "csv":
        return Xs[list(X_part.columns)]
    cols = [feat["out_var"]] + [col for col in Xs.columns if col != feat["out_var"]]
    return Xs[cols]


def predict_log(model, windows):
    """windows: (n, 3, n_features) -> (n, 3) quantile predictions in log10(1+cells)."""
    with torch.no_grad():
        out = model(torch.tensor(np.asarray(windows), dtype=torch.float32))
    return out[:, 0, :].numpy()


def predict_one(model, window):
    """Predict a single window the way it behaves inside an evaluation batch.

    TFT.get_mask builds its attention mask from the batch size, so only the first two samples of
    a batch get a causal mask and every later sample gets uniform attention. Training and the 2023
    evaluation therefore saw almost only the uniform case; placing the window third reproduces it.
    """
    return predict_log(model, [window, window, window])[-1]


# ---- scenarios: change model inputs and forecast again ----

# key: (label, unit, column prefix, rows changed). "past" = the two observed input weeks,
# "future" = the target week (only Forecast_* columns are used there).
SCENARIO_VARIABLES = {
    "TP": ("총인(TP)", "mg/L", "TP_", "past"),
    "TN": ("총질소(TN)", "mg/L", "TN_", "past"),
    "WT": ("수온", "°C", "WT_", "past"),
    "Chla": ("클로로필-a", "mg/m³", "Chla_", "past"),
    "Cyanocell": ("유해남조류 세포수(관측)", "cells/mL", "Cyanocell_", "past"),
    "Temp": ("기온(관측)", "°C", "Temp_", "past"),
    "Forecast_Temp": ("예측 대상 주 예보 최고기온", "°C", "Forecast_Temp_", "future"),
    "Prec": ("강수량", "mm", "Prec_", "past"),
    "Discharge": ("방류량(상류·지점)", "", "Discharge_", "past"),
    "WL": ("수위(상류·지점)", "m", "WL_", "past"),
}


def describe_change(p):
    label, unit = SCENARIO_VARIABLES[p["var"]][:2]
    v = p["value"]
    if p["op"] == "mul":
        return f"{label} {(v - 1) * 100:+.0f}%"
    if p["op"] == "add":
        return f"{label} {v:+g}{unit}"
    return f"{label} = {v:g}{unit}"


def apply_changes(X, changes):
    """Apply scenario changes to the unscaled 3-row input window (2 past weeks + target week)."""
    X = X.copy()
    past, future = X.index[:config.INPUT_SEQUENCE], X.index[config.INPUT_SEQUENCE:]
    changed = []
    for p in changes:
        prefix, rows = SCENARIO_VARIABLES[p["var"]][2], SCENARIO_VARIABLES[p["var"]][3]
        cols = [c for c in X.columns if c.startswith(prefix)]
        idx = past if rows == "past" else future
        values = X.loc[idx, cols].astype(float)
        values = {"mul": values * p["value"], "add": values + p["value"], "set": values * 0 + p["value"]}[p["op"]]
        if p["var"] not in ("WT", "Temp", "Forecast_Temp"):
            values = values.clip(lower=0)              # concentrations, flows and counts cannot go negative
        X.loc[idx, cols] = values
        changed += cols
    return X, changed


# ---- as-of forecast used by C4 ----

def forecast_asof(site, asof, changes=None):
    """Forecast the week after `asof` using only rows dated <= asof.

    The target week's observed columns are masked before preprocessing; only its
    Forecast_* columns (weather forecasts known in advance) are kept.
    `changes` (scenario) alters the input window after gap filling and before scaling, e.g.
    [{"var": "TP", "op": "mul", "value": 1.1}] for TP +10% in the two observed input weeks.
    """
    df = load_site_csv(site)
    asof = pd.Timestamp(asof).normalize()
    past = df[df.index <= asof]
    later = df[df.index > asof]
    if len(past) < config.INPUT_SEQUENCE or later.empty:
        raise ValueError(f"{site}: need {config.INPUT_SEQUENCE} weeks up to {asof.date()} and one week after "
                         f"(data covers {df.index.min().date()}~{df.index.max().date()})")
    t0, target = past.index[-1], later.index[0]

    future = later.iloc[[0]].copy()
    observed_cols = [c for c in future.columns if "Forecast" not in c]
    future[observed_cols] = np.nan
    window_df = pd.concat([past, future])

    feat = prepare_features(window_df)
    n = config.INPUT_SEQUENCE + config.OUTPUT_SEQUENCE
    X_window = feat["X"].iloc[-n:]
    changed, out_of_range = [], []
    if changes:
        X_window, changed = apply_changes(X_window, changes)
    window = scale(feat, X_window)
    for col in dict.fromkeys(changed):                 # scaled outside 0~1 = beyond the 2012-2021 training range
        v = window[col].iloc[:config.INPUT_SEQUENCE] if "Forecast" not in col else window[col].iloc[config.INPUT_SEQUENCE:]
        if (v > 1 + 1e-6).any() or (v < -1e-6).any():
            out_of_range.append(f"{col} (정규화 {v.min():.2f}~{v.max():.2f})")
    model, model_file = load_model(site)
    raw = predict_one(model, window.values)
    q = np.sort(np.maximum(raw, 0))           # clip like the evaluation code; sort guards quantile crossing

    out_var = feat["out_var"]
    encoder_rows = window.index[:config.INPUT_SEQUENCE]
    forecast_cols = [c for c in df.columns if "Forecast" in c]
    # The model reads inputs by position; name differences show where the CSV no longer matches training.
    trained_cols = [c for c in model.col_to_idx if c != "season"]
    mismatch = [f"모델 {m} ↔ CSV {c}" for m, c in zip(trained_cols, df.columns) if m != c]
    return {
        "site": site,
        "river": river_of(site),
        "asof": str(asof.date()),
        "last_obs_week": str(t0.date()),
        "target_date": str(target.date()),
        "model_file": model_file,
        "q_log10": dict(zip(["q0.2", "q0.5", "q0.8"], np.round(q, 3).tolist())),
        "q_cells": dict(zip(["q0.2", "q0.5", "q0.8"], np.round(inverse_log10_1p(q)).astype(int).tolist())),
        "quantiles_crossed": bool(not np.all(np.diff(raw) >= 0)),
        "stage": classify_stage(q[1]),
        "encoder_weeks": [{"date": str(d.date()), "cyanocell_imputed": bool(feat["flags"].loc[d, out_var])}
                          for d in encoder_rows],
        "known_future_inputs": {c: round(float(df.loc[target, c]), 2) for c in forecast_cols},
        "input_mismatch": mismatch,
        "scenario": [describe_change(p) for p in changes or []],
        "scenario_out_of_range": out_of_range,
    }


if __name__ == "__main__":
    import argparse
    import json
    ap = argparse.ArgumentParser(description="As-of TFT forecast for one site")
    ap.add_argument("--site", required=True)
    ap.add_argument("--date", required=True, help="as-of date, YYYY-MM-DD")
    args = ap.parse_args()
    print(json.dumps(forecast_asof(args.site, args.date), ensure_ascii=False, indent=2))
