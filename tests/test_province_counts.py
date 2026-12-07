#!/usr/bin/env python3
"""History province counts compared with world.json and a sheet export. Nothing is written."""

import json
import shutil
import sys
import tempfile
import unittest
from io import StringIO
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import nb  # noqa: E402


def write_repo(root: Path) -> None:
    data = root / "data"
    history = data / "history"
    history.mkdir(parents=True)
    world = {
        "nations": [
            {"id": 1, "name": "Alpha (minor)", "short_name": "Alpha", "provinces": [10, 11], "province_count": 2},
            {"id": 2, "name": "Beta (minor)", "short_name": "Beta", "provinces": [12], "province_count": 1},
        ],
        "provinces": {
            "10": {"nation_id": 1},
            "11": {"nation_id": 1},
            "12": {"nation_id": 2},
        },
    }
    (data / "world.json").write_text(json.dumps(world), encoding="utf-8")
    (history / "index.json").write_text('["cycle-0.json", "cycle-1.json"]\n', encoding="utf-8")
    (history / "cycle-0.json").write_text(
        json.dumps({"cycle": 0, "transfers": [{"province": 10, "owner": 1}]}),
        encoding="utf-8",
    )
    (history / "cycle-1.json").write_text(
        json.dumps({"cycle": 1, "transfers": [{"province": 10, "owner": 2}]}),
        encoding="utf-8",
    )


class CountCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        write_repo(self.tmp)
        self.saved = (nb.ROOT, nb.DATA, nb.BACKUP_DIR, nb.CHECK_HISTORY)
        nb.set_root(self.tmp)

    def tearDown(self) -> None:
        nb.ROOT, nb.DATA, nb.BACKUP_DIR, nb.CHECK_HISTORY = self.saved
        shutil.rmtree(self.tmp)

    def test_latest_cycle_lists_only_the_difference(self) -> None:
        before = (self.tmp / "data" / "world.json").read_bytes()
        buf = StringIO()
        with redirect_stdout(buf):
            nb.main(["counts"])
        text = buf.getvalue()
        self.assertIn("cycle 1", text)
        self.assertIn("1\tAlpha\t1\t2\t2", text)
        self.assertIn("2\tBeta\t2\t1\t1", text)
        self.assertNotIn("None.", text.split("sheet")[0])
        self.assertEqual((self.tmp / "data" / "world.json").read_bytes(), before)

    def test_cycle_zero_matches_the_lists(self) -> None:
        buf = StringIO()
        with redirect_stdout(buf):
            nb.main(["counts", "--cycle", "0"])
        self.assertIn("None.", buf.getvalue())

    def test_sheet_differences_are_separate(self) -> None:
        sheet = self.tmp / "sheet.csv"
        sheet.write_text("nation,count\nAlpha,1\nBeta,2\n", encoding="utf-8")
        buf = StringIO()
        with redirect_stdout(buf):
            nb.main(["counts", "--cycle", "1", "--sheet", str(sheet)])
        text = buf.getvalue()
        self.assertIn("Differences between history and the sheet export.", text)
        self.assertTrue(text.strip().endswith("None."))


if __name__ == "__main__":
    unittest.main()
