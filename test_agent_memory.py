"""Regression checks for the persistent ReAct agent, without paid API calls."""

import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from types import SimpleNamespace
from agent_state import load_state

import agent_tools
import config
import llm


def answer(text):
    return {"role": "model", "parts": [{"text": text}]}


def call(name, **arguments):
    return {"role": "model", "parts": [{"functionCall": {"name": name, "args": arguments},
                                         "thoughtSignature": "retained-signature"}]}


class AgentMemoryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        base = Path(self.directory.name)
        self.master = base / "catalog.csv"
        self.company_dir = base / "companies"
        self.company_dir.mkdir()
        self.headers = ["company", "model name", "ram", "storage", "price", "discounted price"]
        self.row = ["SAMSUNG MOBILE", "F70e", "4", "128", "14850", "14404.50"]
        self.write_catalog()
        self.settings = patch.multiple(config, AGENT_STATE_FILE=base / "state.json",
                                       CHAT_CATALOG_FILE=self.master, COMPANY_OUTPUT_DIR=self.company_dir)
        self.settings.start()
        self.addCleanup(self.settings.stop)

    def write_catalog(self):
        for path in (self.master, self.company_dir / "samsung_mobile.csv"):
            with path.open("w", encoding="utf-8", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(self.headers)
                writer.writerow(self.row)

    def snapshot(self, session="customer-a"):
        return SimpleNamespace(values=load_state(config.AGENT_STATE_FILE, session))

    def catalog_turn(self, text="Samsung price?", session="customer-a"):
        outputs = iter([call("get_catalog_context", scope="companies", companies=["Samsung"]),
                        answer("The Samsung F70e 4/128 is ₹14,404.50.")])
        return llm.reply(text, session, generate=lambda payload: next(outputs))

    def test_conversation_and_tool_results_survive_reopening(self):
        self.catalog_turn()
        snapshot = self.snapshot()
        self.assertTrue(snapshot.values["tool_memory"])
        self.assertIn("retained-signature", str(snapshot.values["messages"]))
        self.assertNotIn("14850", str(snapshot.values))

        def follow_up(payload):
            self.assertIn("Samsung price?", str(payload["contents"]))
            self.assertIn("F70e", str(payload["contents"]))
            # Old bulk CSV is not sent again just to answer a follow-up.
            self.assertNotIn("catalog_csv", str(payload["contents"]))
            return answer("You asked about the Samsung F70e with 4GB RAM and 128GB storage.")

        result = llm.reply("Which one was that?", "customer-a", generate=follow_up)
        self.assertIn("128GB", result)

    def test_catalog_cache_survives_restart_and_invalidates_on_edit(self):
        with patch.object(agent_tools, "_customer_catalog", wraps=agent_tools._customer_catalog) as read:
            self.catalog_turn()
            self.catalog_turn("What is its price again?")
            self.assertEqual(read.call_count, 1)
            self.row[-1] = "14000.00"
            self.write_catalog()
            self.catalog_turn("Check the price again")
            self.assertEqual(read.call_count, 2)
        entries = self.snapshot().values["tool_memory"].values()
        self.assertIn("14000.00", str(list(entries)))

    def test_sessions_are_isolated_and_reset_removes_memory(self):
        self.catalog_turn()

        def greeting(payload):
            self.assertNotIn("Samsung price?", str(payload))
            self.assertNotIn("F70e", str(payload["contents"]))
            return answer("Hello!")

        llm.reply("Hi", "customer-b", generate=greeting)
        llm.reset_memory("customer-a")
        self.assertFalse(self.snapshot().values)
        self.assertTrue(self.snapshot("customer-b").values)

    def test_failed_turn_preserves_previous_memory_without_checkpointing(self):
        self.catalog_turn()
        before = config.AGENT_STATE_FILE.read_bytes()
        step = 0

        def failing_model(payload):
            nonlocal step
            step += 1
            if step == 1:
                return call("simulate_payment", amount=100)
            raise ValueError("Temporary model failure after tool completion")

        with patch.object(agent_tools, "simulate_payment", wraps=agent_tools.simulate_payment) as payment:
            with self.assertRaises(ValueError):
                llm.reply("Simulate a demo payment of 100", "customer-a", generate=failing_model)
            self.assertEqual(payment.call_count, 1)
            self.assertEqual(config.AGENT_STATE_FILE.read_bytes(), before)
            llm.reply("Another question", "customer-a", generate=lambda payload: answer("Hello again."))
            self.assertEqual(payment.call_count, 1)

    def test_invalid_tool_arguments_do_not_execute_action(self):
        outputs = iter([call("simulate_payment", amount=-100), answer("Please provide a positive demo amount.")])
        with patch.object(agent_tools, "simulate_payment", wraps=agent_tools.simulate_payment) as payment:
            llm.reply("Test", "customer-a", generate=lambda payload: next(outputs))
            payment.assert_not_called()
        self.assertFalse(self.snapshot().values["tool_memory"])

    def test_online_price_requests_are_never_served_from_old_tool_cache(self):
        retailer = {"retailer": "Test retailer", "sources": [], "status": "No verified price"}
        with patch.dict(os.environ, {"TAVILY_API_KEY": "test-key"}), \
                patch.object(agent_tools, "_search_retailer", return_value=retailer) as search:
            for question in ("Compare Samsung online", "Check the live prices again"):
                outputs = iter([call("compare_online_prices", company="Samsung", model="F70e",
                                     ram="4", storage="128"), answer("I could not verify current prices.")])
                llm.reply(question, "customer-a", generate=lambda payload: next(outputs))
            self.assertEqual(search.call_count, 4)  # Two retailers on each turn.
        self.assertNotIn("test-key", str(self.snapshot().values))


if __name__ == "__main__":
    unittest.main()
