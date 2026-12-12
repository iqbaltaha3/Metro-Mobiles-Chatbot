"""Regression checks for visit scheduling and English/Hinglish forms."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_tools
import config
import llm
from agent_state import load_state
from agent_io import use_interaction


class BrowserInteraction:
    def __init__(self):
        self.languages = []

    def collect_visit(self, company, model, language, suggested_at):
        self.languages.append(language)
        return {"consent": True, "name": "Test Customer", "address": "PRIVATE TEST ADDRESS"}

    def tool_started(self, name):
        pass

    def tool_completed(self, name, result):
        pass


class VisitFormTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        companies = patch("llm.get_available_companies", return_value=["SAMSUNG MOBILE"])
        companies.start()
        self.addCleanup(companies.stop)
        settings = patch.multiple(config, NEW_CUSTOMERS_DIR=Path(self.directory.name) / "customers",
                                  AGENT_STATE_FILE=Path(self.directory.name) / "state.json")
        settings.start()
        self.addCleanup(settings.stop)

    def test_english_and_hinglish_forms_save_visit(self):
        for language in ("english", "hinglish"):
            browser = BrowserInteraction()
            with use_interaction(browser), patch("urllib.request.urlopen") as network:
                result = agent_tools.collect_visit_form("Samsung", "F70e", language)
            self.assertTrue(result["form_saved"])
            self.assertEqual(result["language"], language)
            self.assertNotIn("address", result)
            self.assertEqual(browser.languages, [language])
            network.assert_not_called()
        records = list(config.NEW_CUSTOMERS_DIR.glob("*.json"))
        self.assertEqual(len(records), 2)
        self.assertTrue(all(json.loads(path.read_text())["status"] == "visit_scheduled" for path in records))

    def test_missing_or_incorrect_language_uses_customer_language(self):
        for language, question, supplied in (
            ("english", "I am interested in Samsung F70e", None),
            ("hinglish", "Mujhe Samsung F70e lena hai", None),
            ("hinglish", "main intersted hoon", "english"),
        ):
            arguments = {"company": "Samsung", "model": "F70e"}
            if supplied:
                arguments["language"] = supplied
            outputs = iter([
                {"role": "model", "parts": [{"functionCall": {"name": "collect_visit_form", "args": arguments}}]},
                {"role": "model", "parts": [{"text": "Visit scheduled."}]},
            ])
            with use_interaction(BrowserInteraction()), patch("urllib.request.urlopen") as network:
                llm.reply(question, question, generate=lambda payload: next(outputs))
            network.assert_not_called()
            state = load_state(config.AGENT_STATE_FILE, question)
            forms = [entry for entry in state["tool_memory"].values() if entry["name"] == "collect_visit_form"]
            self.assertEqual(forms[0]["arguments"]["language"], language)
            self.assertTrue(forms[0]["result"]["form_saved"])
            self.assertNotIn("PRIVATE TEST ADDRESS", str(state))

    def test_short_reply_retains_hinglish_context(self):
        messages = [{"role": "user", "parts": [{"text": "Mujhe Samsung phone chahiye"}]},
                    {"role": "model", "parts": [{"text": "Which one?"}]},
                    {"role": "user", "parts": [{"text": "I am interested"}]}]
        self.assertEqual(llm._conversation_language(messages), "hinglish")

    def test_form_without_browser_does_not_prompt_on_terminal(self):
        with patch("builtins.input") as terminal:
            result = agent_tools.collect_visit_form("Samsung", "F70e")
        terminal.assert_not_called()
        self.assertFalse(result["form_saved"])

    def test_registry_contains_only_remaining_tools(self):
        self.assertEqual({tool.name for tool in agent_tools.get_agent_tools()}, {
            "explain_configuration", "compare_configuration",
            "fetch_image",
            "get_catalog_context", "compare_online_prices", "collect_visit_form", "simulate_payment"})

    def test_old_audio_tool_history_is_not_replayed_or_deleted(self):
        history = [
            {"role": "user", "parts": [{"text": "Schedule my visit"}]},
            {"role": "model", "parts": [{"functionCall": {"name": "collect_visit_form", "args": {}}}]},
            {"role": "user", "parts": [{"functionResponse": {"name": "collect_visit_form", "response": {
                "form_saved": True, "voice_note": {"voice_note_created": True},
            }}}]},
            {"role": "model", "parts": [{"functionCall": {"name": "send_visit_voice_note", "args": {}}}]},
            {"role": "user", "parts": [{"functionResponse": {"name": "send_visit_voice_note", "response": {}}}]},
            {"role": "model", "parts": [{"text": "Visit scheduled."}]},
            {"role": "user", "parts": [{"text": "What time is it?"}]},
        ]
        visible = llm._recent_messages(history)
        self.assertNotIn("voice_note", str(visible))
        self.assertIn("form_saved", str(visible))
        self.assertIn("voice_note", str(history))


if __name__ == "__main__":
    unittest.main()
