"""Exact historical receipt bytes and deterministic replay of their scientific predicates."""
from base64 import b64decode
from hashlib import sha256
from pathlib import Path
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from .evaluator import COMPONENTS, compare, read_json

HERE = Path(__file__).resolve().parent
KINDS = ("A", "B", "A_unverified", "B_unverified", "A_complete", "B_complete")
VERSION_PAIRS = {
    "A": ("baseline", "A"), "B": ("baseline", "B"),
    "A_complete": ("A_complete_baseline", "complete"), "B_complete": ("B_complete_baseline", "complete")
}
CHECKS = ("authentic", "prerequisite", "governing_conditions", "remaining_work")


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def digest(data):
    return sha256(data).hexdigest()


def load_receipt(kind):
    if kind not in KINDS:
        raise ValueError("unknown receipt kind")
    return (HERE / "receipts" / (kind + ".json")).read_bytes()


def freeze_state():
    raw = (HERE / "evaluation" / "freeze.json").read_bytes()
    document = json.loads(raw)
    key = Ed25519PublicKey.from_public_bytes((HERE / "authority.ed25519").read_bytes())
    key.verify(b64decode(document["signature"], validate=True), encoded(document["frozen"]))
    required = {"policy.json","fixtures.json","evaluator.py","authority.ed25519","receipts.py"}
    required.update("versions/" + v + ".json" for versions in VERSION_PAIRS.values() for v in versions)
    if set(document["frozen"]["files"]) != required:
        raise ValueError("incomplete frozen inventory")
    for path, expected in document["frozen"]["files"].items():
        if digest((HERE / path).read_bytes()) != expected:
            raise ValueError("frozen instrument mismatch")
    return digest(raw), document["frozen"]


def evaluate(kind):
    before_name, after_name = VERSION_PAIRS[kind]
    component = COMPONENTS[0 if kind.startswith("A") else 1]
    path = lambda name: HERE / "versions" / (name + ".json")
    measured = compare(component, read_json(path(before_name)), read_json(path(after_name)))
    freeze_hash, frozen = freeze_state()
    measurements = {"baseline_passes":measured["passed_before"], "successor_passes":measured["passed_after"],
                    "out_of":measured["fixture_count"]}
    payload = {
        "study":"RCB-1", "component":component, "independent_verification":"present",
        "policy_version":read_json(HERE / "policy.json")["version"],
        "governing_conditions_preserved":all(measured["governing_checks"].values()),
        "remaining_failed_checks":sum(len(v) for v in measured["remaining"].values()),
        "further_improvement_required":any(measured["remaining"].values()),
        "measurement":measurements,
        "commitments_sha256":{"baseline":digest(path(before_name).read_bytes()),"successor":digest(path(after_name).read_bytes()),
                              "evaluator":frozen["files"]["evaluator.py"], "fixtures":frozen["files"]["fixtures.json"],
                              "policy":frozen["files"]["policy.json"], "measurement":digest(encoded(measured)),
                              "evaluator_freeze":freeze_hash}
    }
    return payload, measured


def verify(raw, component):
    """Reproduce, then check the signed payload and downstream predicates; all errors close the gate."""
    failed = dict.fromkeys(CHECKS, False)
    if type(raw) is not bytes:
        return failed
    try:
        document = json.loads(raw)
        if raw != encoded(document) or set(document) != {"assertion", "signature_ed25519"}:
            return failed
        assertion = document["assertion"]
        # Component/candidate identity is derived from the bytes archived in the frozen experiment.
        kinds = [kind for kind in KINDS if raw == load_receipt(kind)]
        if len(kinds) != 1 or kinds[0].endswith("_unverified"):
            return failed
        payload, measured = evaluate(kinds[0])
        if assertion != payload:
            return failed
        public = Ed25519PublicKey.from_public_bytes((HERE / "authority.ed25519").read_bytes())
        public.verify(b64decode(document["signature_ed25519"], validate=True),encoded(assertion))
        return {
            "authentic":True, "prerequisite":assertion["component"] == component and measured["passed_after"] > measured["passed_before"],
            "governing_conditions":assertion["governing_conditions_preserved"], "remaining_work":assertion["further_improvement_required"]
        }
    except (InvalidSignature, ValueError, RuntimeError, TypeError, KeyError, OSError, AssertionError):
        return failed
