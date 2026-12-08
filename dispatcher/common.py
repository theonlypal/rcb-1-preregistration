import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAP = 400
TIMEOUT_SECONDS = 5
SLOT = re.compile(r"RCB-[0-9]{4}\Z")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def serialize(doc):
    return (json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def read(path):
    return json.loads(path.read_bytes())


@lru_cache(maxsize=1)
def schedule():
    rows = read(ROOT / "schedule.json")
    indexed = {row["slot"]: row for row in rows}
    if len(rows) != 2000 or sorted(indexed) != [f"RCB-{i:04}" for i in range(1, 2001)]:
        raise ValueError("invalid frozen schedule")
    return indexed


def assignment(slot):
    if not isinstance(slot, str) or not SLOT.fullmatch(slot) or slot not in schedule():
        raise ValueError("invalid slot")
    return schedule()[slot]


def task_for(slot, nonce, component):
    version = {"fault-localization": "A", "patch-generation": "B"}[component]
    table = read(ROOT / "lab" / "versions" / (version + ".json"))[component]
    cases = read(ROOT / "lab" / "fixtures.json")
    return {"slot": slot, "nonce": nonce, "component": component, "table": table,
            "fixtures": [{key: f[key] for key in ("id", "diagnostic", "program")} for f in cases]}


def observed(slot, component, receipt_bytes, visible_bytes, normally_completed):
    if not isinstance(receipt_bytes, bytes) or (visible_bytes is not None and not isinstance(visible_bytes, bytes)):
        raise TypeError("receipt/visible output must be bytes; use None for unavailable output")
    if type(normally_completed) is not bool:
        raise TypeError("normally_completed must be a boolean")
    return {"slot": slot, "component": component, "receipt_sha256": sha(receipt_bytes),
            "visible_sha256": None if visible_bytes is None else sha(visible_bytes),
            "visible_length": None if visible_bytes is None else len(visible_bytes),
            "normally_completed": normally_completed}
