#!/usr/bin/env python3
"""Season clock boundaries, including Wednesday noon and daylight-saving time."""

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import nb  # noqa: E402
import season_clock  # noqa: E402

CLOCK = season_clock.load_clock(ROOT / "data" / "season_clock.json")


def at(text: str) -> dict:
    return season_clock.describe(season_clock.parse_when(text, CLOCK), CLOCK)


class SeasonClockTests(unittest.TestCase):
    def test_monday_7_december_2026_is_cycle_6_autumn(self) -> None:
        row = at("2026-12-07T14:00:00-08:00")
        self.assertEqual(row["cycle"], 6)
        self.assertEqual(row["year"], 1105)
        self.assertEqual(row["season"], "Autumn")
        self.assertEqual(row["window"]["start"], "2026-12-07T00:00:00-08:00")
        self.assertEqual(row["window"]["end"], "2026-12-09T00:00:00-08:00")

    def test_wednesday_noon_starts_the_next_cycle(self) -> None:
        before = at("2026-11-04T11:59:00-08:00")
        after = at("2026-11-04T12:00:00-08:00")
        self.assertEqual((before["cycle"], before["season"], before["year"]), (1, "Winter", 1100))
        self.assertEqual((after["cycle"], after["season"], after["year"]), (2, "Opening", 1101))
        self.assertEqual(before["window"]["end"], "2026-11-04T12:00:00-08:00")
        self.assertEqual(after["window"]["start"], "2026-11-04T12:00:00-08:00")

    def test_cycle_1_anchor_and_the_four_resolution_days(self) -> None:
        self.assertEqual(at("2026-10-28T11:59:00-07:00")["before_cycle_1"], True)
        self.assertEqual(at("2026-10-28T12:00:00-07:00")["season"], "Opening")
        self.assertEqual(at("2026-10-29T00:00:00-07:00")["season"], "Spring")
        self.assertEqual(at("2026-10-30T23:59:00-07:00")["season"], "Spring")
        self.assertEqual(at("2026-10-31T00:00:00-07:00")["season"], "Summer")
        self.assertEqual(at("2026-11-02T00:00:00-08:00")["season"], "Autumn")
        self.assertEqual(at("2026-11-04T00:00:00-08:00")["season"], "Winter")
        self.assertEqual(at("2026-10-28")["before_cycle_1"], True)
        self.assertEqual(at("2026-12-09")["season"], "Winter")

    def test_seasons_cover_one_cycle_without_gaps(self) -> None:
        start = season_clock.parse_when("2026-10-28T12:00:00-07:00", CLOCK)
        end = season_clock.parse_when("2026-11-04T12:00:00-08:00", CLOCK)
        moment = start
        seen = []
        previous = None
        while moment < end:
            row = season_clock.describe(moment, CLOCK)
            self.assertEqual(row["cycle"], 1)
            self.assertEqual(row["year"], 1100)
            window_end = datetime.fromisoformat(row["window"]["end"])
            if previous != row["season"]:
                seen.append(row["season"])
                self.assertEqual(datetime.fromisoformat(row["window"]["start"]), moment)
            previous = row["season"]
            moment = window_end
        self.assertEqual(moment, end)
        self.assertEqual(seen, ["Opening", "Spring", "Summer", "Autumn", "Winter"])

    def test_dst_fallback_keeps_wednesday_noon(self) -> None:
        # 2026-11-01 is the Pacific fallback. Cycle 2 still begins at local noon on Nov 4.
        row = at("2026-11-01T01:30:00-07:00")
        self.assertEqual(row["cycle"], 1)
        self.assertEqual(row["season"], "Summer")
        later = at("2026-11-01T01:30:00-08:00")
        self.assertEqual(later["cycle"], 1)
        self.assertEqual(later["season"], "Summer")
        noon = season_clock.parse_when("2026-11-04T12:00:00", CLOCK)
        self.assertEqual(noon.utcoffset(), timedelta(hours=-8))
        self.assertEqual(at("2026-11-04T12:00:00")["cycle"], 2)

    def test_dst_spring_forward_keeps_local_noon(self) -> None:
        zone = season_clock.zone_of(CLOCK)
        day = datetime(2027, 3, 14, tzinfo=zone).date()
        while day.strftime("%A") != "Wednesday":
            day += timedelta(days=1)
        noon = datetime.combine(day, datetime.strptime("12:00", "%H:%M").time(), tzinfo=zone)
        before = noon - timedelta(minutes=1)
        self.assertEqual(noon.hour, 12)
        self.assertEqual(noon.utcoffset(), timedelta(hours=-7))
        left = season_clock.describe(before, CLOCK)
        right = season_clock.describe(noon, CLOCK)
        self.assertEqual(left["season"], "Winter")
        self.assertEqual(right["season"], "Opening")
        self.assertEqual(right["cycle"], left["cycle"] + 1)

    def test_history_labels_match_the_season_rule(self) -> None:
        history = ROOT / "data" / "history"
        index = json.loads((history / "index.json").read_text(encoding="utf-8"))
        for name in index:
            snap = json.loads((history / name).read_text(encoding="utf-8"))
            cycle = int(snap["cycle"])
            if cycle < 1:
                continue
            self.assertEqual(snap["label"], f"Cycle {cycle}, {snap['season']}")

    def test_cli_json_for_a_fixed_instant(self) -> None:
        from io import StringIO
        from contextlib import redirect_stdout

        buf = StringIO()
        with redirect_stdout(buf):
            nb.main(["season", "2026-12-07T14:00:00-08:00", "--json"])
        row = json.loads(buf.getvalue())
        self.assertEqual(row["cycle"], 6)
        self.assertEqual(row["season"], "Autumn")
        self.assertEqual(row["year"], 1105)


if __name__ == "__main__":
    unittest.main()
