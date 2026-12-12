"""Specification evidence, exact variants and separation from retailer-price tools."""
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

import agent_tools
import config
import llm
from agent_state import load_state
from test_agent_memory import answer, call


FIRST = {"company": "Samsung", "model": "Galaxy M17", "ram": "6", "storage": "128", "network": "5G"}
SECOND = {"company": "Moto", "model": "G35", "ram": "8", "storage": "128", "network": "5G"}
SOURCE = "https://www.samsung.com/in/phones/galaxy-m17/specs/"


def page(url=SOURCE, text="Samsung Galaxy M17 5G, 6GB physical RAM and 128GB internal storage."):
    return {"url": url, "title": "Manufacturer specifications", "content": "Specification snippet", "raw_content": text}


class ConfigurationToolTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(agent_tools, "_tavily_api_key", return_value="private-test-key")
        p.start(); self.addCleanup(p.stop)
        p = patch.object(agent_tools, "_tavily")
        self.web = p.start(); self.addCleanup(p.stop)
        p = patch.object(agent_tools, "compare_online_prices")
        self.prices = p.start(); self.addCleanup(p.stop)

    def test_explanation_searches_and_extracts_exact_variant(self):
        self.web.side_effect = [{"results": [page(text=None), page(), page(url="https://amazon.in/dp/example")]},
            {"results": [page(), page(url="https://unrequested.example/specs", text="Wrong phone")]}]
        tool = next(tool for tool in agent_tools.get_agent_tools() if tool.name == "explain_configuration")
        result = tool.invoke(dict(FIRST, focus="multitasking"))
        self.assertEqual(result["purpose"], "configuration_explanation")
        self.assertEqual(result["variant_requested"], FIRST)
        self.assertEqual(result["status"], "evidence_found")
        self.assertEqual(len(result["sources"]), 1)
        self.assertTrue(result["sources"][0]["page_fetched"])
        self.assertEqual(result["sources"][0]["url"], SOURCE)
        search, extract = self.web.call_args_list
        self.assertEqual(search.args[0], "search")
        for part in ("Galaxy M17", "6GB physical RAM", "128GB internal storage", "5G", "multitasking"):
            self.assertIn(part, search.args[1]["query"])
        self.assertFalse(search.args[1]["include_answer"])
        self.assertNotIn("include_domains", search.args[1])
        self.assertEqual(extract.args[0], "extract")
        self.assertEqual(extract.args[1]["urls"], [SOURCE])
        self.assertNotIn("private-test-key", json.dumps(result))
        self.prices.assert_not_called()

    def test_comparison_labels_and_researches_both_variants_separately(self):
        def search(endpoint, payload, key):
            self.assertEqual(endpoint, "search")
            if "Samsung" in payload["query"]:
                return {"results": [page()]}
            return {"results": [page("https://www.motorola.in/g35/specs", "Moto G35 5G, 8GB RAM, 128GB storage.")]}
        self.web.side_effect = search
        tool = next(tool for tool in agent_tools.get_agent_tools() if tool.name == "compare_configuration")
        result = tool.invoke({"phone_one": FIRST, "phone_two": SECOND, "focus": "camera"})
        self.assertEqual(result["purpose"], "configuration_comparison")
        self.assertEqual(result["variants_requested"], [FIRST, SECOND])
        self.assertEqual([phone["label"] for phone in result["phones"]], ["phone_one", "phone_two"])
        self.assertEqual(result["phones"][0]["sources"][0]["url"], SOURCE)
        self.assertIn("motorola.in", result["phones"][1]["sources"][0]["url"])
        self.assertEqual(self.web.call_count, 2)
        self.prices.assert_not_called()

    def test_partial_failure_does_not_invent_second_phone_specs(self):
        def search(endpoint, payload, key):
            if "Samsung" in payload["query"]:
                return {"results": [page()]}
            raise urllib.error.HTTPError("https://api.tavily.com/search", 429, "private provider detail", {}, None)
        self.web.side_effect = search
        result = agent_tools.compare_configuration(FIRST, SECOND)
        self.assertEqual(result["phones"][0]["status"], "evidence_found")
        self.assertEqual(result["phones"][1]["status"], "unverified")
        self.assertEqual(result["phones"][1]["sources"], [])
        self.assertIn("429", result["phones"][1]["note"])
        self.assertNotIn("private provider detail", json.dumps(result))

    def test_snippets_alone_do_not_verify_configuration(self):
        self.web.side_effect = [{"results": [page(text="")]}, {"results": [], "failed_results": [{"url": SOURCE}]}]
        result = agent_tools.explain_configuration(**FIRST)
        self.assertEqual(result["status"], "unverified")
        self.assertFalse(result["sources"][0]["page_fetched"])
        self.assertIn("could not be verified", result["note"])

    def test_same_model_with_different_ram_is_a_valid_comparison(self):
        self.web.return_value = {"results": [page()]}
        result = agent_tools.compare_configuration(FIRST, dict(FIRST, ram="8"))
        self.assertNotIn("error", result)
        self.assertEqual([phone["variant_requested"]["ram"] for phone in result["phones"]], ["6", "8"])
        self.assertIn("NOT proof", result["evidence_notice"])

    def test_identical_or_incomplete_variants_do_not_call_web(self):
        self.assertIn("error", agent_tools.compare_configuration(FIRST, dict(FIRST, company="SAMSUNG")))
        self.assertIn("error", agent_tools.compare_configuration(FIRST, {"company": "Moto", "model": "G35"}))
        self.assertIn("error", agent_tools.explain_configuration(**dict(FIRST, ram="6+6")))
        self.assertIn("error", agent_tools.explain_configuration(**dict(FIRST, company=" ")))
        with self.assertRaises(ValidationError):
            agent_tools.CompareConfigurationInput.model_validate({"phone_one": FIRST, "phone_two": dict(SECOND, storage="128GB")})
        self.web.assert_not_called()

    def test_missing_api_key_does_not_call_web(self):
        with patch.object(agent_tools, "_tavily_api_key", return_value=""):
            self.assertIn("error", agent_tools.explain_configuration(**FIRST))
            self.assertIn("error", agent_tools.compare_configuration(FIRST, SECOND))
        self.web.assert_not_called()

    def test_agent_shares_configuration_budget_but_keeps_price_budget_separate(self):
        self.web.return_value = {"results": [page(text="PRIVATE_BULK_SPECIFICATION_PAGE")]}
        self.prices.return_value = {"variant_requested": "Samsung M17 6/128", "retailers": []}
        with tempfile.TemporaryDirectory() as directory, \
                patch.multiple(config, AGENT_STATE_FILE=Path(directory) / "state.json", DATA_STORE="local"), \
                patch.object(llm, "get_available_companies", return_value=["Samsung", "Moto"]):
            outputs = iter([call("explain_configuration", **FIRST),
                call("compare_configuration", phone_one=FIRST, phone_two=SECOND),
                call("explain_configuration", **SECOND),
                call("compare_online_prices", **FIRST), answer("Verified configuration summary.")])
            llm.reply("Compare their specifications and online prices", "spec-test", generate=lambda payload: next(outputs))
            self.assertEqual(self.web.call_count, 3)  # One explanation + two phones in the comparison.
            self.prices.assert_called_once()
            state = load_state(config.AGENT_STATE_FILE, "spec-test")
            self.assertNotIn("private-test-key", json.dumps(state))
            entries = [entry["name"] for entry in state["tool_memory"].values()]
            self.assertIn("explain_configuration", entries)
            self.assertIn("compare_configuration", entries)

            def follow_up(payload):
                self.assertNotIn("PRIVATE_BULK_SPECIFICATION_PAGE", json.dumps(payload))
                self.assertIn("compare_configuration", str(payload["systemInstruction"]))
                self.assertIn("Galaxy M17", str(payload["contents"]))
                return answer("I can explain that difference.")
            llm.reply("Explain the RAM difference", "spec-test", generate=follow_up)


if __name__ == "__main__":
    unittest.main()
