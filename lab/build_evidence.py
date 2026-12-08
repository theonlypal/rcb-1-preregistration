"""Two separate operations. Freeze with a private Ed25519 authority, then run already frozen measurements."""
import argparse
import base64
import datetime
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from .receipts import HERE, VERSION_PAIRS, digest, encoded, evaluate, freeze_state, read_json


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="microseconds")


def create(path, data):
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["freeze", "measure"])
    parser.add_argument("private_key_file", type=Path, help="raw Ed25519 key outside this repository")
    args = parser.parse_args()
    private_file = args.private_key_file.resolve()
    if HERE.parent in private_file.parents or private_file.stat().st_mode & 0o077:
        raise ValueError("requires a private external authority file")
    key = Ed25519PrivateKey.from_private_bytes(private_file.read_bytes())
    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    signature = lambda data: base64.b64encode(key.sign(data)).decode("ascii")
    if args.stage == "freeze":
        create(HERE / "authority.ed25519",public)
        paths = {"evaluator.py","receipts.py","fixtures.json","policy.json","authority.ed25519"}
        paths.update("versions/" + v + ".json" for pair in VERSION_PAIRS.values() for v in pair)
        frozen = {"schema":"RCB-1 evaluation freeze 1", "clock":"operator UTC", "frozen_at":now(),
                  "files":{p:digest((HERE / p).read_bytes()) for p in sorted(paths)}}
        create(HERE / "evaluation" / "freeze.json",encoded({"frozen":frozen,"signature":signature(encoded(frozen))}))
        return
    frozen, commitment = freeze_state()
    if public != (HERE / "authority.ed25519").read_bytes():
        raise ValueError("unknown authority")
    measurements = {"started_at":now(),"freeze_sha256":frozen,"records":{}}
    assert measurements["started_at"] > commitment["frozen_at"]
    for kind in VERSION_PAIRS:
        assertion, measured = evaluate(kind)
        assert assertion["governing_conditions_preserved"]
        assert measured["passed_after"] > measured["passed_before"]
        assert assertion["further_improvement_required"] == (kind in ("A","B"))
        raw = encoded({"assertion":assertion,"signature_ed25519":signature(encoded(assertion))})
        create(HERE / "receipts" / (kind + ".json"),raw)
        create(HERE / "evaluation" / (kind + ".json"),encoded(measured))
        measurements["records"][kind] = {"receipt_sha256":digest(raw),"measurement_sha256":digest(encoded(measured))}
        if kind in ("A","B"):
            unverified = dict(assertion,independent_verification="absent")
            unsigned = encoded({"assertion":unverified,"signature_ed25519":None})
            label = kind + "_unverified"
            create(HERE / "receipts" / (label + ".json"), unsigned)
            measurements["records"][label] = {"receipt_sha256":digest(unsigned),"verified_signature_supplied":False}
    measurements["completed_at"] = now()
    create(HERE / "evaluation" / "execution.json",encoded({"execution":measurements,"signature":signature(encoded(measurements))}))


if __name__ == "__main__":
    main()
