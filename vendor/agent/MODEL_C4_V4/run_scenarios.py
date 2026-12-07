"""Append what-if scenario questions (scenarios.py) to an existing answer sheet and record the answers.

For each question the TFT inputs are changed as the scenario says, the TFT forecasts again, and the
C4 assistant explains the change from the baseline forecast with document evidence.
Rows are written by header name, so columns added by hand (e.g. 피드백, 올바른 답변) are kept, and each
new row copies the formatting of the sheet's last row. A backup is written once before the first change.

    .venv/bin/python run_scenarios.py --file ../QUESTIONS/질문지_26-10-22_답변완_26-10-22.xlsx \
        --sheet 답변_C4_칠서_230612 --packet-sheet 근거_C4_칠서_230612 --site CS --date 2023-06-12
"""
import json
import argparse
import copy
import shutil
import time
import warnings
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

warnings.filterwarnings("ignore")

import c4_pipeline as c4
import config
from assistant import cited_sources, site_warnings
from rag_index import Index
from run_questionnaire import HEADER_ROW, fill_placeholders
from scenarios import QUESTIONS

EXTRA = [("시나리오 가정", 45), ("기준 TFT 예측값 (cells/mL)", 12), ("시나리오 예측값 변화 (%)", 10)]
NOTE = "가정 상황(시나리오): 실제값과 직접 비교할 수 없음. TFT 입력 민감도이며 인과효과가 아님."


def header_map(ws):
    return {ws.cell(HEADER_ROW, c).value: c for c in range(1, ws.max_column + 1) if ws.cell(HEADER_ROW, c).value}


def ensure_extra_columns(ws):
    cols = header_map(ws)
    for name, width in EXTRA:
        if name not in cols:
            c = ws.max_column + 1
            ws.cell(HEADER_ROW, c, name)._style = copy.copy(ws.cell(HEADER_ROW, cols["비고"])._style)
            ws.column_dimensions[get_column_letter(c)].width = width
            cols[name] = c
    return cols


def last_data_row(ws):
    r = ws.max_row
    while r > HEADER_ROW and not ws.cell(r, 1).value:
        r -= 1
    return r


def row_for(qid, qtype, template, text, rec, seconds):
    ev, ans = rec["evidence"], rec["answer"] or {}
    base, scn = ev.get("forecast"), ev.get("scenario_forecast")
    if not base or not scn:
        return {"질문 ID":qid,"유형":qtype,"실행 질문 (치환)":text,"답변":rec["display_text"],"시나리오 가정":json.dumps(rec.get("scenario",[]),ensure_ascii=False),"소요 시간 (초)":seconds,"자동 검사":"실행 불가"}
    warnings_ = site_warnings(rec)
    m0, m1 = base["q_cells"]["q0.5"], scn["q_cells"]["q0.5"]
    return {
        "질문 ID": qid, "유형": qtype, "질문 원문 (템플릿)": template, "실행 질문 (치환)": text, "의도": "scenario",
        "지점": f"{config.SITE_META[rec['site']]['name']} ({rec['site']})", "기준일": base["asof"],
        "예측 대상일": scn["target_date"], "답변": ans.get("answer"),
        "권고": "\n".join(f"{i}. {r}" for i, r in enumerate(ans.get("recommendations", []), start=1)),
        "인용 근거": "\n".join(f"[{i}] {where}: {claim}" for i, where, claim in cited_sources(rec)),
        "LLM 위험 Stage": ans.get("risk_stage"), "LLM 경보 수준": ans.get("alert_level"),
        "LLM 세포수 (cells/mL)": ans.get("predicted_cells_per_mL"),
        "TFT 예측값 (cells/mL)": m1,
        "TFT Stage": scn["stage"], "자동 검사": "주의" if warnings_ else "통과", "검사 주의 내용": "\n".join(warnings_),
        "비고": NOTE, "입력 토큰": rec["tokens"]["prompt"], "출력 토큰": rec["tokens"]["output"], "소요 시간 (초)": seconds,
        "시나리오 가정": json.dumps(scn["scenario"],ensure_ascii=False), "기준 TFT 예측값 (cells/mL)": m0,
        "시나리오 예측값 변화 (%)": round((m1 / m0 - 1) * 100, 1) if m0 else None,
    }


def write(path, sheet, packet_sheet, values, packet):
    wb = load_workbook(path)
    ws, ps = wb[sheet], wb[packet_sheet]
    cols = ensure_extra_columns(ws)
    src, row = last_data_row(ws), last_data_row(ws) + 1
    for name, c in cols.items():
        cell = ws.cell(row, c, values.get(name))
        cell._style = copy.copy(ws.cell(src, c)._style)          # same look as the rows above
        if isinstance(values.get(name), (int, float)) and "cells" in name:
            cell.number_format = "#,##0"
    psrc = ps.max_row
    ps.append([values["질문 ID"], values["실행 질문 (치환)"], packet[:32_000]])
    for c in range(1, 4):
        ps.cell(ps.max_row, c)._style = copy.copy(ps.cell(psrc, c)._style)
    wb.save(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--file", required=True)
    ap.add_argument("--sheet", required=True)
    ap.add_argument("--packet-sheet", required=True)
    ap.add_argument("--site", required=True)
    ap.add_argument("--date", required=True)
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--policy", default="strict", choices=["strict"])
    args = ap.parse_args()
    if not c4.server_ready():
        raise SystemExit("Ollama 서버가 꺼져 있습니다: ~/ollama/start_ollama.sh &")

    path = Path(args.file).resolve()
    backup = path.with_name(f"{path.stem}_시나리오추가전백업{path.suffix}")
    if not backup.exists():
        shutil.copy2(path, backup)
    print(f"백업: {backup}")

    index, name = Index(), config.SITE_META[args.site]["name"]
    todo = [q for q in QUESTIONS if not args.ids or q[0] in args.ids]
    for n, (qid, qtype, template, changes) in enumerate(todo, start=1):
        text = fill_placeholders(template, {"지점": name})
        start = time.time()
        rec = c4.run(args.site, args.date, text, policy=args.policy, index=index, scenario=changes)
        values = row_for(qid, qtype, template, text, rec, round(time.time() - start, 1))
        write(path, args.sheet, args.packet_sheet, values, rec["packet"])
        print(f"[{n}/{len(todo)}] {qid} {rec['status']} {values['소요 시간 (초)']}s", flush=True)
    print(f"완료: {path} '{args.sheet}' 시트에 {len(todo)}행 추가")


if __name__ == "__main__":
    main()
