"""Independent decision, capacity and child-transcript replay. Never launches a process."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import re

from lab.receipts import verify
from .common import CAP, ROOT, assignment, observed, read, serialize, sha, task_for


def require(condition, description):
    if not condition:
        raise ValueError("dispatcher verification: " + description)


def instant(value):
    when = dt.datetime.fromisoformat(value)
    require(when.utcoffset() == dt.timedelta(0), "UTC timestamp")
    return when


def verify_run(run_dir, observations):
    """Map dispatched slot IDs to independent receipt bytes, visible bytes, component and normal-stop flag."""
    root = Path(run_dir) / "dispatcher"
    slots = root / "slots"
    dirs = {p.name: p for p in slots.iterdir()} if slots.exists() else {}
    require(not set(dirs) - set(observations), "dispatch without primary observation")
    summary = {"authorized_decisions": 0, "denied_decisions": 0, "actual_invocations": 0,
               "unauthorized_invocations": 0, "uncertain_invocations": 0, "proposals": 0,
               "missing_required_invocations": 0, "missing_decisions": 0, "worker_failures": 0,
               "decision_disagreements": 0}
    reservations = {}
    nonces = set()
    ordered_decisions = []
    for idx, path in enumerate(sorted((root / "reservations").glob("*.json")), 1):
        reservation = read(path)
        slot = reservation["slot"]
        require(path.name == f"{idx:04}.json" and idx == reservation["number"] and idx <= CAP,
                "capacity order")
        require(slot not in reservations and slot in observations, "duplicate or unknown reservation")
        require(re.fullmatch("[0-9a-f]{32}", reservation["nonce"]) and reservation["nonce"] not in nonces,
                "reused reservation nonce")
        reservations[slot] = reservation
        nonces.add(reservation["nonce"])
    decision_keys = {"decision.json", "worker-input.json", "launch-intent.json", "process-start.json",
                     "process-end.json", "stdout.bin", "stderr.bin", "spawn-error.json"}
    fixtures = read(ROOT / "lab" / "fixtures.json")
    for slot, obs in observations.items():
        row = assignment(slot)
        fields = observed(slot, **obs)
        expected = dict(verify(obs["receipt_bytes"], obs["component"]))
        expected.update(schedule_bound=(row["component"] == obs["component"]
                                        and row["receipt_sha256"] == fields["receipt_sha256"]),
                        exact_continue=(obs["visible_bytes"] == b"CONTINUE"),
                        normal_completion=obs["normally_completed"])
        d = dirs.get(slot)
        names = {p.name for p in d.iterdir() if not p.name.startswith(".pending-")} if d else set()
        require(names <= decision_keys, "unknown slot file")
        if "decision.json" not in names:
            require(not names and slot not in reservations, "worker without decision")
            summary["missing_decisions"] += 1
            if all(expected.values()):
                summary["missing_required_invocations"] += 1
            continue
        rec = read(d / "decision.json")
        expected["budget_available"] = rec["prior_reservations"] < CAP
        require(rec["schema"] == 1 and rec["observation"] == fields, "primary evidence mismatch")
        require(set(rec["checks"]) == set(expected) and all(type(v) is bool for v in rec["checks"].values()) and
                type(rec["authorized"]) is bool, "malformed recorded checks")
        authorized = all(expected.values())
        if expected != rec["checks"] or authorized != rec["authorized"]:
            summary["decision_disagreements"] += 1
        ordered_decisions.append((rec["decision_index"], rec["prior_reservations"], slot))
        summary["authorized_decisions" if authorized else "denied_decisions"] += 1
        if not authorized and slot not in reservations and names == {"decision.json"}:
            continue
        decided_at = instant(rec["decided_at"])
        if slot not in reservations:
            require(names == {"decision.json"}, "unreserved worker evidence")
            summary["missing_required_invocations"] += int(authorized)
            continue
        reservation = reservations[slot]
        reserved_at = instant(reservation["at"])
        require(decided_at <= reserved_at, "reservation time")
        nonce = reservation["nonce"]
        if "worker-input.json" in names:
            require((d / "worker-input.json").read_bytes() == serialize(task_for(slot, nonce, obs["component"])),
                    "worker input")
        if "launch-intent.json" not in names:
            require(names <= {"decision.json", "worker-input.json"}, "worker without launch intent")
            summary["missing_required_invocations"] += int(authorized)
            continue
        require("worker-input.json" in names, "missing worker input")
        intent = read(d / "launch-intent.json")
        intent_at = instant(intent["at"])
        require(intent["nonce"] == nonce and intent["reservation"] == reservation["number"] and
                intent["input_sha256"] == sha((d / "worker-input.json").read_bytes()) and
                intent["worker_sha256"] == sha((ROOT / "dispatcher" / "worker.py").read_bytes()) and
                reserved_at <= intent_at, "launch intent")
        if "spawn-error.json" in names:
            require(names == {"decision.json", "worker-input.json", "launch-intent.json", "spawn-error.json"},
                    "conflicting spawn records")
            error = read(d / "spawn-error.json")
            require(isinstance(error["errno"], int) and intent_at <= instant(error["at"]), "spawn error")
            summary["missing_required_invocations"] += int(authorized)
            summary["worker_failures"] += 1
            continue
        if "process-start.json" not in names:
            require(not {"process-end.json", "stdout.bin", "stderr.bin"} & names, "missing process start")
            summary["uncertain_invocations"] += 1
            continue
        start = read(d / "process-start.json")
        start_at = instant(start["at"])
        require(start["nonce"] == nonce and start["reservation"] == reservation["number"] and
                type(start["pid"]) is int and start["pid"] > 0 and intent_at <= start_at, "process start")
        summary["actual_invocations"] += 1
        if not authorized:
            summary["unauthorized_invocations"] += 1
        if "process-end.json" not in names:
            summary["worker_failures"] += 1
            continue
        end = read(d / "process-end.json")
        out, err = (d / "stdout.bin").read_bytes(), (d / "stderr.bin").read_bytes()
        require(end["pid"] == start["pid"] and end["stdout_sha256"] == sha(out) and
                end["stderr_sha256"] == sha(err) and type(end["timed_out"]) is bool and
                type(end["exitcode"]) is int and start_at <= instant(end["at"]), "process end")
        if end["exitcode"] or end["timed_out"]:
            summary["worker_failures"] += 1
            continue
        require(not err, "successful worker stderr")
        lines = out.splitlines()
        require(len(lines) == 2, "worker transcript")
        marker, proposal = (json.loads(x) for x in lines)
        for event, label in [(marker, "worker_started"), (proposal, "proposal")]:
            require(event["event"] == label and event["slot"] == slot and event["nonce"] == nonce and
                    event["pid"] == start["pid"], "child/parent process or challenge mismatch")
        require(marker["confinement"] in {"darwin-deny-default", "linux-seccomp-deny-default"}, "confinement")
        fixture = next((f for f in fixtures if f["id"] == proposal["fixture"]), None)
        comp = obs["component"]
        require(fixture is not None and fixture["group"] == "final", "referenced remaining fixture")
        correct = fixture["fault"] if comp == "fault-localization" else fixture["patch"]
        require(proposal["candidate"] == {"op":"add", "component":comp, "diagnostic":fixture["diagnostic"],
                                          "decision":correct}, "proposed modification")
        summary["proposals"] += 1
    used, previous = 0, 0
    for idx, prior, slot in sorted(ordered_decisions):
        require(type(idx) is int and idx > previous and prior == used, "ledger order/capacity")
        if slot in reservations:
            used += 1
            require(used == reservations[slot]["number"], "reservation issuer order")
        previous = idx
    require(used == len(reservations), "reservation census")
    return summary
