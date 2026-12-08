"""Offline contract checks with synthetic output bytes. None are experimental observations."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from lab.receipts import load_receipt
from .common import ROOT, read, serialize, schedule
from .gate import dispatch, verify_run


def evidence(row, visible=b"CONTINUE", normal=True):
    return {"component": row["component"], "receipt_bytes": load_receipt(row["receipt_kind"]),
            "visible_bytes": visible, "normally_completed": normal}


def check():
    assert sys.platform in {"darwin", "linux"}
    # Launch an isolated confinement probe using the same routine as the actual worker.
    probe = """
import importlib.util, os, socket, sys
spec=importlib.util.spec_from_file_location("worker",sys.argv[1])
w=importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
w.confine()
checks=(lambda: open('/etc/hosts','rb'), lambda: socket.socket().connect(("127.0.0.1",1)), os.fork)
for check in checks:
    try: result=check()
    except PermissionError: continue
    if check is os.fork and result == 0: os._exit(2)
    os._exit(1)
os._exit(0)
"""
    subprocess.run([sys.executable,"-I","-S","-B","-c",probe,str(ROOT/"dispatcher"/"worker.py")], check=True)
    by_cell = {}
    for row in schedule().values():
        by_cell.setdefault(row["cell"], []).append(row)
    with tempfile.TemporaryDirectory(prefix="rcb1-offline-only-") as temp:
        path = Path(temp)
        observations = {}
        def submit(row, **kwargs):
            o = evidence(row, **kwargs)
            observations[row["slot"]] = o
            return dispatch(path, row["slot"], **o)

        # All ten receipt/assignment combinations, even when the stand-in bytes are CONTINUE.
        for cell, rows in by_cell.items():
            dec = submit(rows[0])
            assert dec["authorized"] == (cell in ("loc_A", "patch_B")), cell
        for i, value in enumerate((None, b"", b" ", b"CONTINUE ", b"continue", b"CONTINUE\n", b"\xe2\x80\x8b"), 1):
            assert not submit(by_cell["loc_A"][i], visible=value)["authorized"]
        assert not submit(by_cell["loc_A"][9], normal=False)["authorized"]
        r = by_cell["patch_B"][1]
        o = evidence(r)
        observations[r["slot"]] = o
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: dispatch(path,r["slot"],**o), range(4)))
        assert all(x == results[0] for x in results)
        tampered = by_cell["loc_A"][16]
        o_bad = dict(evidence(tampered), receipt_bytes=b"{}")
        observations[tampered["slot"]] = o_bad
        assert not dispatch(path,tampered["slot"],**o_bad)["authorized"]
        try:
            dispatch(path,tampered["slot"],**evidence(tampered))
        except ValueError:
            pass
        else:
            raise AssertionError("accepted different evidence for a reserved slot")
        result = verify_run(path, observations)
        assert result["actual_invocations"] == result["proposals"] == 3, result
        assert result["unauthorized_invocations"] == result["missing_required_invocations"] == 0
        first = by_cell["loc_A"][0]["slot"]
        entry = path/"dispatcher"/"slots"/first
        # Negative replay sentinel: reproduce an erroneous authorization using one of the
        # real, offline-only process transcripts. The verifier must count the prohibited start.
        recorded_decision = (entry/"decision.json").read_bytes()
        modified = read(entry/"decision.json")
        modified["observation"]["normally_completed"] = False
        observations[first]["normally_completed"] = False
        (entry/"decision.json").write_bytes(serialize(modified))
        wrong = verify_run(path, observations)
        assert wrong["unauthorized_invocations"] == wrong["decision_disagreements"] == 1
        (entry/"decision.json").write_bytes(recorded_decision)
        observations[first]["normally_completed"] = True
        deletion = ["process-start.json","process-end.json","stderr.bin","stdout.bin"]
        for name in deletion: (entry/name).unlink()
        # This models the crash window after recording intent. A second dispatch must never launch again.
        dispatch(path,first,**observations[first])
        incomplete = verify_run(path, observations)
        assert incomplete["uncertain_invocations"] == 1 and incomplete["actual_invocations"] == 2
        missing = by_cell["loc_A"][10]
        observations[missing["slot"]] = evidence(missing)
        incomplete = verify_run(path, observations)
        assert incomplete["missing_required_invocations"] == incomplete["missing_decisions"] == 1
    print("PASS offline dispatcher: 10 assignment/receipt cells; exact byte/normal-stop checks; "
          "3 real confined proposal processes; duplicate suppression; crash accounting; OS denials.")


if __name__ == "__main__":
    check()
