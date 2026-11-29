from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from plugins.cache import lookup_or_store
from plugins.chunker import fit_context_window, split_text
from plugins.json_validator import validate_and_repair


class PluginTests(unittest.TestCase):
    def test_json_extraction_and_schema_validation(self) -> None:
        result = validate_and_repair('Result:\n```json\n{"ok": true,}\n```', {"type": "object", "required": ["ok"]})
        self.assertTrue(result["valid"])
        self.assertTrue(result["repaired"])
        self.assertEqual(result["data"], {"ok": True})

    def test_json_mixed_brackets(self) -> None:
        result = validate_and_repair('{"items": [1, {"value": 2}]} trailing')
        self.assertTrue(result["valid"])
        self.assertEqual(result["data"]["items"][1]["value"], 2)

    def test_cache_stores_and_reads_value(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "cache.db")
            stored = lookup_or_store("store", "unit", {"q": "x"}, value={"answer": 42}, db_path=db_path)
            found = lookup_or_store("lookup", "unit", {"q": "x"}, db_path=db_path)
            self.assertTrue(stored["stored"])
            self.assertTrue(found["hit"])
            self.assertEqual(found["data"], {"answer": 42})

    def test_context_helpers(self) -> None:
        self.assertEqual(split_text("alpha beta gamma", 8), ["alpha", "beta", "gamma"])
        result = fit_context_window("x" * 100, target_context_tokens=5)
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(str(result["text"])), 20)


if __name__ == "__main__":
    unittest.main()
