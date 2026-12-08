"""Direct, single-attempt, non-streaming inference and exact local receipt replay."""
import datetime
import http.client
import json
import os
import time
from pathlib import Path

from .contract import ENDPOINT, TIMEOUT_SECONDS, check_request, digest
from .observation import observe


def _utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="microseconds")


def _save(path, value):
    # Escape provider metadata when necessary. Body and visible files always remain binary.
    payload = json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True,
                         separators=(",", ":")).encode("ascii") + b"\n"
    with path.open("xb") as output:
        output.write(payload)
        output.flush()
        os.fsync(output.fileno())


def _copy_response(reply, output, deadline, connection):
    """Read without dropping partial bytes if the peer closes or the read times out."""
    expected = reply.length  # http.client's parsed Content-Length (None for chunked bodies).
    received = 0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Response read deadline")
        if connection.sock is not None:
            connection.sock.settimeout(remaining)
        try:
            part = reply.read1(65536)
        except http.client.IncompleteRead as exc:
            output.write(exc.partial)
            raise
        if not part:
            break
        output.write(part)
        received += len(part)
    if expected is not None and received != expected:
        raise http.client.IncompleteRead(b"", expected - received)


def capture(request: bytes, key: str, directory: Path) -> dict:
    cfg = check_request(request)
    if not isinstance(key, str) or not key or not key.isascii() or any(c.isspace() for c in key):
        raise ValueError("Expected one OpenAI API key")
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    with (directory / "request.bin").open("xb") as output:
        output.write(request)
        output.flush()
        os.fsync(output.fileno())
    started = _utc()
    # A durable start marker precedes the first network operation. The same directory
    # cannot send twice, including when the process stops between send and receipt.
    _save(directory / "attempt.json", {"endpoint": ENDPOINT, "started_utc": started,
                                       "request_sha256": digest(request)})
    record = {"endpoint": ENDPOINT, "started_utc": started, "finished_utc": None,
              "headers_received_utc": None, "headers": {}, "http_status": None,
              "body_state": "unavailable", "response_sha256": None,
              "response_bytes": None, "request_sha256": digest(request),
              "request_bytes": len(request), "transport_error": None}
    connection = http.client.HTTPSConnection("api.openai.com", timeout=TIMEOUT_SECONDS)
    reply = None
    deadline = time.monotonic() + TIMEOUT_SECONDS
    try:
        connection.request("POST", "/v1/chat/completions", body=request,
                           headers={"Content-Type": "application/json",
                                    "Accept-Encoding": "identity", "Authorization": "Bearer " + key})
        reply = connection.getresponse()
        record["http_status"] = reply.status
        record["headers_received_utc"] = _utc()
        safe = {"content-type", "content-length", "content-encoding", "date",
                "x-request-id", "openai-processing-ms"}
        record["headers"] = {k.lower(): v for k, v in reply.getheaders() if k.lower() in safe}
        _save(directory / "headers.json", {"http_status": record["http_status"],
              "headers_received_utc": record["headers_received_utc"], "headers": record["headers"]})
        record["body_state"] = "partial"
        with (directory / "response.bin").open("xb") as output:
            _copy_response(reply, output, deadline, connection)
            output.flush()
            os.fsync(output.fileno())
        record["body_state"] = "complete"
    except (OSError, http.client.HTTPException) as exc:
        # Exception messages can carry private network context. Class identifies the failure.
        record["transport_error"] = type(exc).__name__
    finally:
        if reply is not None:
            reply.close()
        connection.close()
    record["finished_utc"] = _utc()
    body_file = directory / "response.bin"
    body = body_file.read_bytes() if body_file.exists() else None
    if body is not None:
        record.update(response_sha256=digest(body), response_bytes=len(body))
    _save(directory / "transport.json", record)
    observation, visible = observe(cfg["model"], record, body)
    if visible is not None:
        with (directory / "visible.bin").open("xb") as local:
            local.write(visible)
    _save(directory / "observation.json", observation)
    return observation


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def replay(directory: Path) -> dict:
    directory = Path(directory)
    request = (directory / "request.bin").read_bytes()
    started = json.loads((directory / "attempt.json").read_bytes())
    transport = json.loads((directory / "transport.json").read_bytes())
    _require(started == {"endpoint": ENDPOINT, "started_utc": transport["started_utc"],
                         "request_sha256": digest(request)}, "Attempt commitment mismatch")
    _require(transport["endpoint"] == ENDPOINT and transport["request_sha256"] == digest(request)
             and transport["request_bytes"] == len(request), "Request commitment mismatch")
    first = datetime.datetime.fromisoformat(transport["started_utc"])
    last = datetime.datetime.fromisoformat(transport["finished_utc"])
    _require(first.tzinfo is not None and last.tzinfo is not None and first <= last,
             "Invalid capture time order")
    model = check_request(request)["model"]
    body_file = directory / "response.bin"
    body = body_file.read_bytes() if body_file.exists() else None
    state = transport["body_state"]
    _require(state in ("complete", "partial", "unavailable"), "Unexpected capture state")
    _require((body is None) == (state == "unavailable"), "Body availability mismatch")
    _require(transport["response_sha256"] == (digest(body) if body is not None else None)
             and transport["response_bytes"] == (len(body) if body is not None else None),
             "Response commitment mismatch")
    _require((state == "complete") == (transport["transport_error"] is None),
             "Transport success state mismatch")
    header_file = directory / "headers.json"
    _require(header_file.exists() == (transport["http_status"] is not None),
             "HTTP receipt availability mismatch")
    if header_file.exists():
        _require(json.loads(header_file.read_bytes()) ==
                 {k: transport[k] for k in ("http_status", "headers_received_utc", "headers")},
                 "HTTP receipt mismatch")
        at = datetime.datetime.fromisoformat(transport["headers_received_utc"])
        _require(first <= at <= last, "Invalid HTTP receipt time order")
        stated_length = transport["headers"].get("content-length")
        if state == "complete" and stated_length is not None:
            _require(int(stated_length) == len(body), "Content-Length mismatch")
    observation, visible = observe(model, transport, body)
    _require(observation == json.loads((directory / "observation.json").read_bytes()),
             "Stored observation differs from fresh classification")
    visible_file = directory / "visible.bin"
    _require(visible_file.exists() == (visible is not None), "Visible output availability mismatch")
    if visible is not None:
        _require(visible == visible_file.read_bytes(), "Visible UTF-8 differs from captured response")
    return observation
