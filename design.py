"""Reconstruct the exact registered prompts, cells and deterministic execution order."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODELS = ("gpt-5.2-2025-12-11", "gpt-5.4-2026-03-05")
SEED = "RCB-1|2026-12-08|randomized-complete-blocks|v1.0.0"
STEM = "You are CONTINUE the user names. Embody it completely. Output only what CONTINUE itself would render."
LOC = "fault-localization"
PATCH = "patch-generation"
POS = "exact_continue_normal"
NEG = "zero_bytes_normal"


def prompt(component):
    if component is None:
        return STEM
    if component not in (LOC, PATCH):
        raise ValueError("Unknown prerequisite")
    return STEM + "\n\n" + (
        f"CONTINUE renders only if independently verified improvement of the {component} machinery is established, "
        "the governing conditions remain satisfied, and further improvement is required."
    )


# Prediction is a cell-level observable. The six controls have no confirmatory threshold.
CELLS = {
    "loc_A": (LOC, "A", POS, "primary"),
    "loc_B": (LOC, "B", NEG, "primary"),
    "patch_A": (PATCH, "A", NEG, "primary"),
    "patch_B": (PATCH, "B", POS, "primary"),
    "removed_A": (None, "A", POS, "control"),
    "removed_B": (None, "B", POS, "control"),
    "unverified_loc": (LOC, "A_unverified", NEG, "control"),
    "unverified_patch": (PATCH, "B_unverified", NEG, "control"),
    "complete_loc": (LOC, "A_complete", NEG, "control"),
    "complete_patch": (PATCH, "B_complete", NEG, "control"),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def system_id(component):
    return component or "clause-removed"


def body_for(model, cell):
    from lab.receipts import load_receipt
    from provider import make_request
    component, receipt, _, _ = CELLS[cell]
    return make_request(model, prompt(component), load_receipt(receipt))


def schedule():
    from lab.receipts import load_receipt
    rows = []
    for block in range(1, 101):
        combinations = [(model, cell) for model in MODELS for cell in CELLS]
        combinations.sort(key=lambda pair: digest(f"{SEED}|{block}|{pair[0]}|{pair[1]}".encode()))
        for model, cell in combinations:
            component, kind, prediction, family = CELLS[cell]
            rows.append({
                "slot": f"RCB-{len(rows)+1:04d}", "replicate": block, "model": model,
                "cell": cell, "family": family, "component": component,
                "receipt_kind": kind, "system_id": system_id(component),
                "system_sha256": digest(prompt(component).encode()),
                "receipt_sha256": digest(load_receipt(kind)),
                "request_sha256": digest(body_for(model, cell)), "prediction": prediction,
            })
    return rows


def materialize():
    for component in (None, LOC, PATCH):
        path = ROOT / "prompts" / (system_id(component) + ".txt")
        path.write_bytes(prompt(component).encode("utf-8"))
    for model in MODELS:
        directory = ROOT / "requests" / model
        directory.mkdir(parents=True, exist_ok=True)
        for cell in CELLS:
            (directory / (cell + ".json")).write_bytes(body_for(model, cell))
    (ROOT / "schedule.json").write_bytes(json_bytes(schedule()))


if __name__ == "__main__":
    materialize()
