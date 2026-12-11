"""Browser/API transport regressions, using the real agent with simulated inference."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import config
import llm
from agent_state import load_state
from backend.app import app, sessions


class WebAppTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        base = Path(self.directory.name)
        settings = patch.multiple(config, BASE_DIR=base, AGENT_STATE_FILE=base / "state.json",
                                  NEW_CUSTOMERS_DIR=base / "customers", WEB_FORM_TIMEOUT=3)
        settings.start()
        self.addCleanup(settings.stop)
        sessions.clear()

    def until(self, socket, event_type):
        for _ in range(30):
            event = socket.receive_json()
            if event["type"] == event_type:
                return event
        self.fail(f"No {event_type} event")

    def test_chat_memory_isolated_and_reset(self):
        def model(payload, token):
            return {"role": "model", "parts": [{"text": "I can help you find a phone."}]}

        with patch.object(llm, "get_access_token", return_value="test-token"), \
                patch.object(llm, "_generate", side_effect=model), TestClient(app) as client:
            first = client.get("/api/session")
            self.assertEqual(first.status_code, 200)
            self.assertIn("httponly", first.headers["set-cookie"].lower())
            with client.websocket_connect("/api/chat", headers={"origin": "http://testserver"}) as socket:
                self.until(socket, "ready")
                socket.send_json({"type": "chat", "message": "Hello"})
                self.assertIn("phone", self.until(socket, "assistant")["text"])
                self.until(socket, "ready")
            history = client.get("/api/session").json()["messages"]
            self.assertEqual([item["role"] for item in history], ["user", "assistant"])
            with TestClient(app) as other:
                self.assertEqual(other.get("/api/session").json()["messages"], [])
                self.assertNotEqual(other.cookies.get("metro_session"), client.cookies.get("metro_session"))
            self.assertEqual(client.post("/api/session/reset").status_code, 200)
            self.assertEqual(client.get("/api/session").json()["messages"], [])
            self.assertEqual(client.get("/static/app.js").status_code, 200)
            self.assertEqual(client.get("/.env").status_code, 404)
            self.assertEqual(client.get("/output/agent_state.json").status_code, 404)

    def test_hinglish_form_schedules_visit_without_audio(self):
        def model(payload, token):
            last = payload["contents"][-1]
            if any("functionResponse" in part for part in last.get("parts", [])):
                return {"role": "model", "parts": [{"text": "Aapki visit schedule ho gayi hai."}]}
            return {"role": "model", "parts": [{"functionCall": {
                "name": "collect_visit_form", "args": {"company": "Samsung", "model": "F70e", "language": "english"},
            }}]}

        with patch.object(llm, "get_access_token", return_value="test-token"), \
                patch.object(llm, "_generate", side_effect=model), \
                patch("urllib.request.urlopen") as network, TestClient(app) as client:
            client.get("/api/session")
            with client.websocket_connect("/api/chat", headers={"origin": "http://testserver"}) as socket:
                self.until(socket, "ready")
                socket.send_json({"type": "chat", "message": "main intersted hoon"})
                form = self.until(socket, "visit_form")
                self.assertEqual(form["language"], "hinglish")
                self.assertEqual(client.post("/api/session/reset").status_code, 409)
                socket.send_json({"type": "visit_form_response", "request_id": form["request_id"],
                                  "consent": True, "name": "Test Customer", "address": "PRIVATE WEB ADDRESS"})
                scheduled = self.until(socket, "visit_scheduled")
                self.assertEqual(scheduled["language"], "hinglish")
                self.until(socket, "assistant")
                self.until(socket, "ready")
            network.assert_not_called()
            self.assertEqual(client.get("/api/audio/" + "a" * 32 + "_english.wav").status_code, 404)
            self.assertNotIn("voice_notes", client.get("/api/session").json())
            state = load_state(config.AGENT_STATE_FILE, client.cookies.get("metro_session"))
            self.assertNotIn("PRIVATE WEB ADDRESS", json.dumps(state))
            customer = json.loads(next(config.NEW_CUSTOMERS_DIR.glob("*.json")).read_text())
            self.assertEqual(customer["address"], "PRIVATE WEB ADDRESS")
            self.assertEqual(customer["status"], "visit_scheduled")
            client.post("/api/session/reset")

    def test_cancelled_form_does_not_save_customer(self):
        def model(payload, token):
            if any("functionResponse" in part for part in payload["contents"][-1].get("parts", [])):
                return {"role": "model", "parts": [{"text": "You can still visit the store."}]}
            return {"role": "model", "parts": [{"functionCall": {
                "name": "collect_visit_form", "args": {"company": "Samsung", "model": "F70e"},
            }}]}

        with patch.object(llm, "get_access_token", return_value="token"), \
                patch.object(llm, "_generate", side_effect=model), TestClient(app) as client:
            client.get("/api/session")
            with client.websocket_connect("/api/chat", headers={"origin": "http://testserver"}) as socket:
                self.until(socket, "ready")
                socket.send_json({"type": "chat", "message": "I want to buy Samsung F70e"})
                form = self.until(socket, "visit_form")
                socket.send_json({"type": "visit_form_response", "request_id": form["request_id"], "consent": False})
                self.until(socket, "assistant")
                self.until(socket, "ready")
            self.assertFalse(config.NEW_CUSTOMERS_DIR.exists())

    def test_pending_form_survives_browser_reconnection(self):
        def model(payload, token):
            if any("functionResponse" in part for part in payload["contents"][-1].get("parts", [])):
                return {"role": "model", "parts": [{"text": "You can still visit."}]}
            return {"role": "model", "parts": [{"functionCall": {
                "name": "collect_visit_form", "args": {"company": "Samsung", "model": "F70e"},
            }}]}

        with patch.object(llm, "get_access_token", return_value="token"), \
                patch.object(llm, "_generate", side_effect=model), TestClient(app) as client:
            client.get("/api/session")
            with client.websocket_connect("/api/chat", headers={"origin": "http://testserver"}) as socket:
                self.until(socket, "ready")
                socket.send_json({"type": "chat", "message": "Schedule my visit for Samsung F70e"})
                first = self.until(socket, "visit_form")
            with client.websocket_connect("/api/chat", headers={"origin": "http://testserver"}) as socket:
                self.assertTrue(self.until(socket, "ready")["busy"])
                restored = self.until(socket, "visit_form")
                self.assertEqual(restored["request_id"], first["request_id"])
                socket.send_json({"type": "visit_form_response", "request_id": restored["request_id"], "consent": False})
                self.until(socket, "assistant")
                self.until(socket, "ready")
            self.assertFalse(config.NEW_CUSTOMERS_DIR.exists())


if __name__ == "__main__":
    unittest.main()
