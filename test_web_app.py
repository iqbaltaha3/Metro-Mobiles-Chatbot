"""REST transport regressions with real agent tools and simulated inference."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import config
import llm
from agent_state import load_state
from backend.app import app

class WebAppTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        settings = patch.multiple(config, DATA_STORE="local", BASE_DIR=base,
            AGENT_STATE_FILE=base / "state.json", NEW_CUSTOMERS_DIR=base / "customers")
        settings.start(); self.addCleanup(settings.stop)
        token = patch.object(llm, "get_access_token", return_value="test-token")
        token.start(); self.addCleanup(token.stop)
        companies = patch("llm.get_available_companies", return_value=["SAMSUNG MOBILE"])
        companies.start(); self.addCleanup(companies.stop)
        self.client = TestClient(app)
        self.client.get("/api/session")

    def form_model(self, payload, token):
        return {"role": "model", "parts": [{"functionCall": {"name": "collect_visit_form",
            "args": {"company": "Samsung", "model": "F70e", "language": "english"}}}]}

    def request_form(self, message="main intersted hoon"):
        with patch.object(llm, "_generate", side_effect=self.form_model):
            response = self.client.post("/api/chat", json={"message": message})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["visit_form"]

    def test_chat_isolation_reset_and_header_session(self):
        with patch.object(llm, "_generate", return_value={"role": "model", "parts": [{"text": "I can help you find a phone."}]}):
            response = self.client.post("/api/chat", json={"message": "Hello"})
        self.assertEqual(response.status_code, 200)
        original = self.client.get("/api/session").json()
        self.assertEqual(len(original["messages"]), 2)
        with TestClient(app) as other:
            self.assertEqual(other.get("/api/session").json()["messages"], [])
            restored = other.get("/api/session", headers={"X-Metro-Session": original["session_token"]}).json()
            self.assertEqual(restored["messages"], original["messages"])
        self.assertEqual(self.client.post("/api/session/reset").status_code, 200)
        self.assertEqual(self.client.get("/api/session").json()["messages"], [])
        self.assertEqual(self.client.get("/.env").status_code, 404)
        self.assertEqual(self.client.get("/output/agent_state.json").status_code, 404)

    def test_durable_hinglish_form_and_idempotency(self):
        form = self.request_form()
        self.assertEqual(form["language"], "hinglish")
        session = self.client.get("/api/session").json()
        with TestClient(app) as reconnect:
            headers = {"X-Metro-Session": session["session_token"], "Origin": "http://localhost:8000"}
            self.assertEqual(reconnect.get("/api/session", headers=headers).json()["visit_form"], form)
            body = {"request_id": form["request_id"], "consent": True, "name": "Test Customer", "address": "PRIVATE WEB ADDRESS"}
            with patch.object(llm, "_generate") as inference:
                first = reconnect.post("/api/visits", headers=headers, json=body)
                second = reconnect.post("/api/visits", headers=headers, json=body)
                inference.assert_not_called()
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json(), second.json())
            self.assertTrue(first.json()["form_saved"])
            self.assertEqual(first.json()["language"], "hinglish")
        state = load_state(config.AGENT_STATE_FILE, session["session_token"])
        self.assertNotIn("PRIVATE WEB ADDRESS", json.dumps(state))
        records = list(config.NEW_CUSTOMERS_DIR.glob("*.json"))
        self.assertEqual(len(records), 1)
        self.assertEqual(json.loads(records[0].read_text())["address"], "PRIVATE WEB ADDRESS")
        self.assertIsNone(self.client.get("/api/session").json()["visit_form"])

    def test_decline_and_invalid_form(self):
        form = self.request_form("I want Samsung F70e")
        invalid = self.client.post("/api/visits", json={"request_id": "0" * 32, "consent": False})
        self.assertEqual(invalid.status_code, 410)
        empty = self.client.post("/api/visits", json={"request_id": form["request_id"], "consent": True})
        self.assertEqual(empty.status_code, 422)
        response = self.client.post("/api/visits", json={"request_id": form["request_id"], "consent": False})
        self.assertFalse(response.json()["form_saved"])
        self.assertFalse(config.NEW_CUSTOMERS_DIR.exists())

    def test_origin_policy_and_private_routes(self):
        response = self.client.options("/api/chat", headers={"Origin": "http://localhost:8000", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "X-Metro-Session,Content-Type"})
        self.assertEqual(response.headers["access-control-allow-origin"], "http://localhost:8000")
        denied = self.client.post("/api/chat", headers={"Origin": "https://example.invalid"}, json={"message": "hello"})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.client.get("/api/audio/anything.wav").status_code, 404)

if __name__ == "__main__":
    unittest.main()
