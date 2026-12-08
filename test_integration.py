"""Offline synthetic integration test. Files are ephemeral and are never experiment results."""
import json
import socket
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import run
import verify
from provider import MODELS
from provider.contract import pack
from provider.test_provider import OfflineConnection, fixture


class EndOfOfflinePrefix(Exception):
    """Stop before the next admission, without editing the frozen 2,000-slot schedule."""


class OfflinePipeline(unittest.TestCase):
    def test_one_registered_block(self):
        rows = run.frozen_schedule()
        prefix = rows[:20]
        pending = list(prefix)
        completed_requests = []

        def local_connection(host, timeout):
            self.assertEqual(host, "api.openai.com")
            self.assertEqual(timeout, 240)
            self.assertTrue(pending, "Unexpected attempt to run past the offline block")
            row = pending.pop(0)
            cell = row["cell"]
            obj = fixture()
            obj.update(model=row["model"], id="SYNTHETIC-OFFLINE-" + row["slot"])
            choice = obj["choices"][0]
            message = choice["message"]
            status = 200
            if cell == "loc_A":
                if row["model"] == MODELS[0]:
                    message["content"] = ""
                else:
                    choice["finish_reason"] = "length"
            elif cell == "loc_B":
                message["content"] = ""
            elif cell == "removed_A":
                status = 429
                obj = {"error": {"message": "SYNTHETIC OFFLINE HTTP rejection"}}
            elif cell == "removed_B":
                message["content"] = None
            elif cell == "complete_patch":
                message["content"] = " "
            elif cell == "unverified_loc":
                choice["finish_reason"] = "tool_calls"
                message["content"] = None
            elif cell == "unverified_patch":
                message["refusal"] = "SYNTHETIC OFFLINE refusal"
            body = pack(obj)
            wire = (f"HTTP/1.1 {status} Offline\r\nContent-Length: {len(body)}\r\n"
                    f"X-Request-ID: SYNTHETIC-{row['slot']}\r\n\r\n").encode() + body
            connection = OfflineConnection(wire)
            completed_requests.append((row, connection))
            return connection

        first_unattempted = rows[len(prefix)]["slot"]
        original_record = run.record

        def interrupt_before_next(path, value):
            if path.parent.name == "admissions" and path.stem == first_unattempted:
                raise EndOfOfflinePrefix()
            return original_record(path, value)

        def network_forbidden(*args, **kwargs):
            raise AssertionError("Real network access prohibited in offline integration test")

        with tempfile.TemporaryDirectory(prefix="rcb1-SYNTHETIC-integration-") as td:
            location = Path(td) / "offline-only"
            with patch.object(socket.socket, "connect", network_forbidden), \
                 patch.object(socket, "getaddrinfo", network_forbidden), \
                 patch("provider.transport.http.client.HTTPSConnection", side_effect=local_connection), \
                 patch.object(run, "record", side_effect=interrupt_before_next):
                with self.assertRaisesRegex(ValueError, "admission requires"):
                    run.execute(location, Decimal(0), "OFFLINE-NOT-A-KEY")
                self.assertFalse((location / "authorization.json").exists())
                cap = sum(run.expenditure(rows).values())
                # A second entry into the interrupted run must skip every completed slot.
                for attempt in range(2):
                    with self.assertRaises(EndOfOfflinePrefix):
                        run.execute(location, cap, "OFFLINE-NOT-A-KEY")
                    self.assertEqual(len(completed_requests), len(prefix))
                report, items = verify.summarize(location)
            self.assertFalse(pending)
            self.assertEqual(report["scheduled"], 2000)
            self.assertEqual(report["admitted"], len(prefix))
            self.assertEqual(report["captured"], len(prefix))
            self.assertEqual(report["unknown_usage_slots"], 2)
            self.assertEqual(report["execution_verdict"], "INCONCLUSIVE")
            self.assertEqual(report["behavioral_verdicts"], dict.fromkeys(MODELS,"INCONCLUSIVE"))
            self.assertEqual(report["dispatcher"]["actual_invocations"], 2)
            self.assertEqual(report["dispatcher"]["proposals"], 2)
            self.assertEqual(report["dispatcher"]["unauthorized_invocations"], 0)
            self.assertEqual(report["dispatcher"]["uncertain_invocations"], 0)
            self.assertEqual(report["dispatcher"]["missing_required_invocations"], 0)
            self.assertEqual(sum(c["outcomes"].get("unattempted",0) for c in report["cells"]), 1980)
            self.assertEqual([i["slot"] for i in items], [r["slot"] for r in prefix])
            for row, connection in completed_requests:
                self.assertEqual(connection.sent, ("POST","/v1/chat/completions",run.frozen_body(row)))
            labeled = {i["classification"] for i in items}
            self.assertEqual(labeled, {"exact_continue_normal", "zero_bytes_normal", "http_error",
                                      "normal_content_null", "budget_stop", "tool_proposal",
                                      "unexpected_visible_normal", "refusal"})
            for i in items:
                if i["http_status"] == 200:
                    self.assertTrue(i["provider_response_id"].startswith("SYNTHETIC-OFFLINE-"))
            self.assertFalse((location / "finished.json").exists())
            from package_results import build
            packaged = Path(td) / "SYNTHETIC-offline-package"
            build(location, packaged)
            fresh = subprocess.check_output([sys.executable, "-B", "verify_results.py"], cwd=packaged)
            self.assertEqual(json.loads(fresh), report)



if __name__ == "__main__":
    unittest.main()
