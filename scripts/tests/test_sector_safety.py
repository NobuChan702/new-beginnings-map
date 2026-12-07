"""Sector control must not be reset, and a fogged front must not be published."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sector_safety  # noqa: E402


class ResetGuardTest(unittest.TestCase):
    def test_missing_file_is_left_alone(self) -> None:
        sector_safety.refuse_control_reset(Path(tempfile.gettempdir()) / "no-such-sector-control.csv")

    def test_header_only_is_left_alone(self) -> None:
        path = Path(tempfile.mkdtemp()) / "sector_control.csv"
        path.write_text("sector_id,controller,cycle\n", encoding="utf-8")
        sector_safety.refuse_control_reset(path)

    def test_existing_rows_refuse_the_rebuild(self) -> None:
        path = Path(tempfile.mkdtemp()) / "sector_control.csv"
        path.write_text("sector_id,controller,cycle\n562-A,25,0\n562-A,26,4\n", encoding="utf-8")
        with self.assertRaises(SystemExit) as caught:
            sector_safety.refuse_control_reset(path)
        self.assertIn("would reset every holder", str(caught.exception))
        self.assertIn("562-A,25,0", path.read_text(encoding="utf-8"))


class FogFrontTest(unittest.TestCase):
    def test_explored_holder_is_public(self) -> None:
        self.assertIsNone(sector_safety.hidden_front_reason("10-A", "25", "explored", set(), "11"))

    def test_hidden_province_is_refused(self) -> None:
        reason = sector_safety.hidden_front_reason("10-A", "25", "hidden", set(), "11")
        self.assertIn("hidden province", reason or "")

    def test_sighted_holder_leaks(self) -> None:
        reason = sector_safety.hidden_front_reason("10-A", "25", "sighted", set(), "11")
        self.assertIn("sighted", reason or "")
        self.assertIsNone(sector_safety.hidden_front_reason("10-A", "", "charted", set(), "11"))

    def test_concealed_change_leaks(self) -> None:
        reason = sector_safety.hidden_front_reason("10-A", "25", "explored", {10}, "11")
        self.assertIn("still concealed", reason or "")
        self.assertIsNone(sector_safety.hidden_front_reason("10-A", "11", "explored", {10}, "11"))

    def test_public_rows_drop_hidden_and_blank_unexplored(self) -> None:
        rows = [
            ["1-A", "9", "0"],
            ["1-A", "8", "3"],
            ["2-A", "9", "4"],
            ["3-B", "9", "1"],
            ["4-A", "9", "0"],
        ]
        states = {1: "hidden", 2: "sighted", 3: "charted", 4: "explored"}
        published = sector_safety.filter_public_rows(rows, lambda pid: states.get(pid, "hidden"))
        self.assertEqual(published, [["2-A", "", "0"], ["3-B", "", "0"], ["4-A", "9", "0"]])

    def test_write_leaves_an_explored_sheet_unchanged(self) -> None:
        path = Path(tempfile.mkdtemp()) / "sector_control.csv"
        original = "sector_id,controller,cycle\n4-A,9,0\n4-A,8,2\n"
        path.write_text(original, encoding="utf-8")
        changed = sector_safety.write_public_control(path, lambda pid: "explored")
        self.assertEqual(changed, 0)
        self.assertEqual(path.read_text(encoding="utf-8"), original)


class ConcealedIdsTest(unittest.TestCase):
    def test_a_later_reveal_lifts_the_fog(self) -> None:
        snaps = [
            {"fog": {"provinces": [4, 5]}},
            {"reveals": {"provinces": [4]}, "fog": {"provinces": [5, 6]}},
        ]
        self.assertEqual(sector_safety.concealed_ids(snaps), {5, 6})


if __name__ == "__main__":
    unittest.main()
