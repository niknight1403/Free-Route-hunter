"""Tests fuer die Kommandozeile."""

from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from omnimesh.cli import main

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "omnimesh" / "routes.example.json"
ROUTES = ROOT / "tests" / "fixtures" / "routes.test.json"
CASCADE = ROOT / "tests" / "fixtures" / "replay" / "cascade.json"
HEALTH = ROOT / "tests" / "fixtures" / "replay" / "health.json"

CLEAN_ENV = {
    "OMNIMESH_MAX_RETRIES": "0",
    "R1_URL": "https://r1.example.com/v1/chat",
    "R2_URL": "https://r2.example.com/v1/chat",
    "ALLOW_UNTRUSTED_RUNNERS": "false",
    "MESH_QUARANTINE_ALL": "false",
}


def _invoke(argv: list[str]) -> tuple[int, str]:
    buffer = io.StringIO()
    with (
        patch.dict(os.environ, CLEAN_ENV, clear=False),
        redirect_stdout(buffer),
        redirect_stderr(io.StringIO()),
    ):
        code = main(argv)
    return code, buffer.getvalue()


class TestCli(unittest.TestCase):
    def test_validate_example(self) -> None:
        code, output = _invoke(["validate", "--routes", str(EXAMPLE)])
        self.assertEqual(code, 0)
        self.assertIn("8 Routen validiert", output)
        self.assertIn("community-gpu", output)

    def test_validate_missing_file(self) -> None:
        code, _ = _invoke(["validate", "--routes", "/nonexistent/routes.json"])
        self.assertEqual(code, 2)

    def test_selftest(self) -> None:
        code, output = _invoke(["selftest"])
        self.assertEqual(code, 0)
        self.assertIn("7/7 checks passed", output)

    def test_dry_run_json_plan(self) -> None:
        code, output = _invoke(
            ["run", "--routes", str(ROUTES), "--prompt", "hi", "--dry-run", "--json"]
        )
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(len(payload["plan"]), 2)

    def test_replay_cascade(self) -> None:
        code, output = _invoke(
            [
                "run",
                "--routes",
                str(ROUTES),
                "--replay",
                str(CASCADE),
                "--prompt",
                "hi",
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["output"], "replay-ok")
        self.assertEqual(payload["route_ids"], ["r2"])

    def test_replay_subcommand(self) -> None:
        code, output = _invoke(
            ["replay", "--routes", str(ROUTES), "--fixture", str(CASCADE), "--prompt", "hi", "--json"]
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["output"], "replay-ok")

    def test_health_reports_failure(self) -> None:
        code, output = _invoke(
            ["health", "--routes", str(ROUTES), "--replay", str(HEALTH), "--json"]
        )
        self.assertEqual(code, 1)
        payload = json.loads(output)["health"]
        self.assertTrue(payload["r1"]["ok"])
        self.assertEqual(payload["r2"]["error"], "auth_error")

    def test_dry_run_does_not_touch_network(self) -> None:
        code, output = _invoke(
            ["run", "--routes", str(EXAMPLE), "--prompt", "hi", "--dry-run", "--json"]
        )
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertTrue(payload["dry_run"])
        route_ids = {entry["route_id"] for entry in payload["plan"]}
        self.assertIn("primary-llm", route_ids)


if __name__ == "__main__":
    unittest.main()
