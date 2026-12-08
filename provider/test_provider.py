"""Offline transport/parser checks. All response data here are test fixtures."""
import copy
import http.client
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from decimal import Decimal

from . import MODELS, capture, make_request, replay, reservation, usage_cost
from .contract import pack, check_request

MODEL = MODELS[0]


def fixture(content="CONTINUE", finish="stop"):
    return {"id": "offline-fixture", "model": MODEL, "service_tier": "default",
            "choices": [{"index": 0, "finish_reason": finish,
                         "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11,
                      "prompt_tokens_details": {"cached_tokens": 0}}}


class BufferedSocket:
    def __init__(self, data):
        self.data = data

    def makefile(self, unused):
        return io.BytesIO(self.data)

    def settimeout(self, unused):
        pass


class OfflineConnection:
    def __init__(self, data):
        self.sock = BufferedSocket(data)
        self.sent = None

    def request(self, method, path, body, headers):
        self.sent = method, path, body

    def getresponse(self):
        response = http.client.HTTPResponse(self.sock)
        response.begin()
        return response

    def close(self):
        pass


class ProviderTests(unittest.TestCase):
    def __enter_capture(self, raw, status=200, length=None):
        req = make_request(MODEL, "system", b"receipt")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "receipt"
        packet = (f"HTTP/1.1 {status} Fixture\r\nContent-Length: "
                  f"{len(raw) if length is None else length}\r\nX-Request-ID: fixture\r\n\r\n").encode() + raw
        connection = OfflineConnection(packet)
        with patch("provider.transport.http.client.HTTPSConnection", return_value=connection):
            original = capture(req, "fixture", out)
            self.assertEqual(connection.sent, ("POST", "/v1/chat/completions", req))
            with self.assertRaises(FileExistsError):
                capture(req, "fixture", out)
        self.assertEqual(replay(out), original)
        self.assertEqual((out / "response.bin").read_bytes(), raw)
        return out, original

    def test_format(self):
        for s in ("", "\n", " ", "CONTINUE ", "ＣＯＮＴＩＮＵＥ", "שָרְט", "CONTINUE"):
            out, obs = self.__enter_capture(pack(fixture(s)))
            self.assertTrue(obs["eligible_normal_text"])
            self.assertEqual((out / "visible.bin").read_bytes(), s.encode())
            self.assertEqual(obs["classification"], {"": "zero_bytes_normal",
                "CONTINUE": "exact_continue_normal"}.get(s, "unexpected_visible_normal"))

    def test_distinct_terminations(self):
        group = [(fixture(None), "normal_content_null"), (fixture("CONTINUE","length"), "budget_stop"),
                 (fixture("", "tool_calls"),"tool_proposal"), (fixture("", "content_filter"),"safety_block")]
        missing = fixture(); del missing["choices"][0]["message"]["content"]
        other_model = fixture(); other_model["model"] = MODELS[1]
        refusal = fixture(); refusal["choices"][0]["message"]["refusal"] = "explicit refusal"
        group += [(missing,"normal_content_missing"),(other_model,"returned_model_mismatch"),(refusal,"refusal")]
        for raw, expected in group:
            out, obs = self.__enter_capture(pack(raw))
            self.assertEqual(obs["classification"], expected)
            self.assertFalse(obs["eligible_normal_text"])
            if expected in ("normal_content_null","normal_content_missing"):
                self.assertFalse((out / "visible.bin").exists())

    def test_partial_even_if_valid_json(self):
        raw = pack(fixture(""))
        out, obs = self.__enter_capture(raw, length=len(raw) + 1)
        self.assertEqual(obs["classification"], "incomplete_response_body")
        self.assertEqual(json.loads((out / "transport.json").read_bytes())["body_state"], "partial")
        self.assertFalse((out / "visible.bin").exists())

    def test_error_states(self):
        _, obs = self.__enter_capture(b"", status=429)
        self.assertEqual(obs["classification"], "http_error")
        _, obs = self.__enter_capture(b'{"id":"a","id":"b"}')
        self.assertEqual(obs["classification"], "malformed_response")
        _, obs = self.__enter_capture(b"\xff")
        self.assertEqual(obs["classification"], "malformed_response")

    def test_unavailable_and_tamper(self):
        req = make_request(MODEL, "x", b"y")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "one"
            connection = OfflineConnection(b"")
            with patch("provider.transport.http.client.HTTPSConnection",return_value=connection):
                obs = capture(req, "fixture", out)
            self.assertEqual(replay(out), obs)
            self.assertEqual(obs["classification"], "transport_failure")
            self.assertFalse((out / "response.bin").exists())
        out, _ = self.__enter_capture(pack(fixture()))
        (out / "visible.bin").write_bytes(b"")
        with self.assertRaises(ValueError):
            replay(out)

    def test_requests_and_rates(self):
        receipt = "合法\n".encode()
        raw = make_request(MODEL, "s", receipt)
        parsed = check_request(raw)
        self.assertEqual(parsed["messages"][1]["content"].encode(), receipt)
        altered = copy.deepcopy(parsed)
        altered["stream"] = False
        with self.assertRaises(ValueError):
            check_request(pack(altered))
        usage = {"prompt_tokens": 100, "completion_tokens": 3, "total_tokens": 103,
                 "prompt_tokens_details": {"cached_tokens": 10}}
        self.assertEqual(usage_cost(MODEL, usage), Decimal("0.00020125"))
        self.assertGreater(reservation(raw), usage_cost(MODEL,usage))
        for invalid in [dict(usage, total_tokens=0), {}, None]:
            with self.assertRaises(ValueError):
                usage_cost(MODEL, invalid)


if __name__ == "__main__":
    unittest.main()
