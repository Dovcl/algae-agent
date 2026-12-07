"""Validate synthetic design contracts, not live services or generated LLM answers.

From project root:
  MODEL_C4_V2/.venv/bin/python -B MODEL_C4_V2/specs/validate_pipeline_design.py
"""
import copy
import json
import math
import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker, ValidationError


ROOT = Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def pointer(value, path):
    for part in path.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def check_finite(value):
    if isinstance(value, float):
        assert math.isfinite(value), "nonfinite JSON value"
    elif isinstance(value, dict):
        for v in value.values():
            check_finite(v)
    elif isinstance(value, list):
        for v in value:
            check_finite(v)


def fixture_display(fact):
    """Reference formatting for the scalar roles exercised by these fixtures."""
    value, unit = fact["value"], fact["unit"]
    if value is None:
        return "계산 불가"
    if isinstance(value, str):
        return value
    raw = Decimal(str(value))
    if unit == "%":
        return f"{raw.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP):.1f}%"
    if unit == "°C":
        s = format(raw.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP), '.1f')
        return (s[:-2] if s.endswith('.0') else s) + "℃"
    if unit == "cells/mL":
        return f"{raw.quantize(Decimal('1'), rounding=ROUND_HALF_UP):,} cells/mL"
    raise AssertionError("unregistered fixture display unit")


def validate_flow(flow, validator, rules):
    packet = flow["packet"]
    draft = flow["answer_draft"]
    report = flow["validation_report"]
    final = flow["final_response"]
    for record in [packet, draft, report, final, *flow["service_results"]]:
        validator.validate(record)
        check_finite(record)
    assert flow["synthetic"] is True
    assert packet["packet_id"] == draft["packet_id"] == report["packet_id"] == final["packet_id"]
    assert packet["request_id"] == final["request_id"]
    assert report["report_id"] == final["validation_report_id"]
    assert report["verdict"] == "pass", "fixtures shown as output must pass their contract"
    arts = {a["id"]: a for a in packet["artifacts"]}
    assert len(arts) == len(packet["artifacts"]), "duplicate evidence ID"
    for a in arts.values():
        assert a["request_id"] == packet["request_id"]
        assert set(a["parent_ids"]) <= arts.keys(), "orphan evidence"
        seen = set()
        pending = list(a["parent_ids"])
        while pending:
            parent = pending.pop()
            assert parent != a["id"], "cyclic evidence"
            if parent not in seen:
                seen.add(parent)
                pending.extend(arts[parent]["parent_ids"])
        p = a["payload"]
        if a["kind"] == "O":
            assert a["date"] is not None, "observation lacks date"
        if a["kind"] in ("F1", "F2"):
            assert a["asof"] is not None and a["target_date"] is not None
            assert p["q20"] <= p["q50"] <= p["q80"], "crossed forecast quantiles"
            if a["kind"] == "F2":
                assert any(arts[x]["kind"] == "S" for x in a["parent_ids"])
        if a["kind"] == "C":
            f1, f2 = arts[p["baseline_id"]], arts[p["changed_id"]]
            assert f1["kind"] == "F1" and f2["kind"] == "F2"
            assert {f1["id"], f2["id"]} <= set(a["parent_ids"])
            for key in ("site", "variable", "unit", "asof", "target_date"):
                assert f1[key] == f2[key], "comparison context mismatch"
                assert a[key] == f1[key], "calculation context mismatch"
            assert f1["source"] == f2["source"] or (
                f1["source"]["resource_id"] == f2["source"]["resource_id"]
                and f1["source"]["version"] == f2["source"]["version"]
            )
            assert f1["payload"]["preprocessing_version"] == f2["payload"]["preprocessing_version"]
            scenario_parents = [arts[i] for i in f2["parent_ids"] if arts[i]["kind"] == "S"]
            assert all(s["payload"]["baseline_input_fingerprint"] == f1["payload"]["input_fingerprint"]
                       for s in scenario_parents), "scenario baseline input mismatch"
            b, c = f1["payload"]["q50"], f2["payload"]["q50"]
            assert (p["baseline_value"], p["changed_value"]) == (b, c)
            assert math.isclose(p["delta"], c-b), "wrong delta"
            pct = None if b == 0 else 100*(c-b)/b
            assert (pct is None and p["relative_percent"] is None) or (
                pct is not None and p["relative_percent"] is not None
                and math.isclose(pct, p["relative_percent"])
            ), "wrong relative change"
            assert p["direction"] == ("increase" if c>b else "decrease" if c<b else "unchanged")
        if a["kind"] == "R":
            rule = rules[p["rule_id"]]
            assert rule["version"] == p["rule_version"] and rule["review_status"] == "verified"
            docs = [arts[i] for i in a["parent_ids"] if arts[i]["kind"] == "D"]
            assert docs, "rule result lacks documentary basis"
            for d in docs:
                assert d["source"] in rule["document_sources"]
                assert d["payload"]["applicability"] == "valid"
            for condition in p["conditions"]:
                assert set(condition["evidence_ids"]) <= arts.keys()
            if any(arts[i]["kind"] in ("U", "H", "F1", "F2") for i in a["parent_ids"]):
                assert p["determination"] not in ("conditions_met", "conditions_not_met")
    facts = {f["fact_id"]: f for f in packet["facts"]}
    assert len(facts) == len(packet["facts"])
    for fact in facts.values():
        assert fact["evidence_id"] in arts
        assert pointer(arts[fact["evidence_id"]], fact["pointer"]) == fact["value"], "fact mismatch"
        assert fact["display"] == fixture_display(fact), "fact display mismatch"
    tasks = {t["task"]: t for t in packet["task_results"]}
    assert len(tasks) == len(packet["task_results"])
    for task in tasks.values():
        assert set(task["evidence_ids"]) <= arts.keys()
        if task["status"] == "complete":
            assert task["evidence_ids"], "complete without evidence"
    assert {b["task"] for b in draft["blocks"]} == tasks.keys(), "missing task response"
    rendered = []
    cited = []
    for block in draft["blocks"]:
        placeholders = set(re.findall(r"\{(N[1-9][0-9]*)\}", block["text_template"]))
        assert placeholders == set(block["fact_ids"]), "placeholder mismatch"
        assert set(block["fact_ids"]) <= facts.keys(), "unknown fact"
        assert set(block["evidence_ids"]) <= arts.keys(), "unknown citation"
        assert set(block["action_ids"]) <= set(packet["allowed_action_ids"])
        for fact_id in block["fact_ids"]:
            assert facts[fact_id]["evidence_id"] in block["evidence_ids"], "missing fact citation"
        kinds = {arts[e]["kind"] for e in block["evidence_ids"]}
        required = {"observation":{"O"}, "forecast":{"F1","F2"},
                    "scenario":{"S","F2"}, "comparison":{"C"}}
        if block["claim_type"] in required:
            assert kinds & required[block["claim_type"]], "claim/source kind mismatch"
        if block["claim_type"] == "management":
            assert "D" in kinds, "management claim without document"
        text = block["text_template"]
        for fact_id in block["fact_ids"]:
            text = text.replace("{"+fact_id+"}", facts[fact_id]["display"])
        assert not re.search(r"\{N[0-9]+\}", text)
        rendered.append(text)
        cited.extend(block["evidence_ids"])
    assert final["text"] == "\n".join(rendered+packet["notices"]), "rendered content or notice mismatch"
    assert final["task_results"] == packet["task_results"]
    assert final["citation_ids"] == list(dict.fromkeys(cited))
    statuses = [t["status"] for t in tasks.values()]
    outcome = "complete" if all(x == "complete" for x in statuses) else (
        "unavailable" if all(x == "unavailable" for x in statuses) else "partial")
    assert final["outcome"] == outcome, "false full completion"
    for result in flow["service_results"]:
        if result["status"] == "ok" and result["artifact"]["record_type"] == "artifact":
            assert result["artifact"] == arts[result["artifact"]["id"]]


def main():
    schema = load("pipeline_contracts.schema.json")
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    examples = load("pipeline_examples.json")
    assert examples["synthetic"] is True
    rules = {r["rule_id"]: r for r in examples["rule_definitions"]}
    for rule in rules.values():
        validator.validate(rule)
        assert rule["synthetic"] is True
    flows = {flow["id"]: flow for flow in examples["flows"]}
    for flow in flows.values():
        validate_flow(flow, validator, rules)
    cases = load("pipeline_acceptance_cases.json")["cases"]
    assert len({case["id"] for case in cases}) == len(cases)
    assert {c["component"] for c in cases} == {
        "data_services", "calculation", "rule_engine", "packet", "answer_validation", "execution_recording"}

    probes = []
    def bad(name, flow_id, edit):
        flow = copy.deepcopy(flows[flow_id])
        edit(flow)
        probes.append((name, flow))
    bad("unknown citation", "obs", lambda f: f["answer_draft"]["blocks"][0]["evidence_ids"].append("D404"))
    bad("unknown fact", "obs", lambda f: f["answer_draft"]["blocks"][0].update(text_template="{N404}", fact_ids=["N404"]))
    bad("wrong fact value", "obs", lambda f: f["packet"]["facts"][0].update(value=999))
    bad("wrong fact display", "obs", lambda f: f["packet"]["facts"][0].update(display="999 cells/mL"))
    bad("duplicate artifact", "obs", lambda f: f["packet"]["artifacts"].append(copy.deepcopy(f["packet"]["artifacts"][0])))
    bad("missing parent", "scenario", lambda f: f["packet"]["artifacts"][-1]["parent_ids"].append("F404"))
    bad("wrong delta", "scenario", lambda f: f["packet"]["artifacts"][-1]["payload"].update(delta=401))
    bad("crossed quantiles", "forecast", lambda f: f["packet"]["artifacts"][0]["payload"].update(q20=1200))
    bad("false observation", "forecast", lambda f: f["answer_draft"]["blocks"][0].update(claim_type="observation"))
    bad("actual alert claimed", "management", lambda f: f["packet"]["artifacts"][-1]["payload"].update(actual_alert_status="issued"))
    bad("false full completion", "partial", lambda f: f["final_response"].update(outcome="complete"))
    bad("lost notices", "forecast", lambda f: f["final_response"].update(text="예측값만 표시"))
    bad("future truth in packet", "forecast", lambda f: f["packet"].update(ground_truth=99999))
    bad("nonfinite value", "obs", lambda f: f["packet"]["artifacts"][0]["payload"].update(value=float("nan")))
    bad("success without artifact", "obs", lambda f: f["service_results"][0].update(artifact=None))
    for name, flow in probes:
        try:
            validate_flow(flow, validator, rules)
        except (AssertionError, ValidationError, KeyError):
            continue
        raise AssertionError("invalid fixture accepted: "+name)

    # Arithmetic reference vectors are specifications, not tests of an implemented calculator.
    vectors = [(800,1200,400,50), (1200,800,-400,-100/3), (0,1200,1200,None), (0,0,0,None), (800,800,0,0)]
    for b,c,delta,pct in vectors:
        assert c-b == delta
        assert (b == 0 and pct is None) or (b != 0 and math.isclose(100*(c-b)/b,pct))
    print(f"Validated {len(schema['$defs'])} record contracts, {len(flows)} synthetic end-to-end fixtures,")
    print(f"{len(cases)} acceptance-case records, {len(vectors)} arithmetic reference vectors, and {len(probes)} rejected invalid fixtures.")
    print("No live services, production rules, router implementation or LLM answers were tested.")


if __name__ == "__main__":
    main()
