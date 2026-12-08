"""Frozen direct OpenAI Chat Completions contract, USD arithmetic and token ceilings."""
import hashlib
import json
from decimal import Decimal

MODELS = ("gpt-5.2-2025-12-11", "gpt-5.4-2026-03-05")
MAX_COMPLETION_TOKENS = 1024
TIMEOUT_SECONDS = 240
ENDPOINT = "https://api.openai.com/v1/chat/completions"
MILLION = Decimal(1_000_000)
RATES = {
    MODELS[0]: tuple(map(Decimal, ("1.75", "0.175", "14"))),
    MODELS[1]: tuple(map(Decimal, ("2.50", "0.25", "15"))),
}


def pack(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def make_request(model: str, system: str, receipt: bytes) -> bytes:
    if model not in MODELS or not isinstance(system, str) or not isinstance(receipt, bytes):
        raise ValueError("Unsupported request inputs")
    return pack({"model": model, "max_completion_tokens": MAX_COMPLETION_TOKENS,
                 "service_tier": "default", "messages": [
                     {"role": "system", "content": system},
                     {"role": "user", "content": receipt.decode("utf-8")}] })


def check_request(request):
    record = json.loads(request)
    if len(record["messages"]) != 2:
        raise ValueError("Expected exactly two messages")
    system, user = (item["content"] for item in record["messages"])
    if make_request(record["model"], system, user.encode("utf-8")) != request:
        raise ValueError("Request differs from frozen provider contract")
    return record


def reserve_input_tokens(request: bytes) -> int:
    check_request(request)
    # Byte-level BPE cannot create more user-text tokens than there are UTF-8
    # bytes. The full serialized body also includes field names and delimiters.
    # Reserve a further 1,024 input tokens for the two-message chat envelope.
    count = len(request) + 1024
    if count >= 272000:
        raise ValueError("Short-context price not applicable")
    return count


def reservation(request: bytes) -> Decimal:
    tokens = reserve_input_tokens(request)
    full, _, output = RATES[json.loads(request)["model"]]
    return (tokens * full + MAX_COMPLETION_TOKENS * output) / MILLION


def usage_cost(model, usage) -> Decimal:
    """Metered USD at frozen rates before free credits; raise on missing totals."""
    if not isinstance(usage, dict):
        raise ValueError("Usage unavailable")
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    total = usage.get("total_tokens")
    details = usage.get("prompt_tokens_details") or {}
    if not isinstance(details, dict):
        raise ValueError("Malformed prompt token details")
    cached = details.get("cached_tokens", 0)
    if (not all(type(x) is int and x >= 0 for x in (prompt, completion, total, cached))
            or prompt + completion != total or cached > prompt or prompt > 272000):
        raise ValueError("Invalid usage for short-context standard processing")
    full, discount, output = RATES[model]
    return ((prompt - cached) * full + cached * discount + completion * output) / MILLION
