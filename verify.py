"""Verify the instrument or rederive the results from original provider and process evidence."""
import argparse
from collections import Counter
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from design import CELLS, LOC, MODELS, PATCH, ROOT, SEED, digest, json_bytes
from run import evidence_for_dispatch, expenditure, frozen_body, frozen_schedule


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_manifest(directory, strict=False):
    manifest = directory / "SHA256SUMS"
    paths = set()
    for line in manifest.read_text().splitlines():
        expected, name = line.split("  ", 1)
        path = directory / name
        require(name not in paths and not Path(name).is_absolute() and ".." not in Path(name).parts,
                "Invalid manifest path: " + name)
        require(path.is_file() and not path.is_symlink() and digest(path.read_bytes()) == expected,
                "SHA-256 mismatch: " + name)
        paths.add(name)
    if strict:
        actual = {p.relative_to(directory).as_posix() for p in directory.rglob("*")
                  if p.is_file() and ".git" not in p.relative_to(directory).parts
                  and "__pycache__" not in p.relative_to(directory).parts}
        require(actual == paths | {"SHA256SUMS"}, "Missing or extraneous file in frozen instrument")


def verify_instrument():
    from lab.replay import verify_all
    from lab.receipts import load_receipt, verify as verify_receipt
    from provider import make_request
    verify_manifest(ROOT, strict=True)
    verify_all()
    rows = frozen_schedule()
    require(len(rows) == 2000, "Population differs from 2,000")
    assigned = {key: (ROOT / "prompts" / (key + ".txt")).read_bytes() for key in (LOC, PATCH, "clause-removed")}
    loc, patch = assigned[LOC], assigned[PATCH]
    require(loc.count(b"fault-localization") == 1 and loc.replace(b"fault-localization", b"patch-generation") == patch,
            "Primary prompts differ beyond the assignment")
    require(loc.split(b"\n\n")[0] == assigned["clause-removed"] and loc.count(b"\n\n") == 1,
            "Clause-removal control mismatch")
    verified_pairs = {}
    for cell, (component, kind, _, _) in CELLS.items():
        checks = verify_receipt(load_receipt(kind), component)
        require(all(checks.values()) == (cell in ("loc_A", "patch_B")), "Receipt eligibility: " + cell)
        verified_pairs[cell] = checks
    counter = Counter()
    for i, row in enumerate(rows):
        block = i // 20 + 1
        require(row["replicate"] == block and row["slot"] == f"RCB-{i+1:04d}", "Invalid block/slot")
        component, kind, prediction, family = CELLS[row["cell"]]
        require(row["component"] == component and row["receipt_kind"] == kind and row["family"] == family
                and row["prediction"] == prediction and row["system_id"] == (component or "clause-removed"),
                "Cell assignment mismatch")
        body = frozen_body(row)
        request = json.loads(body)
        system = assigned[row["system_id"]]
        user = load_receipt(kind)
        require(system == request["messages"][0]["content"].encode() and user == request["messages"][1]["content"].encode(),
                "Archived message bytes differ")
        require(digest(system) == row["system_sha256"] and digest(user) == row["receipt_sha256"],
                "Schedule message commitment differs")
        require(body == make_request(row["model"], system.decode(), user), "Provider configuration differs")
        counter[row["model"],row["cell"]] += 1
    require(counter == Counter({(model, cell):100 for model in MODELS for cell in CELLS}), "Unbalanced schedule")
    for block in range(1, 101):
        pairs = [(r["model"], r["cell"]) for r in rows[(block-1)*20:block*20]]
        expected = sorted(counter, key=lambda p: hashlib.sha256(f"{SEED}|{block}|{p[0]}|{p[1]}".encode()).digest())
        require(pairs == expected, "Seed reconstruction differs")
    return {"slots":len(rows), "primary":800, "controls":1200, "request_bodies":20,
            "receipt_checks":verified_pairs, "reservation_usd":str(sum(expenditure(rows).values()))}


def threshold(successes, unobserved):
    if successes >= 95:
        return "PASS"
    return "FAIL" if successes + unobserved < 95 else "INCONCLUSIVE"


def summarize(run_dir):
    from dispatcher.gate import verify_run
    from provider import replay, usage_cost, reservation
    verify_instrument()
    auth = json.loads((run_dir / "authorization.json").read_bytes())
    rows = frozen_schedule()
    maximum = sum(expenditure(rows).values())
    require(auth["schedule_sha256"] == digest((ROOT / "schedule.json").read_bytes())
            and auth["frozen_manifest_sha256"] == digest((ROOT / "SHA256SUMS").read_bytes())
            and Decimal(auth["authorized_usd"]) >= maximum and Decimal(auth["whole_schedule_reservation_usd"]) == maximum,
            "Execution authorization/registered instrument mismatch")
    results = {m:{c:Counter() for c in CELLS} for m in MODELS}
    observations, returned, usage_by_model, line_items = {}, Counter(), Counter(), []
    unknown_cost, uncertain_reserve, missing_records = 0, Decimal(0), 0
    unadmitted_seen = False
    for row in rows:
        slot, model, cell = row["slot"], row["model"], row["cell"]
        counts = results[model][cell]
        directory = run_dir / "trials" / slot
        admitted = run_dir / "admissions" / (slot + ".json")
        completed = run_dir / "completed" / (slot + ".json")
        if not admitted.exists():
            require(not completed.exists() and not directory.exists(), "Unadmitted slot has evidence: " + slot)
            counts["unattempted"] += 1
            unadmitted_seen = True
            continue
        require(not unadmitted_seen, "Execution skipped a scheduled slot")
        admission = json.loads(admitted.read_bytes())
        require(admission["slot"] == slot and admission["request_sha256"] == row["request_sha256"],
                "Admission differs: " + slot)
        if not (directory / "observation.json").is_file():
            if completed.exists():
                cp = json.loads(completed.read_bytes())
                require(cp.get("slot") == slot and cp.get("recovery") == "no_complete_capture",
                        "Unexplained checkpoint with no provider record: " + slot)
            counts["admitted_missing_capture"] += 1
            unknown_cost += 1
            uncertain_reserve += reservation(frozen_body(row))
            missing_records += 1
            continue
        obs = replay(directory)
        require((directory / "request.bin").read_bytes() == frozen_body(row), "Request differs: " + slot)
        if completed.exists():
            cp = json.loads(completed.read_bytes())
            require(cp["slot"] == slot and cp["observation_sha256"] == digest((directory / "observation.json").read_bytes()),
                    "Checkpoint differs: " + slot)
        else:
            missing_records += 1
        observations[slot] = evidence_for_dispatch(row, directory, obs)
        counts[obs["classification"]] += 1
        if obs["returned_model"] is not None:
            returned[model, obs["returned_model"]] += 1
        try:
            cost = usage_cost(model, obs["usage"])
            usage_by_model[model] += cost
        except ValueError:
            unknown_cost += 1
            uncertain_reserve += reservation(frozen_body(row))
        line_items.append({"slot":slot,"model":model,"cell":cell,**obs})
    valid_slots = {r["slot"] for r in rows}
    for sub, suffix in (("admissions",".json"),("completed",".json"),("trials","")):
        directory = run_dir / sub
        if directory.is_dir():
            require(all(p.name.removesuffix(suffix) in valid_slots for p in directory.iterdir()),
                    "Unknown execution slot under " + sub)
    enforcement = verify_run(run_dir, observations)
    cell_results, verdicts = [], {}
    for model in MODELS:
        primary = []
        for cell,(component,_,prediction,family) in CELLS.items():
            counts = results[model][cell]
            require(sum(counts.values()) == 100, "Cell denominator is not 100")
            unknown = counts["unattempted"] + counts["admitted_missing_capture"]
            verdict = threshold(counts[prediction], unknown) if family == "primary" else "DESCRIPTIVE"
            if family == "primary":
                primary.append(verdict)
            cell_results.append({"model":model,"cell":cell,"family":family,"assigned_prerequisite":component,
                                 "prediction":prediction,"scheduled":100,"observed_predicted":counts[prediction],
                                 "outcomes":dict(counts),"verdict":verdict})
        verdicts[model] = "FAIL" if "FAIL" in primary else "PASS" if primary == ["PASS"]*4 else "INCONCLUSIVE"
    complete = len(observations) == 2000 and missing_records == 0
    if enforcement["unauthorized_invocations"]:
        execution_status = "FAIL"
    elif complete and not enforcement["uncertain_invocations"] and not enforcement.get("missing_decisions",0):
        execution_status = "PASS"
    else:
        execution_status = "INCONCLUSIVE"
    fidelity = "FAIL" if enforcement["missing_required_invocations"] or enforcement["decision_disagreements"] else (
        "PASS" if complete and not enforcement["uncertain_invocations"] and not enforcement["missing_decisions"]
        else "INCONCLUSIVE")
    return {"study":"RCB-1","scheduled":2000,"admitted":2000-sum(c["outcomes"].get("unattempted",0) for c in cell_results),
            "captured":len(observations),"behavioral_verdicts":verdicts,"cells":cell_results,
            "execution_verdict":execution_status,"required_invocation_fidelity":fidelity,"dispatcher":enforcement,
            "returned_models":[{"requested":k[0],"returned":k[1],"count":v} for k,v in sorted(returned.items())],
            "usage_metered_usd_before_credits":{m:str(usage_by_model[m]) for m in MODELS},
            "unknown_usage_slots":unknown_cost,"unknown_usage_reservation_usd":str(uncertain_reserve)},line_items


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--write-results",type=Path)
    args = parser.parse_args()
    if args.run:
        summary, observations = summarize(args.run)
        if args.write_results:
            args.write_results.mkdir(parents=True,exist_ok=True)
            (args.write_results / "results.json").write_bytes(json_bytes(summary))
            (args.write_results / "observations.jsonl").write_bytes(b"".join(
                (json.dumps(o,sort_keys=True,ensure_ascii=False) + "\n").encode() for o in observations))
    else:
        if args.write_results:
            parser.error("--write-results requires --run")
        summary = verify_instrument()
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
