#!/usr/bin/env python3
"""The site and nb.py read data/claims.json. The repo-root copy is unused."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class RootClaimsTests(unittest.TestCase):
    def test_only_the_data_copy_exists(self) -> None:
        self.assertFalse((ROOT / "claims.json").exists())
        self.assertTrue((ROOT / "data" / "claims.json").is_file())


if __name__ == "__main__":
    unittest.main()
