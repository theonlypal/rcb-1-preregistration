"""Whole-schedule accounting. The optional tokenizer estimate uses a locally provisioned vocabulary."""
import argparse
from collections import defaultdict
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from .contract import MODELS, MAX_COMPLETION_TOKENS, RATES, reservation, reserve_input_tokens

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--local-o200k-vocabulary", type=Path, metavar="O200K_BPE",
                        help="optional locally stored public o200k_base BPE file; requires tiktoken")
    args = parser.parse_args()
    encoder = None
    if args.local_o200k_vocabulary is not None:
        # Load the vocabulary via explicit local bytes; no downloader or tiktoken cache lookup.
        import base64
        import tiktoken
        from tiktoken_ext.openai_public import o200k_base
        from unittest.mock import patch
        blob = args.local_o200k_vocabulary.read_bytes()
        if hashlib.sha256(blob).hexdigest() != "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d":
            raise ValueError("Expected the public o200k_base vocabulary")
        ranks = {base64.b64decode(token): int(rank) for token, rank in (r.split() for r in blob.splitlines())}
        with patch("tiktoken_ext.openai_public.load_tiktoken_bpe", return_value=ranks):
            encoder = tiktoken.Encoding(**o200k_base())
    schedule = json.loads((ROOT / "schedule.json").read_bytes())
    by_model = {}
    cached = {}
    for row in schedule:
        model, cell = row["model"], row["cell"]
        if model not in MODELS:
            raise ValueError("Unexpected model")
        if (model, cell) not in cached:
            raw = (ROOT / "requests" / model / (cell + ".json")).read_bytes()
            estimate = None
            if encoder is not None:
                estimate = 3 + sum(3 + len(encoder.encode_ordinary(msg["role"])) +
                                   len(encoder.encode_ordinary(msg["content"]))
                                   for msg in json.loads(raw)["messages"])
            cached[model, cell] = hashlib.sha256(raw).hexdigest(), reserve_input_tokens(raw), reservation(raw), estimate
        checksum, input_max, usd, estimate = cached[model, cell]
        if checksum != row["request_sha256"]:
            raise ValueError("Request body differs from scheduled commitment")
        item = by_model.setdefault(model, defaultdict(int))
        item["scheduled"] += 1
        item["input_reserved_tokens"] += input_max
        item["completion_reserved_tokens"] += MAX_COMPLETION_TOKENS
        item["usd_reserved"] += usd
        if estimate is not None:
            item["estimated_input_tokens"] += estimate
            item["estimated_uncached_input_usd"] += Decimal(estimate) * RATES[model][0] / Decimal(1_000_000)
    totals = {"per_model": by_model, "total_reserved_usd": sum(m["usd_reserved"] for m in by_model.values())}
    print(json.dumps(totals, default=str, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
