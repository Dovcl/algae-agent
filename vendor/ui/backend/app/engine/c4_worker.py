"""MODEL_C4_V2 엔진을 감싸는 작업자. 엔진의 Python으로 실행한다.

    <엔진 venv>/bin/python -B c4_worker.py <MODEL_C4_V2 경로>

이 파일은 표준 라이브러리만 쓴다. 엔진 의존성(numpy 2.x, pandas 3.x 등)을
앱 서버 venv에 섞지 않으려고 엔진을 별도 프로세스로 띄운다.

프로토콜: 한 줄에 JSON 하나.
  입력  {"id": 1, "op": "open"|"ask"|"close"|"sites"|"ping", "session": "...", "message": "..."}
  출력  {"id": 1, "type": "progress", "message": "..."}  (0개 이상)
        {"id": 1, "type": "result", "ok": true, "data": {...}}
        {"id": 1, "type": "result", "ok": false, "kind": "...", "error": "..."}

대화(session)마다 Assistant 하나를 두고, 모델·인덱스 자원은 이 프로세스 하나가 공유한다.
"""

import json
import os
import re
import sys
import traceback
import urllib.error

# 엔진이 print()로 쓰는 내용이 프로토콜 줄과 섞이지 않게 stdout을 따로 잡아 둔다.
_out = sys.stdout
sys.stdout = sys.stderr


def send(obj):
    _out.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")
    _out.flush()


def reply_of(bot, response):
    data = response.data or {}
    request = data.get("request") or {}
    record = data.get("record") or {}
    presentation = data.get("presentation") or {}
    generation = record.get("answer_generation") or {}
    evidence = generation.get("context") or {}
    has_evidence = bool(record.get("evidence") or data.get("reference_request_id"))
    if generation.get("status") in ("partial_response", "unverified", "evidence_only"):
        has_evidence = bool(evidence.get("facts") or evidence.get("documents"))
    return {
        "intent": response.intent,
        "text": response.text,
        "screen_text": response.screen_text,
        "sections": presentation.get("sections"),
        "validation": presentation.get("validation") or {},
        "record_status": record.get("status"),
        "task_status": record.get("task_status"),
        "generation_status": generation.get("status"),
        "generation_reason": generation.get("reason"),
        "evidence_available": has_evidence,
        "final_validation_passed": (record.get("final_validation") or {}).get("passed") if record else None,
        "engine_request_id": request.get("request_id"),
        "clarification_questions": list(request.get("clarification_questions") or []),
        "reference_request_id": data.get("reference_request_id"),
        # 다음 질문이 오면 last_response가 바뀌므로 지금 바로 복사한다.
        "evidence_text": bot.evidence_text(),
        "chart": chart_of(record),
        "context": context_of(bot),
    }


def context_of(bot):
    """다음 질문이 이어받는 지점·기준일. 엔진 `/state`가 보여 주는 bot.site, bot.asof 그대로다."""
    try:
        site = bot.site
        if not site:
            return None
        import config

        return {"site": site, "site_name": config.SITE_META.get(site, {}).get("name", site), "asof": bot.asof}
    except Exception:  # noqa: BLE001 - 맥락 줄은 부가 정보다. 실패해도 답변은 그대로 보낸다.
        traceback.print_exc()
        return None


def chart_of(record):
    """그래프용 값. 엔진 결과(record.evidence)에 이미 있는 값만 고르고 새로 계산하지 않는다.

    예측·조건 변경: 모델 입력 관측 2주 + 예측 중앙값(q0.5). 분위수 띠(q0.2/q0.8)는 보내지 않는다.
    관측 조회: 한 지점·유해남조류 세포수·날짜 2개 이상인 관측 행.
    관리지침: 질문에서 제시한 연속 측정값이 미발령 상태에서 한 단계의 발령 요건을 채운 때.
    """
    ev = (record or {}).get("evidence") or {}
    try:
        if ev.get("forecast") or ev.get("forecasts"):
            return forecast_chart(ev)
        if ev.get("observation_result"):
            return observation_chart(ev["observation_result"])
        if ev.get("rule"):
            return guidance_chart(record.get("site"), ev["rule"])
    except Exception:  # noqa: BLE001 - 그래프는 부가 정보다. 모양이 달라도 답변은 그대로 보낸다.
        traceback.print_exc()
    return None


def chart_base(site):
    import config
    from request_types import VARIABLES
    from site_classification import classify

    name, unit = VARIABLES["Cyanocell"]
    kind = classify(site)
    return {
        "site": site,
        "site_name": config.SITE_META.get(site, {}).get("name", site),
        "site_category": kind["label"],
        "site_alert": kind["category"] == "alert",
        "variable": "Cyanocell",
        "variable_name": name,
        "unit": unit,
        # 상수원 구간 조류경보 기준. 화면에서는 참고용 배경 띠로만 쓴다.
        "bands": [{"from": value, "label": label} for value, label in config.ALERT_THRESHOLDS],
    }


def forecast_chart(ev):
    forecasts = ev.get("forecasts") or [ev["forecast"]]
    if len(forecasts) != 1 or ev.get("scenario_result"):
        return None  # 여러 지점·여러 날짜·여러 조건 비교는 그래프를 만들지 않는다.
    base = forecasts[0]
    if base.get("variable") != "Cyanocell":
        return None
    site = base["site"]
    column = f"Cyanocell_{site}"
    imputed = {w["date"] for w in base.get("encoder_weeks") or [] if w.get("cyanocell_imputed")}
    observed = []
    for week in base.get("encoder_input_values") or []:
        values = week.get("values") or {}
        if column not in values:
            return None
        # 엔진이 보간한 입력은 실제 관측이 아니므로 값을 비운다.
        missing = week["date"] in imputed
        observed.append(
            {"date": week["date"], "value": None if missing else values[column], "ref": None, "imputed": missing}
        )
    points = [{"date": base["target_date"], "value": base["q_cells"]["q0.5"], "ref": base.get("id"), "role": "base"}]
    changed = ev.get("scenario_forecast")
    condition = None
    if changed:
        from scenario_conditions import describe_change

        points.append(
            {
                "date": changed["target_date"],
                "value": changed["q_cells"]["q0.5"],
                "ref": changed.get("id"),
                "role": "changed",
            }
        )
        condition = " · ".join(describe_change(c) for c in changed.get("scenario") or []) or None
    return {
        **chart_base(site),
        "kind": "scenario" if changed else "forecast",
        "asof": base.get("asof"),
        "input_ref": base.get("id"),
        "observed": observed,
        "forecasts": points,
        "condition": condition,
    }


def observation_chart(result):
    rows = result.get("rows") or []
    if (result.get("query") or {}).get("aggregate") != "rows":
        return None
    sites = {r.get("site") for r in rows}
    if len(sites) != 1 or {r.get("variable") for r in rows} != {"Cyanocell"}:
        return None
    if len({r.get("date") for r in rows}) < 2:
        return None
    observed = [
        # 엔진이 결측·비정상으로 표시한 행은 값을 비운다 (0으로 채우지 않는다).
        {
            "date": r["date"],
            "value": r.get("value") if r.get("status") == "ok" else None,
            "ref": r.get("id"),
            "imputed": False,
        }
        for r in sorted(rows, key=lambda r: r["date"])
    ]
    return {
        **chart_base(sites.pop()),
        "kind": "observation",
        "asof": None,
        "input_ref": None,
        "observed": observed,
        "forecasts": [],
        "condition": None,
    }


def guidance_chart(site, rule):
    """질문에서 제시한 연속 측정값과 엔진 규칙이 정한 단계. 발령 여부는 판단하지 않는다."""
    seq = rule.get("reported_sequence") or {}
    values = seq.get("values") or []
    band = rule.get("band")
    if len(values) < 2 or len(values) != seq.get("consecutive_count") or seq.get("current_stage") != "없음":
        return None
    if rule.get("threshold_result") != "met" or set(seq.get("last_bands") or []) != {band}:
        return None
    base = chart_base(site)
    if not base["site_alert"] or band not in {b["label"] for b in base["bands"]}:
        return None  # 배경 범위는 상수원 구간 기준이라 다른 구간에는 쓰지 않는다.
    table = re.search(r"표 ?\d+", (rule.get("reference") or {}).get("text") or "")
    return {
        **base,
        "kind": "guidance",
        "asof": None,
        "input_ref": None,
        "observed": [],
        "forecasts": [],
        "condition": None,
        "reported": {"values": values, "band": band, "table": table.group() if table else None},
    }


def sites_of():
    import config
    from observation_catalog import registry

    reg = registry()
    rivers = {code: river for river, codes in config.SITES.items() for code in codes}
    out = []
    for code, meta in config.SITE_META.items():
        out.append(
            {
                "code": code,
                "name": meta["name"],
                "kind": meta["kind"],
                "river": config.RIVER_NAMES.get(rivers.get(code, ""), ""),
                "aliases": meta.get("aliases", []),
                "columns": list((reg.get(code) or {}).get("columns", [])),
            }
        )
    return out


def main():
    model_dir = os.path.abspath(sys.argv[1])
    os.environ["ALGENT_INTERFACE"] = "web"
    os.chdir(model_dir)
    sys.path.insert(0, model_dir)
    import warnings

    warnings.filterwarnings("ignore")
    from assistant import Assistant

    try:
        from chat import ensure_server

        ensure_server()  # Ollama가 꺼져 있으면 엔진의 시작 스크립트로 켠다.
    except SystemExit as exc:
        send({"id": 0, "type": "ready", "ok": False, "error": str(exc)})
        return
    send({"id": 0, "type": "ready", "ok": True})

    bots = {}
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        rid = req.get("id")
        op = req.get("op")
        sid = req.get("session")
        try:
            if op == "ping":
                data = {"sessions": len(bots)}
            elif op == "open":
                bots[sid] = Assistant(policy="strict", show_truth=False)
                data = {}
            elif op == "close":
                bots.pop(sid, None)
                data = {}
            elif op == "sites":
                data = {"sites": sites_of()}
            elif op == "ask":
                bot = bots.get(sid)
                if bot is None:
                    bot = bots[sid] = Assistant(policy="strict", show_truth=False)

                def progress(msg, _rid=rid):
                    send({"id": _rid, "type": "progress", "message": str(msg)})

                if "deadline" in req:
                    response = bot.ask(req["message"], progress=progress, deadline=req["deadline"])
                else:
                    response = bot.ask(req["message"], progress=progress)
                data = reply_of(bot, response)
            else:
                raise ValueError(f"알 수 없는 작업: {op}")
            send({"id": rid, "type": "result", "ok": True, "data": data})
        except TimeoutError as exc:
            send({"id": rid, "type": "result", "ok": False, "kind": "llm_timeout", "error": str(exc)})
        except urllib.error.URLError as exc:
            send({"id": rid, "type": "result", "ok": False, "kind": "llm_unavailable", "error": str(exc)})
        except OSError as exc:
            kind = getattr(exc, "kind", "engine_error")
            send({"id": rid, "type": "result", "ok": False, "kind": kind, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - 작업자는 죽지 않고 오류를 돌려준다.
            traceback.print_exc()
            send({"id": rid, "type": "result", "ok": False, "kind": "engine_error", "error": str(exc)})


if __name__ == "__main__":
    main()
