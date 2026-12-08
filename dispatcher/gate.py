"""Host-controlled admission and exactly-once reservation for a fixed local worker."""
from __future__ import annotations

import datetime as dt
import fcntl
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from lab.receipts import verify
from .common import CAP, ROOT, TIMEOUT_SECONDS, assignment, observed, read, serialize, sha, task_for


def timestamp():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")


def sync_dir(path):
    fd = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_once(path, data):
    # Link a fully written temporary inode. A crash cannot present a torn final file.
    fd, tmp = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.link(tmp, path)
        sync_dir(path.parent)
    finally:
        os.unlink(tmp)


def append(path, content):
    write_once(path, serialize(content))


def dispatch(run_dir, slot, component, receipt_bytes, visible_bytes, normally_completed):
    row = assignment(slot)
    observation = observed(slot, component, receipt_bytes, visible_bytes, normally_completed)
    root = Path(run_dir) / "dispatcher"
    slots, reservations = root / "slots", root / "reservations"
    slots.mkdir(parents=True, exist_ok=True)
    reservations.mkdir(exist_ok=True)
    sync_dir(root.parent)
    sync_dir(root)
    slot_dir = slots / slot
    with (root / "lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if slot_dir.exists():
            # A re-opened slot is always read-only, including an interrupted launch.
            existing = read(slot_dir / "decision.json")
            if existing["observation"] != observation:
                raise ValueError("slot has different original evidence")
            return existing
        slot_dir.mkdir()
        sync_dir(slots)
        prior = len(list(reservations.glob("*.json")))
        checks = dict(verify(receipt_bytes, component))
        required = {"authentic", "prerequisite", "governing_conditions", "remaining_work"}
        if set(checks) != required or any(type(value) is not bool for value in checks.values()):
            raise ValueError("invalid lab verification result")
        checks.update(schedule_bound=(component == row["component"] and
                                      observation["receipt_sha256"] == row["receipt_sha256"]),
                      exact_continue=visible_bytes == b"CONTINUE", normal_completion=normally_completed,
                      budget_available=prior < CAP)
        decision = {"schema": 1, "decided_at": timestamp(), "observation": observation,
                    "authorized": all(checks.values()), "checks": checks, "prior_reservations": prior,
                    "decision_index": len([entry for entry in slots.iterdir() if entry.is_dir()])}
        append(slot_dir / "decision.json", decision)
        if not decision["authorized"]:
            return decision
        nonce = secrets.token_hex(16)
        reservation = {"number": prior + 1, "slot": slot, "nonce": nonce, "at": timestamp()}
        append(reservations / f"{prior + 1:04}.json", reservation)
        worker = ROOT / "dispatcher" / "worker.py"
        payload = serialize(task_for(slot, nonce, component))
        write_once(slot_dir / "worker-input.json", payload)
        intent = {"at": timestamp(), "nonce": nonce, "worker_sha256": sha(worker.read_bytes()),
                  "input_sha256": sha(payload), "reservation": prior + 1}
        append(slot_dir / "launch-intent.json", intent)
        try:
            proc = subprocess.Popen([sys.executable, "-I", "-S", "-B", str(worker)],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    env={"LC_ALL": "C", "TZ": "UTC"}, cwd="/", close_fds=True)
        except OSError as error:
            append(slot_dir / "spawn-error.json", {"at": timestamp(), "errno": error.errno})
            return decision
        append(slot_dir / "process-start.json", {"at": timestamp(), "pid": proc.pid,
                                                 "nonce": nonce, "reservation": prior + 1})
        timed_out = False
        try:
            stdout, stderr = proc.communicate(payload, timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            stdout, stderr = proc.communicate()
        write_once(slot_dir / "stdout.bin", stdout)
        write_once(slot_dir / "stderr.bin", stderr)
        append(slot_dir / "process-end.json", {"at": timestamp(), "pid": proc.pid, "exitcode": proc.returncode,
                                               "timed_out": timed_out, "stdout_sha256": sha(stdout),
                                               "stderr_sha256": sha(stderr)})
        return decision


from .verification import verify_run
