"""Excel recording mode: one row per question and answer in an .xlsx file.

Sheet "질문·답변" holds the question, the parsed request, TFT values, the LLM's judgement, the answer,
cited sources, automatic checks, the actual value (when /truth is on) and empty columns for human
evaluation. Sheet "근거 패킷" holds the full evidence given to the LLM for the same row number.

The workbook is reopened from disk before every append, so scores typed into the evaluation columns
while a session is running are kept (save them in Excel before asking the next question).
"""
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import config

DEFAULT_PATH = config.LOG_DIR / "qa_records_v4.xlsx"
QA_SHEET, PACKET_SHEET = "질문·답변", "근거 패킷"
MAX_CELL = 32_000                                  # Excel's cell limit is 32,767 characters

# (header, column width, wrap text, number format)
COLUMNS = [
    ("번호", 6, False, None), ("질문 (원문)", 40, True, None), ("의도", 10, False, None), ("해석된 질문", 36, True, None),
    ("지점 코드", 8, False, None), ("지점명", 15, False, None), ("지점 유형", 24, True, None),
    ("기준일", 11, False, None), ("예측 대상일", 11, False, None),
    ("TFT 예측값 (cells/mL)", 12, False, "#,##0"),
    ("TFT Stage", 8, False, None),
    ("LLM 위험 Stage", 8, False, None), ("LLM 경보 수준", 10, False, None),
    ("LLM 세포수 (cells/mL)", 12, False, "#,##0"),
    ("답변", 60, True, None), ("권고", 50, True, None), ("인용 근거", 45, True, None),
    ("자동 검사", 9, False, None), ("검사 주의 내용", 45, True, None),
    ("실제값 (cells/mL, 평가용)", 12, False, "#,##0"), ("실제 Stage", 8, False, None),
    ("평가: 정확성 (1-5)", 10, False, None), ("평가: 근거 적절성 (1-5)", 10, False, None), ("평가 메모", 30, True, None),
    ("LLM", 15, False, None), ("조건", 9, False, None), ("누출 필터", 9, False, None),
    ("입력 토큰", 9, False, "#,##0"), ("출력 토큰", 9, False, "#,##0"), ("소요 시간 (초)", 9, False, None),
    ("기록 시각", 19, False, None), ("세션", 16, False, None), ("세션 순번", 7, False, None),
    ("화면 답변 (전체)", 70, True, None),
]
HEADERS = [c[0] for c in COLUMNS]
COLUMNS += [("요청 상태", 14, False, None), ("작업별 상태", 35, True, None),
            ("실행 경로", 35, True, None), ("정규화 요청", 65, True, None), ("상세 검증 답변", 70, True, None),
            ("답변 생성 방식", 30, True, None), ("답변 생성 상태", 18, False, None), ("생성 실패 사유", 40, True, None)]
HEADERS = [c[0] for c in COLUMNS]
EVAL_HEADERS = {"평가: 정확성 (1-5)", "평가: 근거 적절성 (1-5)", "평가 메모"}
HEADER_FILL = PatternFill("solid", fgColor="DDEBF7")
EVAL_FILL = PatternFill("solid", fgColor="FFF2CC")   # columns for people to fill in


def _new_workbook(path):
    wb = Workbook()
    ws = wb.active
    ws.title = QA_SHEET
    ws.append(HEADERS)
    for i, (header, width, _, _) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True)
        cell.fill = EVAL_FILL if header in EVAL_HEADERS else HEADER_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "C2"                         # keep the header row, number and question visible
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}1"

    packets = wb.create_sheet(PACKET_SHEET)
    packets.append(["번호", "기록 시각", "실행 근거 패킷", "답변 생성 LLM 입력", "답변 생성 검증 기록"])
    for i, width in enumerate([6, 19, 120, 120, 100], start=1):
        packets.cell(row=1, column=i).font = Font(bold=True)
        packets.cell(row=1, column=i).fill = HEADER_FILL
        packets.column_dimensions[get_column_letter(i)].width = width
    packets.freeze_panes = "A2"
    wb.save(path)


def _clip(text):
    return text if text is None or len(text) <= MAX_CELL else text[:MAX_CELL] + " …(잘림, JSONL 로그 참고)"


def row_values(message, resp, policy):
    """Map one Response to {header: value}; columns that do not apply stay empty."""
    d = resp.data
    site = d.get("site")
    meta = config.SITE_META.get(site, {})
    v = {"질문 (원문)": message, "의도": resp.intent, "해석된 질문": d.get("question"),
         "지점 코드": site, "지점명": meta.get("name"), "지점 유형": meta.get("kind"), "기준일": d.get("asof"),
         "답변": resp.screen_text, "LLM": config.LLM_MODEL, "화면 답변 (전체)": resp.screen_text,
         "상세 검증 답변":resp.text}

    if d.get('request'):
        import json
        rec=d.get('record') or {};ev=rec.get('evidence') or {};f=ev.get('scenario_forecast') or ev.get('forecast') or {}
        q=f.get('q_cells',{});gt=rec.get('ground_truth') or {}
        generation=rec.get('answer_generation',{})
        v.update({'답변 생성 방식':rec.get('answer_method'),'답변 생성 상태':generation.get('status'),
                  '생성 실패 사유':generation.get('reason')})
        v.update({'요청 상태':d['request']['status'],'작업별 상태':json.dumps(rec.get('task_status',{}),ensure_ascii=False),
                  '실행 경로':rec.get('plan',{}).get('route_key'),'정규화 요청':json.dumps(d['request'],ensure_ascii=False),
                  '예측 대상일':f.get('target_date'),'TFT 예측값 (cells/mL)':q.get('q0.5'),
                  'TFT Stage':f.get('stage'),'조건':'C4_V4','누출 필터':'strict',
                  '인용 근거':'\n'.join(f'[{i}] {where}: {claim}' for i,where,claim in rec.get('generated_citations',rec.get('citations',[]))),
                  '자동 검사':('수치·인용 검증 및 LLM 의미 검토' if generation.get('status')=='generated' else '미검증 답변·부분 응답 또는 근거 직접 표시' if generation.get('status') in ('unverified','partial_response','evidence_only') else '답변 생성 실패' if generation.get('status')=='failed' else '기존 근거 검증') if rec else None,
                  '실제값 (cells/mL, 평가용)':gt.get('cells_per_mL'),'입력 토큰':rec.get('tokens',{}).get('prompt'),
                  '출력 토큰':rec.get('tokens',{}).get('output')})
        return v

    if resp.intent == "site_risk":
        from assistant import cited_sources, site_warnings
        rec = d["record"]
        f = rec["evidence"]["forecast"]
        ans = rec["answer"] or {}
        warnings = site_warnings(rec)
        gt = rec.get("ground_truth")
        v.update({
            "기준일": f["asof"], "예측 대상일": f["target_date"],
            "TFT 예측값 (cells/mL)": f["q_cells"]["q0.5"],
            "TFT Stage": f["stage"],
            "LLM 위험 Stage": ans.get("risk_stage"), "LLM 경보 수준": ans.get("alert_level"),
            "LLM 세포수 (cells/mL)": ans.get("predicted_cells_per_mL"),
            "답변": ans.get("answer", resp.text),
            "권고": "\n".join(f"{i}. {r}" for i, r in enumerate(ans.get("recommendations", []), start=1)),
            "인용 근거": "\n".join(f"[{i}] {where}: {claim}" for i, where, claim in cited_sources(rec)),
            "자동 검사": "주의" if warnings else "통과", "검사 주의 내용": "\n".join(warnings),
            "실제값 (cells/mL, 평가용)": gt["cells_per_mL"] if gt else None, "실제 Stage": gt["stage"] if gt else None,
            "조건": rec["condition"], "누출 필터": rec["leak_policy"],
            "입력 토큰": rec["tokens"]["prompt"], "출력 토큰": rec["tokens"]["output"],
        })
        if "ground_truth" in rec and gt is None:
            v["실제값 (cells/mL, 평가용)"] = "결측"
    elif resp.intent == "document":
        ans = d["answer"]
        v.update({
            "답변": ans.get("answer", resp.text),
            "인용 근거": "\n".join(f"[{i}] {where}: {claim}" for i, where, claim in d["sources"]),
            "자동 검사": "주의" if d["warnings"] else "통과", "검사 주의 내용": "\n".join(d["warnings"]),
            "조건": "문서 질의", "누출 필터": policy if d.get("asof") else "off",
            "입력 토큰": d["tokens"]["prompt"], "출력 토큰": d["tokens"]["output"],
        })
    return v


class ExcelRecorder:
    def __init__(self, path=None):
        self.path = Path(path) if path else DEFAULT_PATH
        if self.path.suffix.lower() != ".xlsx":
            self.path = self.path.with_suffix(".xlsx")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            header = [c.value for c in load_workbook(self.path, read_only=True)[QA_SHEET][1]]
            if header != HEADERS:                  # written by an older version: start a new file beside it
                self.path = self.path.with_name(f"{self.path.stem}_{datetime.now():%Y%m%d_%H%M%S}.xlsx")
        if not self.path.exists():
            _new_workbook(self.path)

    def record(self, message, resp, session, turn, policy, seconds):
        wb = load_workbook(self.path)
        ws, packets = wb[QA_SHEET], wb[PACKET_SHEET]
        number = ws.max_row                        # row 1 is the header
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        values = row_values(message, resp, policy)
        values.update({"번호": number, "기록 시각": now, "세션": session, "세션 순번": turn, "소요 시간 (초)": seconds})

        row = ws.max_row + 1
        for i, (header, _, wrap, fmt) in enumerate(COLUMNS, start=1):
            value = values.get(header)
            cell = ws.cell(row=row, column=i, value=_clip(value) if isinstance(value, str) else value)
            if isinstance(value, str):
                cell.data_type = 's'
            cell.alignment = Alignment(wrap_text=wrap, vertical="top")
            if fmt and isinstance(value, (int, float)):
                cell.number_format = fmt
            if header in EVAL_HEADERS:
                cell.fill = EVAL_FILL
        packet = resp.data.get("record", {}).get("packet") or resp.data.get("packet")
        if packet:
            import json
            generation=resp.data.get('record',{}).get('answer_generation',{})
            packets.append([number, now, _clip(packet),
                            _clip(json.dumps(generation.get('context',{}),ensure_ascii=False)),
                            _clip(json.dumps({k:v for k,v in generation.items() if k!='context'},ensure_ascii=False))])
            packets.cell(row=packets.max_row, column=3).alignment = Alignment(wrap_text=True, vertical="top")
        wb.save(self.path)
        return f"{self.path.name} {number}번"
