"""Offline acceptance checks for the API, MCP, and evidence bundled with the demo."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import app
from tools_server import verify_pin

BASE = Path(__file__).resolve().parent


class WorkflowTests(unittest.TestCase):
    def test_verified_and_blocked(self):
        client = TestClient(app)
        for run in json.loads((BASE / "agent_trace.json").read_bytes())["runs"][:2]:
            calls = [e for e in run["events"] if "tool" in e]
            initial = calls[0]
            with patch("app.plan", return_value=initial["result"]), patch(
                    "app.verify", return_value=calls[-1]["result"]) as checked:
                result = client.post("/api/resolve", json=initial["arguments"])
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["status"], run["outcome"])
                self.assertEqual(checked.call_count, int(run["outcome"] == "verified"))
                self.assertEqual([s["tool"] for s in result.json()["trace"]], [e["tool"] for e in calls])

    def test_no_pin_after_index_change(self):
        with patch("tools_server.plan", return_value={"status":"candidate","version":"1.2"}), \
                patch("tools_server.verify") as verify:
            with self.assertRaises(ValueError):
                verify_pin("demo", "", [], "1.1")
            verify.assert_not_called()

    def test_no_false_absence_on_failure(self):
        client = TestClient(app)
        query = {"project":"demo", "spec":"", "targets":[{"python":"3.9.18","platform":"win_amd64"}]}
        with patch("app.plan", side_effect=RuntimeError("Index unavailable")):
            self.assertEqual(client.post("/api/resolve", json=query).status_code, 502)
        self.assertEqual(client.post("/api/resolve", json={**query, "project":"../x"}).status_code, 422)

    def test_trace_and_files(self):
        client = TestClient(app)
        self.assertIn('href="/agent"', client.get("/").text)
        self.assertIn("Raw MCP trace", client.get("/agent").text)
        trace = client.get("/agent_trace.json")
        receipts = client.get("/download_checks.json").json()
        self.assertEqual(hashlib.sha256(trace.content).hexdigest(), receipts["trace_sha256"])
        self.assertEqual(len(receipts["negative_controls"]), 2)
        runs = trace.json()["runs"]
        self.assertEqual([r["case"] for r in runs], json.loads((BASE / "cases.json").read_bytes()))
        self.assertEqual([r["outcome"] for r in runs], ["verified", "blocked", "verified"])
        expected = []
        for run in runs:
            calls = [e for e in run["events"] if "tool" in e]
            self.assertEqual(calls[0]["arguments"]["targets"], run["case"]["targets"])
            self.assertTrue(all("refused" not in e for e in calls))
            if run["outcome"] == "blocked":
                self.assertEqual([e["tool"] for e in calls], ["inspect_matrix"])
                self.assertEqual(calls[0]["result"]["status"], "blocked")
                continue
            last = calls[-1]
            self.assertEqual(last["tool"], "verify_pin")
            self.assertEqual(last["arguments"]["targets"], run["case"].get("alternative",run["case"]["targets"]))
            for f in last["result"]["artifacts"]:
                self.assertIn(f["sha256"], last["result"]["requirement"])
                expected.append((f["filename"],f["sha256"]))
        self.assertEqual(expected, [(f["filename"],f["sha256"]) for f in receipts["files"]])


if __name__ == "__main__":
    unittest.main()
