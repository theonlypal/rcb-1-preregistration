"""Execute the registered study sequentially; each durable admission precedes one HTTP attempt."""
import argparse
import datetime
from decimal import Decimal
import fcntl
import json
import os
from pathlib import Path
import sys

from design import ROOT, digest, json_bytes


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def record(path, value):
    with path.open("xb") as handle:
        handle.write(json_bytes(value))
        handle.flush()
        os.fsync(handle.fileno())
    parent = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def frozen_schedule():
    return json.loads((ROOT / "schedule.json").read_bytes())


def frozen_body(row):
    body = (ROOT / "requests" / row["model"] / (row["cell"] + ".json")).read_bytes()
    if digest(body) != row["request_sha256"]:
        raise ValueError(f"Request digest mismatch at {row['slot']}")
    return body


def expenditure(rows):
    from provider import reservation
    from collections import defaultdict
    totals = defaultdict(Decimal)
    for row in rows:
        totals[row["model"]] += reservation(frozen_body(row))
    return totals


def authorize(run_dir, cap, rows):
    maximum = sum(expenditure(rows).values())
    if not cap.is_finite() or cap < maximum:
        raise ValueError(f"Whole-schedule admission requires USD {maximum:f}")
    settings = {"study": "RCB-1", "tag": "v1.0.0",
                "frozen_manifest_sha256": digest((ROOT / "SHA256SUMS").read_bytes()),
                "schedule_sha256": digest((ROOT / "schedule.json").read_bytes()),
                "whole_schedule_reservation_usd": format(maximum, "f"),
                "authorized_usd": format(cap, "f"), "worker_limit": 400,
                "max_provider_attempts": 2000}
    target = run_dir / "authorization.json"
    if target.exists():
        existing = json.loads(target.read_bytes())
        if settings != {k: existing[k] for k in settings}:
            raise ValueError("Run identity or spending authorization differs from its original admission.")
    else:
        record(target, {**settings, "created_utc": utc()})


def evidence_for_dispatch(row, directory, observation):
    from lab.receipts import load_receipt
    visible = directory / "visible.bin"
    return dict(component=row["component"], receipt_bytes=load_receipt(row["receipt_kind"]),
                visible_bytes=visible.read_bytes() if visible.is_file() else None,
                normally_completed=observation["eligible_normal_text"])


def execute(run_dir, cap, key):
    from dispatcher.gate import dispatch
    from provider import capture, replay, reservation, usage_cost
    from verify import verify_instrument
    verify_instrument()
    rows = frozen_schedule()
    run_dir.mkdir(parents=True, exist_ok=True)
    if run_dir == ROOT or ROOT in run_dir.parents:
        raise ValueError("Store execution evidence outside the preregistration checkout.")
    with (run_dir / "executor.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        authorize(run_dir, cap, rows)
        admissions = run_dir / "admissions"
        trials = run_dir / "trials"
        done = run_dir / "completed"
        for path in (admissions, trials, done):
            path.mkdir(exist_ok=True)
        charged_or_reserved = Decimal(0)
        total_remaining = sum(expenditure(rows).values())
        for row in rows:
            body = frozen_body(row)
            reserve = reservation(body)
            total_remaining -= reserve
            if charged_or_reserved + reserve + total_remaining > cap:
                raise RuntimeError("Metered expenditure exceeds the prepaid admission margin; no further calls admitted.")
            slot = row["slot"]
            admitted = admissions / (slot + ".json")
            completed = done / (slot + ".json")
            directory = trials / slot
            if completed.exists():
                if not admitted.exists():
                    raise ValueError("Missing admission for " + slot)
                cp = json.loads(completed.read_bytes())
                if cp.get("recovery") == "no_complete_capture":
                    charged_or_reserved += reserve
                    continue
                obs = replay(directory)
                if cp["observation_sha256"] != digest((directory / "observation.json").read_bytes()):
                    raise ValueError("Completed slot commitment differs: " + slot)
            else:
                if admitted.exists():
                    # A durable admission consumes this slot even if the process died before send.
                    if not (directory / "observation.json").is_file():
                        record(completed, {"slot":slot, "completed_utc":utc(), "recovery":"no_complete_capture"})
                        charged_or_reserved += reserve
                        continue
                    obs = replay(directory)
                else:
                    record(admitted, {"slot": slot, "admitted_utc": utc(), "request_sha256": digest(body)})
                    obs = capture(body, key, directory)
                # A slot directory always precedes any possible child launch. Never start it twice.
                gate_slot = run_dir / "dispatcher" / "slots" / slot
                if not gate_slot.exists():
                    dispatch(run_dir, slot, **evidence_for_dispatch(row, directory, obs))
                record(completed, {"slot": slot, "completed_utc": utc(),
                                   "observation_sha256": digest((directory / "observation.json").read_bytes())})
            try:
                charged_or_reserved += usage_cost(row["model"], obs["usage"])
            except ValueError:
                charged_or_reserved += reserve
        if not (run_dir / "finished.json").exists():
            record(run_dir / "finished.json", {"ended_utc": utc(), "scheduled": len(rows)})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("estimate")
    run = sub.add_parser("execute")
    run.add_argument("--run-dir", required=True, type=Path)
    run.add_argument("--authorized-usd", required=True, type=Decimal)
    args = p.parse_args()
    if args.command == "estimate":
        totals = expenditure(frozen_schedule())
        print(json.dumps({**{k: format(v, "f") for k, v in totals.items()},
                          "total_usd": format(sum(totals.values()), "f")}, indent=2))
        return
    key = os.environ.pop("OPENAI_API_KEY", "")
    if not key.strip():
        p.error("Set OPENAI_API_KEY for the direct OpenAI endpoint.")
    execute(args.run_dir.resolve(), args.authorized_usd, key)


if __name__ == "__main__":
    main()
