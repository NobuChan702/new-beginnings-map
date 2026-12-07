#!/usr/bin/env python3
"""The workflow names the same baselines the gate runner allows."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import run_gate_baselines as gates  # noqa: E402


class BaselineListTests(unittest.TestCase):
    def test_the_workflow_marks_exactly_these_cases(self) -> None:
        text = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        for name in gates.EXPECT_FAIL:
            self.assertIn(name, text)
        for road in gates.EXPECT_ROADS:
            self.assertIn(road, text)
        self.assertNotIn("road-210-0", text)


if __name__ == "__main__":
    unittest.main()
