"""Validate design artifacts only; does not implement or run the C4 router.

Run: MODEL_C4_V2/.venv/bin/python -B MODEL_C4_V2/specs/validate_router_design.py
"""
import copy
import json
from collections import Counter
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError


ROOT = Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def ancestors(nodes, node_id):
    result = set()
    pending = list(nodes[node_id]["depends_on"])
    while pending:
        item = pending.pop()
        if item not in result:
            result.add(item)
            pending.extend(nodes[item]["depends_on"])
    return result


def validate_plan(plan, validator):
    validator.validate(plan)
    nodes = {node["id"]: node for node in plan["nodes"]}
    assert len(nodes) == len(plan["nodes"]), "duplicate node id"
    if plan["decision"] != "planned":
        assert not nodes and not plan["task_outputs"], "blocked plan has work"
        return
    for node in nodes.values():
        assert set(node["depends_on"]) <= nodes.keys(), "undefined dependency"
        for binding in node["bindings"].values():
            if binding["source"] == "node":
                assert binding["ref"] in node["depends_on"], "binding lacks dependency"
            elif binding["source"] == "request":
                assert binding["ref"] == plan["request_id"], "wrong request reference"
            elif binding["source"] in ("policy", "capabilities", "resource"):
                key = {"policy": "policy_snapshot", "capabilities": "capability_snapshot",
                       "resource": "resource_snapshot"}[binding["source"]]
                assert binding["ref"] == plan[key], "wrong version snapshot"
        assert node["id"] not in ancestors(nodes, node["id"]), "cycle"
    outputs = plan["task_outputs"]
    assert len({item["task"] for item in outputs}) == len(outputs), "duplicate task output"
    assert {item["task"] for item in outputs} == set(plan["requested_tasks"]), "task lost"
    for output in outputs:
        assert set(output["node_ids"]) <= nodes.keys(), "undefined task output"
    packets = [node for node in nodes.values() if node["operation"] == "packet_assemble"]
    assert len(packets) == 1, "need one packet handoff"
    packet = packets[0]
    assert set(packet["depends_on"]) == nodes.keys() - {packet["id"]}, "packet misses work"
    assert packet["run_when"] == "after_dependencies_terminal", "partial outcomes discarded"
    counts = Counter(node["operation"] for node in nodes.values())
    assert counts["forecast_prepare"] <= 1, "duplicated preprocessing"
    assert counts["forecast_base"] <= 1 and counts["forecast_scenario"] <= 1
    assert counts["document_search"] <= 1, "search adapter owns bounded query batching"
    assert counts["observation_history"] <= 1


def main():
    schema = load("route_plan.schema.json")
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    plans = load("route_plan.examples.json")
    by_key = {plan["route_key"]: plan for plan in plans}
    assert len(by_key) == len(plans)
    for plan in plans:
        validate_plan(plan, validator)

    cases = load("query_router_cases.json")["cases"]
    assert len({case["id"] for case in cases}) == len(cases)
    structural_assertions = 0
    for case in cases:
        key = case["plan_fixture"]
        if key is None:
            continue
        assert key in by_key, "unknown plan fixture"
        plan = by_key[key]
        expected = case["expected"]
        operations = Counter(node["operation"] for node in plan["nodes"])
        nodes = {node["id"]: node for node in plan["nodes"]}
        for name in expected.get("operations_required", []):
            assert operations[name] > 0, (case["id"], name)
            structural_assertions += 1
        for name in expected.get("operations_forbidden", []):
            assert operations[name] == 0, (case["id"], name)
            structural_assertions += 1
        for name, count in expected.get("operation_counts", {}).items():
            assert operations[name] == count, (case["id"], name)
            structural_assertions += 1
        for before, after in expected.get("ancestor_pairs", []):
            assert before in ancestors(nodes, after), case["id"]
            structural_assertions += 1
        for field, actual in (
            ("task_outputs", [out["task"] for out in plan["task_outputs"]]),
            ("decision", plan["decision"]),
            ("operation_counts_total", len(plan["nodes"])),
            ("answer_style", plan["answer_contract"]["style"]),
        ):
            if field in expected:
                assert actual == expected[field], (case["id"], field)
                structural_assertions += 1

    # Negative probes exercise contract/graph integrity, not natural-language routing.
    base = by_key["observation"]
    bad_plans = []
    bad = copy.deepcopy(base)
    bad["nodes"][0]["depends_on"] = ["obs"]
    bad_plans.append(bad)
    bad = copy.deepcopy(base)
    bad["nodes"].append(copy.deepcopy(bad["nodes"][0]))
    bad_plans.append(bad)
    bad = copy.deepcopy(base)
    bad["nodes"][1]["depends_on"] = ["missing"]
    bad_plans.append(bad)
    bad = copy.deepcopy(base)
    bad["nodes"][1]["depends_on"] = []
    bad_plans.append(bad)
    bad = copy.deepcopy(base)
    bad["nodes"][0]["operation"] = "arbitrary_file_read"
    bad_plans.append(bad)
    bad = copy.deepcopy(base)
    bad["task_outputs"] = []
    bad_plans.append(bad)
    bad = copy.deepcopy(base)
    bad["nodes"][-1]["depends_on"].remove("obs")
    del bad["nodes"][-1]["bindings"]["obs"]
    bad_plans.append(bad)
    bad = copy.deepcopy(by_key["blocked_missing_information"])
    bad["nodes"] = [copy.deepcopy(base["nodes"][0])]
    bad_plans.append(bad)
    for i, bad in enumerate(bad_plans, 1):
        try:
            validate_plan(bad, validator)
        except (AssertionError, ValidationError):
            continue
        raise AssertionError(f"negative probe {i} was accepted")

    print(f"Validated 1 schema, {len(plans)} example plans, {len(cases)} case references,")
    print(f"{structural_assertions} static plan assertions and {len(bad_plans)} rejected invalid plans.")
    print("No router implementation, service execution, or LLM evaluation was performed.")


if __name__ == "__main__":
    main()
