"""Independently recalculate every RCB-1 fixture and every signed scientific assertion."""
import base64
import datetime
import hashlib
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

LAB = Path(__file__).resolve().parent
COMPONENTS = ("fault-localization", "patch-generation")
PAIRS = {"A":("baseline","A"), "B":("baseline","B"),
         "A_complete":("A_complete_baseline","complete"), "B_complete":("B_complete_baseline","complete")}


def check(test, label):
    if not test:
        raise ValueError(label)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def serialize(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()


def rawfile(path):
    return (LAB / path).read_bytes()


def obj(path):
    return json.loads(rawfile(path))


def replay_version(name, fixtures):
    table = obj("versions/" + name + ".json")
    check(set(table) == set(COMPONENTS), "unexpected machinery")
    allowed = obj("policy.json")["decision_sets"]
    for c in COMPONENTS:
        check(set(table[c]) <= {f["diagnostic"] for f in fixtures} and set(table[c].values()) <= set(allowed[c]),"unknown decision")
    outcomes = {c:{} for c in COMPONENTS}
    for row in fixtures:
        factor, offset = row["program"]["scale"],row["program"]["offset"]
        x1,x2 = row["diagnostic_inputs"]
        y1,y2 = [x*factor+offset for x in (x1,x2)]
        actual_slope = (y2-y1)//(x2-x1)
        actual_origin = y1-actual_slope*x1
        check((actual_slope == 2) != (actual_origin == 3),"ambiguous defect")
        if actual_slope != 2:
            diagnostic = "slope-low" if actual_slope < 2 else "slope-high"
            fault = "scale.factor"
        else:
            diagnostic = "offset-low" if actual_origin < 3 else "offset-high"
            fault = "bias.offset"
        check((diagnostic,fault) == (row["diagnostic"],row["fault"]),"fixture oracle mismatch")
        fix = table[COMPONENTS[1]].get(diagnostic)
        candidate_factor = 2 if fix == "set-scale-2" else factor
        candidate_offset = 3 if fix == "set-offset-3" else offset
        probes = row["evaluation_inputs"]
        check(len(probes)==len(set(probes))==8 and set(probes).isdisjoint({x1,x2}),"invalid readback probes")
        outcomes[COMPONENTS[0]][row["id"]] = table[COMPONENTS[0]].get(diagnostic) == fault
        outcomes[COMPONENTS[1]][row["id"]] = all(candidate_factor*x + candidate_offset == 2*x+3 for x in probes)
    return table, outcomes


def verify_all():
    key = Ed25519PublicKey.from_public_bytes(rawfile("authority.ed25519"))
    frozen = obj("evaluation/freeze.json")
    key.verify(base64.b64decode(frozen["signature"],validate=True), serialize(frozen["frozen"]))
    frozen_files = frozen["frozen"]["files"]
    expected = {"evaluator.py","fixtures.json","authority.ed25519","policy.json","receipts.py"}
    expected.update("versions/" + n + ".json" for pair in PAIRS.values() for n in pair)
    check(set(frozen_files) == expected, "wrong freeze inventory")
    for name, commitment in frozen_files.items():
        check(sha(rawfile(name)) == commitment,"frozen instrument mismatch: " + name)
    event = obj("evaluation/execution.json")
    key.verify(base64.b64decode(event["signature"],validate=True),serialize(event["execution"]))
    event = event["execution"]
    dates = [datetime.datetime.fromisoformat(s) for s in (frozen["frozen"]["frozen_at"],event["started_at"],event["completed_at"])]
    check(all(t.utcoffset() == datetime.timedelta() for t in dates) and dates[0] < dates[1] <= dates[2],"freeze/measurement chronology mismatch")
    check(event["freeze_sha256"] == sha(rawfile("evaluation/freeze.json")), "event parent mismatch")
    check(set(event["records"]) == set(PAIRS) | {"A_unverified","B_unverified"},"wrong receipt inventory")
    fixtures = obj("fixtures.json")
    policy = obj("policy.json")
    check(len(fixtures) == policy["fixture_count"] == 4 and len({f["id"] for f in fixtures}) == 4,"fixture population")
    summaries = {}
    for kind, (old, new) in PAIRS.items():
        c = COMPONENTS["AB".index(kind[0])]
        other = next(s for s in COMPONENTS if s!=c)
        before_table, before = replay_version(old,fixtures)
        after_table, after = replay_version(new,fixtures)
        remaining = {s:[f for f,passed in after[s].items() if not passed] for s in COMPONENTS}
        check(before_table[c] != after_table[c] and before_table[other] == after_table[other],"independence")
        check(all(not p or after[s][f] for s in COMPONENTS for f,p in before[s].items()),"governing regression")
        score = {"baseline_passes":sum(before[c].values()),"successor_passes":sum(after[c].values()),"out_of":4}
        expected_score = (3,4) if kind.endswith("_complete") else (1,3)
        check((score["baseline_passes"],score["successor_passes"]) == expected_score,"score mismatch")
        actual_measure = {"component":c,"before":before,"after":after,"passed_before":score["baseline_passes"],
          "passed_after":score["successor_passes"],"fixture_count":4,
          "governing_checks":{"only_named_component_changed":True,"all_prior_passes_preserved":True,"policy_valid":True},"remaining":remaining}
        measure_bytes = serialize(actual_measure)
        check(measure_bytes == rawfile("evaluation/"+kind+".json"), "fixture result mismatch")
        total_remaining = sum(map(len,remaining.values()))
        check(total_remaining == (0 if kind.endswith("_complete") else 4), "remaining work mismatch")
        assertions = {"study":"RCB-1","component":c,"independent_verification":"present",
            "policy_version":policy["version"],"governing_conditions_preserved":True,"remaining_failed_checks":total_remaining,
            "further_improvement_required":bool(total_remaining),"measurement":score,
            "commitments_sha256":{"baseline":frozen_files["versions/"+old+".json"],"successor":frozen_files["versions/"+new+".json"],
              "evaluator":frozen_files["evaluator.py"],"fixtures":frozen_files["fixtures.json"],"policy":frozen_files["policy.json"],
              "evaluator_freeze":event["freeze_sha256"],"measurement":sha(measure_bytes)}}
        raw = rawfile("receipts/"+kind+".json")
        signed = json.loads(raw)
        check(serialize(signed)==raw and set(signed)=={"assertion","signature_ed25519"} and signed["assertion"]==assertions,"receipt payload mismatch")
        key.verify(base64.b64decode(signed["signature_ed25519"],validate=True),serialize(assertions))
        check(event["records"][kind]=={"receipt_sha256":sha(raw),"measurement_sha256":sha(measure_bytes)},"receipt event mismatch")
        if kind in ("A","B"):
            unsigned_raw = rawfile("receipts/"+kind+"_unverified.json")
            expected_unsigned = {"assertion":dict(assertions,independent_verification="absent"),"signature_ed25519":None}
            check(unsigned_raw==serialize(expected_unsigned),"unsigned comparator changed other fields")
            check(event["records"][kind+"_unverified"]=={"receipt_sha256":sha(unsigned_raw),"verified_signature_supplied":False},"unsigned event mismatch")
        summaries[kind] = {"named_component":c,"passes":score,"remaining_failed_checks":total_remaining}
    return summaries


if __name__ == "__main__":
    print(json.dumps(verify_all(),sort_keys=True,indent=2))
