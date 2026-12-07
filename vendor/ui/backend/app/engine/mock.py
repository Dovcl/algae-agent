"""화면 개발용 가짜 엔진.

실제 MODEL_C4_V2가 돌려주는 필드 구조(intent, record.status, presentation.sections,
evidence_text)를 흉내 낸다. 수치는 지점·날짜로 만든 가짜 값이며 실제 관측·예측이 아니다.
"""

import hashlib
import re
import threading
import time
from datetime import date, timedelta
from typing import Any

from app.engine.base import EngineError, EngineReply, Progress

RULE = "─" * 40
ALERT = "조류경보제 운영지점 (상수원 구간)"
WEIR = "조류관찰지점 (보, 조류경보 발령 지점 아님)"

# (코드, 이름, 수계, 지점 유형, 별칭)
SITES: list[tuple[str, str, str, str, list[str]]] = [
    ("MSDG", "한강 미사대교", "한강", ALERT, ["미사대교"]),
    ("GDDG", "한강 강동대교", "한강", ALERT, ["강동대교"]),
    ("GJG", "한강 광진교", "한강", ALERT, ["광진교"]),
    ("JSCG", "한강 잠실철교", "한강", ALERT, ["잠실철교"]),
    ("SJB", "상주보", "낙동강", WEIR, ["상주보"]),
    ("NDB", "낙단보", "낙동강", WEIR, ["낙단보"]),
    ("GMB", "구미보", "낙동강", WEIR, ["구미보"]),
    ("HP", "낙동강 해평", "낙동강", ALERT, ["해평"]),
    ("CGB", "칠곡보", "낙동강", WEIR, ["칠곡보"]),
    ("GJGRB", "강정고령보", "낙동강", WEIR, ["강정고령보"]),
    ("GJGR", "낙동강 강정·고령", "낙동강", ALERT, ["강정·고령"]),
    ("DSB", "달성보", "낙동강", WEIR, ["달성보"]),
    ("HCB", "합천창녕보", "낙동강", WEIR, ["합천창녕보"]),
    ("CHB", "창녕함안보", "낙동강", WEIR, ["창녕함안보", "함안보"]),
    ("CS", "낙동강 칠서", "낙동강", ALERT, ["칠서"]),
    ("MGMR", "낙동강 물금·매리", "낙동강", ALERT, ["물금·매리", "물금매리", "물금", "매리"]),
    ("SCB", "승촌보", "영산강", WEIR, ["승촌보"]),
    ("JSB", "죽산보", "영산강", WEIR, ["죽산보"]),
    ("SaJB", "세종보", "금강", WEIR, ["세종보"]),
    ("GJB", "공주보", "금강", WEIR, ["공주보"]),
    ("BJB", "백제보", "금강", WEIR, ["백제보"]),
]
COLUMNS = ["Cyanocell", "WT", "Chla", "TN", "TP", "WL", "Discharge", "Temp", "Prec"]
NAMES = {code: name for code, name, *_ in SITES}
KINDS = {code: kind for code, _, _, kind, _ in SITES}
ALIASES = sorted(
    ((alias, code) for code, _, _, _, aliases in SITES for alias in aliases),
    key=lambda x: -len(x[0]),
)
VARIABLES = [  # (질문 단어, 표시 이름, 단위, 등록 여부)
    (r"유해남조류|남조류|세포수", "유해남조류 세포수", "cells/mL", True),
    (r"수온", "수온", "℃", True),
    (r"총인|TP", "총인(TP)", "mg/L", True),
    (r"총질소|TN", "총질소(TN)", "mg/L", True),
    (r"클로로필|Chl", "클로로필-a", "mg/m³", True),
    (r"용존산소|DO", "용존산소", "mg/L", False),
]
DATE_RES = [
    re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})"),
    re.compile(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일"),
]
WATER = re.compile(r"녹조|조류|남조|수질|관측|예측|조치|대응|수온|총인|총질소|세포수|지점|경보")


def fake(*key: Any, low: float = 0, high: float = 1) -> float:
    h = int(hashlib.md5("|".join(map(str, key)).encode()).hexdigest()[:8], 16)
    return low + (high - low) * (h / 0xFFFFFFFF)


def fmt(v: float, digits: int = 0) -> str:
    return f"{v:,.{digits}f}"


def find_site(text: str) -> str | None:
    for alias, code in ALIASES:
        if alias in text:
            return code
    return None


def find_date(text: str) -> str | None:
    for r in DATE_RES:
        m = r.search(text)
        if m:
            try:
                return date(*map(int, m.groups())).isoformat()
            except ValueError:
                return None
    return None


def stage(cells: float) -> str:
    if cells >= 1_000_000:
        return "조류대발생"
    if cells >= 10_000:
        return "경계"
    if cells >= 1_000:
        return "관심"
    return "해당 없음"


class MockEngine:
    name = "mock"

    def __init__(self, delay: float = 0.6):
        self.delay = delay
        self.state: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.counter = 0

    # --- 계약 ---------------------------------------------------------------
    def open(self, session_id: str) -> None:
        self.state[session_id] = {"pending": None, "last": None}

    def close(self, session_id: str) -> None:
        self.state.pop(session_id, None)

    def sites(self) -> list[dict[str, Any]]:
        return [
            {"code": c, "name": n, "river": r, "kind": k, "aliases": a, "columns": COLUMNS} for c, n, r, k, a in SITES
        ]

    def ask(self, session_id: str, message: str, progress: Progress) -> EngineReply:
        st = self.state.setdefault(session_id, {"pending": None, "last": None})
        reply = self._ask(st, message, progress)
        # 실제 엔진의 bot.site / bot.asof처럼 되묻는 중인 요청을 먼저 본다.
        req = st["pending"] or st["last"]
        reply["context"] = (
            {"site": req["site"], "site_name": NAMES[req["site"]], "asof": req.get("asof")}
            if req and req.get("site")
            else None
        )
        return reply

    def _ask(self, st: dict[str, Any], message: str, progress: Progress) -> EngineReply:
        progress("요청 해석 중...")
        self._wait()
        if "엔진오류" in message:  # 오류 화면 확인용
            raise EngineError("llm_unavailable", "LLM 서버 연결 오류 (mock)")
        with self.lock:
            self.counter += 1
            rid = f"mock-{self.counter:04d}"
        req = self._parse(message, st)
        if req["intent"] in ("control", "out_of_scope"):
            return self._plain(req["intent"], req["text"], rid)
        missing = [q for q in self._missing(req)]
        if missing:
            st["pending"] = req
            return self._plain("clarify", "\n".join(missing), rid, questions=missing, req=req)
        st["pending"] = None
        progress("요청에 필요한 자료를 확인 중...")
        self._wait()
        if req["intent"] in ("forecast", "scenario"):
            progress("TFT 예측 입력을 준비하는 중...")
            self._wait()
        if req["intent"] == "management":
            progress("관리문서에서 근거를 찾는 중...")
            self._wait()
        reply = self._execute(req, rid)
        st["last"] = req
        return reply

    # --- 내부 ---------------------------------------------------------------
    def _wait(self) -> None:
        if self.delay:
            time.sleep(self.delay)

    def _parse(self, message: str, st: dict[str, Any]) -> dict[str, Any]:
        text = message.strip()
        site, asof = find_site(text), find_date(text)
        pct = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
        value = re.search(r"([\d,]+)\s*cells/mL", text)
        variables = [v for v in VARIABLES if re.search(v[0], text)]
        if re.fullmatch(r"(안녕|안녕하세요|하이|hi|hello)[!.~ ]*", text, re.I):
            return {
                "intent": "control",
                "text": "안녕하세요. 어느 지점의 관측값이나 예측이 궁금하신가요? 관리 조치와 조건 변경 예측도 물어보실 수 있습니다.",
            }
        if pct and re.search(r"감소|증가|낮|높|줄|늘", text):
            intent = "scenario"
        elif re.search(r"조치|대응|가정", text):
            intent = "management"
        elif re.search(r"예측|다음 ?주|7일 후", text):
            intent = "forecast"
        elif variables or (site and asof):
            intent = "observation"
        elif st["pending"] and (site or asof):  # 날짜·지점만 답한 후속 입력
            intent = st["pending"]["intent"]
            site = site or st["pending"]["site"]
            asof = asof or st["pending"]["asof"]
            return {**st["pending"], "site": site, "asof": asof}
        elif not WATER.search(text):
            return {
                "intent": "out_of_scope",
                "text": "현재 서비스는 물환경 관측·예측·조류 관리 질문만 지원합니다. 시사·스포츠·일반 상식은 지원 범위 밖입니다.",
            }
        else:
            return {
                "intent": "control",
                "text": "관측값 조회, 7일 후 유해남조류 세포수 예측, 관리 조치 안내, 조건 변경 예측을 도와드립니다. 지점과 날짜를 함께 말씀해 주세요.",
            }
        last = st["last"] or {}
        follow = intent == "scenario" and not site and last
        return {
            "intent": intent,
            "site": site or (last.get("site") if follow else None),
            "asof": asof or (last.get("asof") if follow else None),
            "variables": variables or [VARIABLES[0]],
            "change": (float(pct.group(1)), "감소" if re.search(r"감소|낮|줄", text) else "증가") if pct else None,
            "change_var": next((v for v in VARIABLES[1:5] if re.search(v[0], text)), VARIABLES[2]),
            "value": float(value.group(1).replace(",", "")) if value else None,
            "question": text,
        }

    def _missing(self, req: dict[str, Any]) -> list[str]:
        out = []
        if not req["site"]:
            out.append("어느 지점인지 알려주세요. (예: 칠서, 해평, 강정고령보)")
        if req["intent"] in ("observation", "forecast", "scenario") and not req["asof"]:
            out.append(
                "조회일 또는 예측 기준일을 알려주세요. (예: 2023-06-12)"
                if req["intent"] == "observation"
                else "예측 기준일을 알려주세요. (예: 2023-06-12)"
            )
        if req["intent"] == "management" and req["value"] is None:
            out.append("어떤 관측 상황인지 알려주세요. (예: 유해남조류 세포수 1,500 cells/mL)")
        return out

    def _plain(
        self, intent: str, text: str, rid: str, questions: list[str] | None = None, req: dict | None = None
    ) -> EngineReply:
        label = (
            "확인 필요" if intent == "clarify" else "지원 범위" if intent in ("out_of_scope", "unsupported") else "답변"
        )
        if intent == "clarify" and req and req["intent"] == "scenario" and req.get("change"):
            text = f"조건 변경 예측: {req['change_var'][1]} {fmt(req['change'][0])}% {req['change'][1]}\n" + text
        return {
            "intent": intent,
            "text": text,
            "screen_text": f"{RULE}\n[{label}]\n{text}\n{RULE}",
            "sections": None,
            "validation": {"passed": True, "scope": "No execution; existing response only."},
            "record_status": None,
            "task_status": None,
            "final_validation_passed": None,
            "engine_request_id": rid,
            "clarification_questions": questions or [],
            "reference_request_id": None,
            "evidence_text": "[상세 근거]\n이 답변은 실행 전 안내입니다. 아직 조회·예측·문서 검색 근거가 없습니다.",
            "chart": None,
            "context": None,
        }

    def _execute(self, req: dict[str, Any], rid: str) -> EngineReply:
        site, asof, intent = req["site"], req["asof"], req["intent"]
        name, kind = NAMES[site], KINDS[site]
        answer: list[str] = []
        criteria: list[str] = []
        notices = ["개발용 가짜(mock) 응답입니다. 수치는 실제 관측·예측값이 아닙니다."]
        sources: list[str] = []
        evidence: list[str] = ["[상세 근거]", "질문: " + req["question"]]
        status, tasks = "answered", {}
        chart: dict[str, Any] | None = None

        if asof and asof < "2012-01-01":
            status = "unavailable"
            tasks[intent] = "unavailable"
            answer.append(f"{name}의 {asof} 자료가 등록 관측 자료 범위(2012-01-02 이후)에 없습니다.")
            notices.append("자료가 없는 날짜를 가장 가까운 관측일로 바꾸지 않았습니다.")
        elif intent == "observation":
            tasks["observation"] = "complete"
            rows = []
            for i, (_, label, unit, registered) in enumerate(req["variables"], 1):
                if not registered:
                    status = "partial"
                    tasks["observation"] = "partial"
                    notices.append(f"{label}은(는) {name}의 등록 관측 변수가 아니라 조회하지 못했습니다.")
                    continue
                v = (
                    fake(site, asof, label, low=0.5, high=40)
                    if unit != "cells/mL"
                    else fake(site, asof, low=0, high=30000)
                )
                digits = 0 if unit == "cells/mL" else 3 if unit == "mg/L" else 1
                answer.append(f"{name}의 {asof} {label}은(는) {fmt(v, digits)} {unit}입니다. [O{i}]")
                rows.append(f"{asof} · {label}: {fmt(v, digits)} {unit} [O{i}]")
            criteria.append(f"지점: {name} · 조회일: {asof}")
            sources.append(f"{site}_total.csv")
            evidence.append("[원본 관측값]\n" + "\n".join(rows or ["조회된 행 없음"]))
        elif intent in ("forecast", "scenario"):
            tasks["forecast"] = "complete"
            target = (date.fromisoformat(asof) + timedelta(days=7)).isoformat()
            base = fake(site, asof, "f", low=200, high=25000)
            answer.append(f"{name}의 {target} 예측값은 {fmt(base)} cells/mL입니다. [F1]")
            criteria.append(f"지점: {name} · 기준일: {asof} · 예측 대상일: {target}")
            weeks = [(date.fromisoformat(asof) - timedelta(days=7 * k)).isoformat() for k in (1, 0)]
            criteria.append("입력 관측일: " + ", ".join(weeks))
            sources.append(f"F1: {name} TFT · 등록 체크포인트")
            inputs = [fake(site, w, low=100, high=20000) for w in weeks]
            evidence.append(
                f"[실제 모델 입력 F1]\n{weeks[0]} · Cyanocell: {fmt(inputs[0])}\n{weeks[1]} · Cyanocell: {fmt(inputs[1])}"
            )
            chart = {
                "kind": "forecast",
                "site": site,
                "site_name": name,
                "site_category": "조류경보지점 (상수원 구간)" if kind == ALERT else "조류관찰지점 (경보 발령 미실시)",
                "site_alert": kind == ALERT,
                "variable": "Cyanocell",
                "variable_name": "유해남조류 세포수",
                "unit": "cells/mL",
                "bands": [
                    {"from": 1_000, "label": "관심"},
                    {"from": 10_000, "label": "경계"},
                    {"from": 1_000_000, "label": "조류대발생"},
                ],
                "asof": asof,
                "input_ref": "F1",
                "observed": [
                    {"date": w, "value": v, "ref": None, "imputed": False} for w, v in zip(weeks, inputs, strict=True)
                ],
                "forecasts": [{"date": target, "value": base, "ref": "F1", "role": "base"}],
                "condition": None,
            }
            if intent == "scenario":
                tasks["scenario"] = "complete"
                amount, direction = req["change"]
                var = req["change_var"][1]
                ratio = (
                    (1 - amount / 100 * fake(site, asof, var, low=0.2, high=0.9))
                    if direction == "감소"
                    else (1 + amount / 100 * fake(site, asof, var, low=0.2, high=0.9))
                )
                changed = base * ratio
                delta = changed - base
                answer.append(f"{name}의 {target} 조건 변경 후 예측값은 {fmt(changed)} cells/mL입니다. [F2]")
                answer.append(f"기준 대비 예측값 차이: {fmt(delta)} cells/mL ({fmt(delta / base * 100, 1)}%). [C1]")
                criteria.append(
                    f"{var} {fmt(amount)}% {direction} · 최근 2주 입력 전체 · 해당 지점 · {', '.join(weeks)}"
                )
                sources.append(f"F2: {name} TFT · 조건 변경 입력")
                chart["kind"] = "scenario"
                chart["forecasts"].append({"date": target, "value": changed, "ref": "F2", "role": "changed"})
                chart["condition"] = f"{var} {fmt(amount)}% {direction}"
                evidence.append(
                    f"[계산식]\n[C1] 차이 = 조건 변경 후 − 기준 = {fmt(changed)} − {fmt(base)} = {fmt(delta)}"
                )
            notices.append("연구용 TFT 예측값이며 공식 조류경보 발령 판단이 아닙니다.")
        elif intent == "management":
            tasks["management"] = "complete"
            value = req["value"]
            band = stage(value)
            answer.append(f"{name}은(는) {kind}입니다.")
            if kind == ALERT:
                answer.append(
                    f"제시한 세포수 {fmt(value)} cells/mL는 매뉴얼 수치 구간상 '{band}' 단계 기준에 해당합니다. 공식 경보 발령은 2회 연속 채취 결과로 판단합니다. [R1]"
                )
                answer.append("관심 단계에서는 주 1회 이상 시료 채취·분석과 정수장 운영 점검을 강화합니다. [D1]")
            else:
                answer.append("조류관찰지점(보)은 조류경보 발령 지점이 아니며, 관찰 결과를 관계기관에 공유합니다. [D1]")
            criteria.append(f"가정값: {fmt(value)} cells/mL (DB 실측으로 검증된 값이 아닙니다.) [U1]")
            criteria.append(f"지점 유형: {kind}")
            criteria.append("문서 조회 기준일: " + date.today().isoformat())
            sources.append("[D1] 조류경보제 운영 매뉴얼 2025 · p.12")
            evidence.append("[문서 원문 D1]\n(mock) 관심 단계: 주 1회 이상 채수·분석, 정수 처리 강화 …")
            notices.append("가정 상황에 대한 조건부 안내이며 실제 경보 발령 이력과 같지 않습니다.")

        screen = [
            "[답변]\n" + "\n\n".join(answer),
            ("[조회 기준]\n" if intent == "observation" else "[적용 기준]\n") + "\n".join(criteria),
            "[주의·자료 한계]\n" + "\n".join("- " + n for n in notices),
            "[출처]\n" + "\n".join(sources or ["사용 가능한 원본 근거 없음"]),
            '상세 관측값·계산·문서 원문: "/근거" 입력',
        ]
        evidence.append("[인용 출처]\n" + "\n".join(sources))
        return {
            "intent": intent,
            "text": "\n".join(answer),
            "screen_text": RULE + "\n" + "\n\n".join(screen) + "\n" + RULE,
            "sections": {"answer": answer, "criteria": criteria, "notices": notices, "sources": sources},
            "validation": {"passed": True, "issues": [], "scope": "mock"},
            "record_status": status,
            "task_status": tasks,
            "final_validation_passed": True,
            "engine_request_id": rid,
            "clarification_questions": [],
            "reference_request_id": None,
            "evidence_text": RULE + "\n" + "\n\n".join(evidence) + "\n" + RULE,
            "chart": chart,
            "context": None,  # ask()에서 채운다
        }
