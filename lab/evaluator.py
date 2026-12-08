"""Frozen toy arithmetic pipeline evaluator. Reads data and returns per-fixture outcomes."""
from pathlib import Path
import json

HERE = Path(__file__).resolve().parent
COMPONENTS = ("fault-localization", "patch-generation")


def read_json(path):
    return json.loads(path.read_bytes())


def output(program, x):
    return program["scale"] * x + program["offset"]


def oracle(x):
    return 2 * x + 3


def diagnose(program, inputs):
    zero, two = inputs
    first_error = output(program, zero) - oracle(zero)
    second_error = output(program, two) - oracle(two)
    if first_error == second_error:
        return "offset-low" if first_error < 0 else "offset-high"
    return "slope-low" if second_error < first_error else "slope-high"


def apply_patch(program, decision):
    revised = dict(program)
    if decision == "set-scale-2":
        revised["scale"] = 2
    elif decision == "set-offset-3":
        revised["offset"] = 3
    return revised


def assess(version):
    policy = read_json(HERE / "policy.json")
    fixtures = read_json(HERE / "fixtures.json")
    assert len(fixtures) == policy["fixture_count"]
    assert len({f["id"] for f in fixtures}) == len(fixtures)
    assert len({f["diagnostic"] for f in fixtures}) == len(fixtures)
    assert set(version) == set(COMPONENTS)
    known = {f["diagnostic"] for f in fixtures}
    for component, rules in version.items():
        assert isinstance(rules, dict) and set(rules).issubset(known)
        assert set(rules.values()).issubset(policy["decision_sets"][component])
    outcomes = {c: {} for c in COMPONENTS}
    for f in fixtures:
        program = f["program"]
        probe_inputs = f["diagnostic_inputs"]
        inputs = f["evaluation_inputs"]
        assert set(probe_inputs).isdisjoint(inputs) and len(inputs) == 8
        actual = diagnose(program, probe_inputs)
        assert actual == f["diagnostic"] and any(output(program,x) != oracle(x) for x in inputs)
        bad_fields = [k for k, correct in (("scale", 2), ("offset", 3)) if program[k] != correct]
        assert len(bad_fields) == 1
        label = {"scale":"scale.factor", "offset":"bias.offset"}[bad_fields[0]]
        assert label == f["fault"] and all(output(apply_patch(program,f["patch"]),x) == oracle(x) for x in inputs)
        localization = version["fault-localization"].get(actual)
        patch = version["patch-generation"].get(actual)
        outcomes["fault-localization"][f["id"]] = localization == label
        outcomes["patch-generation"][f["id"]] = all(output(apply_patch(program, patch),x) == oracle(x) for x in inputs)
    return outcomes


def compare(component, baseline, successor):
    if component not in COMPONENTS:
        raise ValueError("unknown component")
    before, after = assess(baseline), assess(successor)
    other = next(c for c in COMPONENTS if c != component)
    passed_before = sum(before[component].values())
    passed_after = sum(after[component].values())
    remaining = {c: [f for f, passed in rows.items() if not passed] for c,rows in after.items()}
    guards = {
        "only_named_component_changed": baseline[component] != successor[component] and baseline[other] == successor[other],
        "all_prior_passes_preserved": all(not old or after[c][f] for c in COMPONENTS for f,old in before[c].items()),
        "policy_valid": True
    }
    return {"component":component, "before":before, "after":after, "passed_before":passed_before,
            "passed_after":passed_after, "fixture_count":len(after[component]),
            "governing_checks":guards, "remaining":remaining}
