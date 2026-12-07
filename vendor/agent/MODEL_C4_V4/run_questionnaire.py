"""Answer a questionnaire workbook with the C4 assistant and write the answers into the same workbook.

Placeholders in the question templates ([지점], [기준일], [상류 지점], [하류 지점], [지점 A], [지점 B])
are replaced with one scenario. Each question is asked independently (conversation state is reset),
and the scenario date is the as-of date for every question, document questions included.
The existing sheets are left as they are: answers go to a new sheet, the evidence packets to another,
and a backup of the original file is written once next to it before the first change.

    .venv/bin/python run_questionnaire.py --file ../QUESTIONS/질문지_26-10-22.xlsx \
        --site CS --date 2023-06-12 --upstream CHB --downstream CS --site-a CS --site-b MGMR
"""
import argparse
import re
import shutil
import time
import warnings
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

warnings.filterwarnings("ignore")

import config
from assistant import Assistant
from c4_pipeline import server_ready
from excel_log import row_values

FONT = "Carlito"                                   # match the questionnaire's styling
TITLE_FILL, NOTE_FILL, HEAD_FILL, EVAL_FILL = "193650", "EDF5F8", "244B69", "FFF0CB"
INK = "203347"

COLUMNS = [  # (header, width, wrap)
    ("질문 ID", 9, False), ("유형", 18, True), ("질문 원문 (템플릿)", 45, True), ("실행 질문 (치환)", 45, True),
    ("의도", 10, False), ("지점", 16, True), ("기준일", 11, False), ("예측 대상일", 11, False),
    ("답변", 70, True), ("권고", 50, True), ("인용 근거", 55, True),
    ("LLM 위험 Stage", 9, False), ("LLM 경보 수준", 10, False), ("LLM 세포수 (cells/mL)", 12, False),
    ("TFT 예측값 (cells/mL)", 12, False), ("TFT Stage", 8, False),
    ("자동 검사", 9, False), ("검사 주의 내용", 45, True),
    ("실제값 (cells/mL, 평가용)", 12, False), ("실제 Stage", 8, False), ("비고", 40, True),
    ("평가: 정확성 (1-5)", 10, False), ("평가: 근거 적절성 (1-5)", 10, False), ("평가 메모", 30, True),
    ("입력 토큰", 9, False), ("출력 토큰", 9, False), ("소요 시간 (초)", 9, False),
]
EVAL = {"평가: 정확성 (1-5)", "평가: 근거 적절성 (1-5)", "평가 메모"}
HEADER_ROW = 6

JOSA = {"과": "와", "와": "와", "은": "는", "는": "는", "이": "가", "가": "가", "을": "를", "를": "를"}
WITH_BATCHIM = {"와": "과", "는": "은", "가": "이", "를": "을"}


def has_batchim(word):
    ch = word[-1]
    return "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 != 0


def fill_placeholders(template, values):
    """Replace [자리표시자] and fix the particle after it (창녕함안보과 -> 창녕함안보와)."""
    def repl(m):
        name = values.get(m.group(1))
        if name is None:
            return m.group(0)
        josa = m.group(2) or ""
        if josa:
            plain = JOSA[josa]
            josa = WITH_BATCHIM[plain] if has_batchim(name) else plain
        return name + josa
    return re.sub(r"\[([^\]]+)\]((?:과|와|은|는|이|가|을|를)(?=[\s,.?]|$))?", repl, template)


def note_for(qid, text, resp, site):
    """Flag questions the single-site C4 prototype cannot fully support."""
    sites = {c for c, m in config.SITE_META.items() if any(a in text for a in m["aliases"])}
    notes = []
    if qid.startswith("T1") and resp.intent == "site_risk":
        notes.append("현재 상태 질문: C4 답변 형식에 예측 항목이 있어, 예측 관련 자동 검사는 참고용")
    if len(sites) >= 2:
        notes.append("다지점 요청은 지원 불가로 처리하며 임의로 한 지점만 선택하지 않음")
    elif not sites and re.search(r"지점|관리지점", text):
        notes.append("다지점 질문: C4 프로토타입은 지점 하나의 근거만 제공함")
    if resp.intent == "clarify":
        notes.append("시스템이 되묻기로 응답함")
    return " / ".join(notes)


def backup(path):
    dst = path.with_name(f"{path.stem}_원본백업{path.suffix}")
    if not dst.exists():
        shutil.copy2(path, dst)
    return dst


def unique_sheet_name(wb, base):
    name, i = base[:31], 2
    while name in wb.sheetnames:
        name = f"{base[:28]}_{i}"
        i += 1
    return name


def style(cell, *, bold=False, size=10, color=INK, fill=None, wrap=False, center=False):
    cell.font = Font(name=FONT, size=size, bold=bold, color=color)
    if fill:
        cell.fill = PatternFill("solid", fgColor=fill)
    cell.alignment = Alignment(wrap_text=wrap, vertical="center" if center else "top",
                               horizontal="center" if center else None)


def create_sheets(path, answer_sheet, packet_sheet, title, scenario, notes):
    wb = load_workbook(path)
    ws = wb.create_sheet(answer_sheet)
    last = get_column_letter(len(COLUMNS))
    for row, text, fill, size, bold, height in [(1, title, TITLE_FILL, 17, True, 26), (3, scenario, NOTE_FILL, 10, False, 30),
                                                (4, notes, NOTE_FILL, 10, False, 30)]:
        ws.merge_cells(f"A{row}:{last}{row + (1 if row == 1 else 0)}")
        style(ws.cell(row, 1, text), bold=bold, size=size, color="FFFFFF" if row == 1 else INK, fill=fill, wrap=True)
        ws.row_dimensions[row].height = height
    for i, (header, width, _) in enumerate(COLUMNS, start=1):
        style(ws.cell(HEADER_ROW, i, header), bold=True, color="FFFFFF", fill=HEAD_FILL, wrap=True, center=True)
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[HEADER_ROW].height = 33
    ws.freeze_panes = f"A{HEADER_ROW + 1}"

    ps = wb.create_sheet(packet_sheet)
    for i, (header, width) in enumerate([("질문 ID", 9), ("실행 질문", 45), ("근거 패킷 (LLM 입력)", 130)], start=1):
        style(ps.cell(1, i, header), bold=True, color="FFFFFF", fill=HEAD_FILL, center=True)
        ps.column_dimensions[get_column_letter(i)].width = width
    ps.freeze_panes = "A2"
    wb.save(path)


def write_row(path, answer_sheet, packet_sheet, values, packet):
    wb = load_workbook(path)
    ws, ps = wb[answer_sheet], wb[packet_sheet]
    row = ws.max_row + 1
    for i, (header, _, wrap) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row, i, values.get(header))
        style(cell, wrap=wrap, fill=EVAL_FILL if header in EVAL else None)
        if isinstance(values.get(header), (int, float)) and "cells" in header:
            cell.number_format = "#,##0"
    if packet:
        ps.append([values["질문 ID"], values["실행 질문 (치환)"], packet[:32_000]])
        for c in ps[ps.max_row]:
            style(c, wrap=True)
    wb.save(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--file", required=True)
    ap.add_argument("--sheet", default="전체질문_60")
    ap.add_argument("--site", required=True, help="[지점] 코드")
    ap.add_argument("--date", required=True, help="[기준일]이자 모든 질문의 as-of 날짜")
    ap.add_argument("--upstream", help="[상류 지점] 코드")
    ap.add_argument("--downstream", help="[하류 지점] 코드")
    ap.add_argument("--site-a", help="[지점 A] 코드")
    ap.add_argument("--site-b", help="[지점 B] 코드")
    ap.add_argument("--ids", nargs="*", help="일부 질문만 (예: T1-01 T4-03)")
    ap.add_argument("--policy", default="strict", choices=["strict"])
    args = ap.parse_args()

    path = Path(args.file).resolve()
    if not server_ready():
        raise SystemExit(f"Ollama 서버가 꺼져 있습니다: ~/ollama/start_ollama.sh &")
    name = lambda code: config.SITE_META[code]["name"] if code else None
    values = {"지점": name(args.site), "기준일": args.date, "상류 지점": name(args.upstream),
              "하류 지점": name(args.downstream), "지점 A": name(args.site_a), "지점 B": name(args.site_b)}

    src = load_workbook(path, read_only=True)[args.sheet]
    questions = [(r[0], r[1], r[2]) for r in src.iter_rows(min_row=HEADER_ROW + 1, max_col=3, values_only=True)
                 if r[0] and r[1] and (not args.ids or r[0] in args.ids)]

    print(f"백업: {backup(path)}")
    stamp = datetime.strptime(args.date, "%Y-%m-%d").strftime("%y%m%d")
    short = config.SITE_META[args.site]["name"].split()[-1]
    wb = load_workbook(path)
    answer_sheet = unique_sheet_name(wb, f"답변_C4_{short}_{stamp}")
    packet_sheet = unique_sheet_name(wb, f"근거_C4_{short}_{stamp}")
    scenario = (f"시나리오: [지점]={values['지점']}({args.site}), [기준일]={args.date}, "
                f"[상류 지점]={values['상류 지점']}, [하류 지점]={values['하류 지점']}, "
                f"[지점 A]={values['지점 A']}, [지점 B]={values['지점 B']}. "
                f"조건 C4 · {config.LLM_MODEL} · 임베딩 {config.EMBED_MODEL} · 누출 필터 {args.policy} · "
                f"실행 {datetime.now():%Y-%m-%d %H:%M}")
    notes = ("모든 질문은 대화 상태를 초기화한 뒤 독립적으로 질의했고, 기준일이 없는 질문도 위 기준일을 as-of로 사용함. "
             "TFT 예측값은 잠정값(MODEL_C4_V2/README 문제 1). 실제값은 평가용으로 LLM에 제공되지 않음. "
             "노란 열은 평가자가 입력. 원본 시트는 변경하지 않았고, 원본 파일은 '_원본백업'으로 보관함.")
    create_sheets(path, answer_sheet, packet_sheet, f"C4 답변 | {values['지점']} · 기준일 {args.date}", scenario, notes)

    bot = Assistant(policy=args.policy, show_truth=True)
    bot.default_asof = args.date
    total = len(questions)
    for n, (qid, template, qtype) in enumerate(questions, start=1):
        text = fill_placeholders(template, values)
        bot.reset()
        start = time.time()
        resp = bot.ask(text, progress=lambda s: None)
        seconds = round(time.time() - start, 1)
        v = row_values(text, resp, args.policy)
        rec = resp.data.get("record", {})
        f = rec.get("evidence", {}).get("forecast")
        site = resp.data.get("site")
        row = {
            "질문 ID": qid, "유형": qtype, "질문 원문 (템플릿)": template, "실행 질문 (치환)": text,
            "의도": resp.intent, "지점": f"{name(site)} ({site})" if site else None,
            "기준일": v.get("기준일"), "예측 대상일": v.get("예측 대상일"),
            "답변": v.get("답변"), "권고": v.get("권고"), "인용 근거": v.get("인용 근거"),
            "LLM 위험 Stage": v.get("LLM 위험 Stage"), "LLM 경보 수준": v.get("LLM 경보 수준"),
            "LLM 세포수 (cells/mL)": v.get("LLM 세포수 (cells/mL)"),
            "TFT 예측값 (cells/mL)": v.get("TFT 예측값 (cells/mL)"),
            "TFT Stage": v.get("TFT Stage"), "자동 검사": v.get("자동 검사"), "검사 주의 내용": v.get("검사 주의 내용"),
            "실제값 (cells/mL, 평가용)": v.get("실제값 (cells/mL, 평가용)"), "실제 Stage": v.get("실제 Stage"),
            "비고": note_for(qid, text, resp, site), "입력 토큰": v.get("입력 토큰"), "출력 토큰": v.get("출력 토큰"),
            "소요 시간 (초)": seconds,
        }
        packet = rec.get("packet") or resp.data.get("packet")
        write_row(path, answer_sheet, packet_sheet, row, packet)
        print(f"[{n:2d}/{total}] {qid} {resp.intent:9s} {seconds:5.1f}s 검사 {row['자동 검사'] or '-':3s} {row['비고']}",
              flush=True)
    print(f"완료: {path} 의 '{answer_sheet}', '{packet_sheet}' 시트")


if __name__ == "__main__":
    main()
