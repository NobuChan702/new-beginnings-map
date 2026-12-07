#!/usr/bin/env python3
"""Finish seasons, ledger math, winter diffs, and the private-ledger path check."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import asset_ledger  # noqa: E402
import build_queue  # noqa: E402
import nb  # noqa: E402
import private_ledger  # noqa: E402
import season_clock  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
CLOCK = season_clock.load_clock(ROOT / "data" / "season_clock.json")
CLASSES = build_queue.load_classes(ROOT / "data")
RESOURCES = asset_ledger.load_resources(ROOT / "data")


def finish(cycle: int, season: str, item: str) -> dict:
    return build_queue.finish_for(cycle, season, item, CLASSES, CLOCK)


def still_in(done: dict) -> dict:
    end = datetime.fromisoformat(done["end"])
    return season_clock.describe(end - timedelta(seconds=1), CLOCK)


class FinishTests(unittest.TestCase):
    def test_the_november_rule_is_the_class_table(self) -> None:
        heavy = {name.casefold() for name in CLASSES["heavy"]}
        self.assertEqual(heavy, {"port", "fort", "guildhall", "university", "warships"})
        self.assertEqual(CLASSES["standard_steps"], 1)
        self.assertEqual(CLASSES["heavy_steps"], 2)
        self.assertEqual(CLASSES["resolution_seasons"], ["Spring", "Summer", "Autumn", "Winter"])
        self.assertEqual(build_queue.classify("Fortress", CLASSES)["matched"], "Fort")
        self.assertEqual(build_queue.classify("castle", CLASSES)["timing"], "heavy")
        self.assertEqual(build_queue.classify("Warship", CLASSES)["timing"], "heavy")
        self.assertEqual(build_queue.classify("recruits", CLASSES)["timing"], "standard")
        self.assertEqual(build_queue.classify("Road", CLASSES)["timing"], "standard")
        self.assertEqual(build_queue.classify("Print Shop", CLASSES)["timing"], "standard")

    def test_standard_and_heavy_steps_including_year_rollover(self) -> None:
        spring = finish(1, "Spring", "Farm")
        self.assertEqual((spring["cycle"], spring["season"], spring["year"]), (1, "Summer", 1100))
        self.assertEqual((still_in(spring)["cycle"], still_in(spring)["season"]), (1, "Summer"))

        autumn_std = finish(1, "Autumn", "recruits")
        self.assertEqual((autumn_std["cycle"], autumn_std["season"], autumn_std["year"]), (1, "Winter", 1100))
        self.assertEqual(autumn_std["end"], "2026-11-04T12:00:00-08:00")

        autumn_heavy = finish(1, "Autumn", "Guildhall")
        self.assertEqual((autumn_heavy["cycle"], autumn_heavy["season"], autumn_heavy["year"]), (2, "Spring", 1101))
        self.assertEqual((still_in(autumn_heavy)["cycle"], still_in(autumn_heavy)["season"], still_in(autumn_heavy)["year"]), (2, "Spring", 1101))

        winter_std = finish(1, "Winter", "Mine")
        self.assertEqual((winter_std["cycle"], winter_std["season"], winter_std["year"]), (2, "Spring", 1101))

        winter_heavy = finish(1, "Winter", "University")
        self.assertEqual((winter_heavy["cycle"], winter_heavy["season"], winter_heavy["year"]), (2, "Summer", 1101))
        self.assertEqual((still_in(winter_heavy)["season"], still_in(winter_heavy)["year"]), ("Summer", 1101))

    def test_opening_matches_the_winter_that_just_ended(self) -> None:
        winter_std = finish(1, "Winter", "Farm")
        opening_std = finish(2, "Opening", "Farm")
        self.assertEqual((opening_std["cycle"], opening_std["season"]), (winter_std["cycle"], winter_std["season"]))
        winter_heavy = finish(1, "Winter", "Port")
        opening_heavy = finish(2, "Opening", "Port")
        self.assertEqual((opening_heavy["cycle"], opening_heavy["season"]), (winter_heavy["cycle"], winter_heavy["season"]))
        self.assertEqual((opening_heavy["season"], opening_heavy["year"]), ("Summer", 1101))

    def test_a_stored_finish_is_ignored(self) -> None:
        rows = private_ledger.read_jsonl(FIXTURES / "example_builds.jsonl")
        orders, warnings = build_queue.fold_orders(rows, CLASSES, CLOCK, None)
        self.assertTrue(any("ignoring finish" in warning for warning in warnings))
        by_id = {order["id"]: order for order in orders}
        self.assertEqual((by_id["b-ex-1"]["finish_cycle"], by_id["b-ex-1"]["finish_season"]), (1, "Winter"))
        self.assertEqual((by_id["b-ex-2"]["finish_cycle"], by_id["b-ex-2"]["finish_season"], by_id["b-ex-2"]["finish_year"]), (2, "Summer", 1101))
        self.assertEqual((by_id["b-ex-3"]["finish_cycle"], by_id["b-ex-3"]["finish_season"]), (1, "Summer"))
        self.assertEqual(by_id["b-ex-3"]["timing"], "heavy")


class LedgerMathTests(unittest.TestCase):
    def test_opening_spend_income_adjustment_and_a_season_cutoff(self) -> None:
        rows = private_ledger.read_jsonl(FIXTURES / "example_ledger.jsonl")
        rows.append(
            {
                "id": "e-ex-5",
                "kind": "adjustment",
                "nation": "Redexample",
                "resource": "gold",
                "amount": -3,
                "cycle": 1,
                "season": "Winter",
                "reason": "FAKE correction",
                "source": "tests",
            }
        )
        rows.append(
            {
                "id": "e-ex-6",
                "kind": "trade",
                "nation": "Redexample",
                "resource": "timber",
                "amount": 4,
                "cycle": 2,
                "season": "Spring",
                "reason": "FAKE trade",
                "source": "tests",
            }
        )
        events = asset_ledger.fold_events(rows, CLOCK, RESOURCES, None)
        spring = (1, season_clock.season_index(CLOCK, "Spring"))
        summer = (1, season_clock.season_index(CLOCK, "Summer"))
        winter = asset_ledger.winter_query(CLOCK, 1)
        self.assertEqual(asset_ledger.balances(events, spring)[("redexample", "gold")], 100)
        self.assertNotIn(("redexample", "food"), asset_ledger.balances(events, spring))
        self.assertEqual(asset_ledger.balances(events, summer)[("redexample", "gold")], 75)
        self.assertEqual(asset_ledger.balances(events, summer)[("redexample", "food")], 8)
        self.assertEqual(asset_ledger.balances(events, winter)[("redexample", "gold")], 72)
        self.assertEqual(asset_ledger.balances(events, winter)[("blueexample", "timber")], 40)
        later = asset_ledger.balances(events, (2, season_clock.season_index(CLOCK, "Spring")))
        self.assertEqual(later[("redexample", "timber")], 4)

    def test_a_second_opening_is_refused(self) -> None:
        rows = private_ledger.read_jsonl(FIXTURES / "example_ledger.jsonl")
        rows.append(dict(rows[0], id="e-ex-9"))
        with self.assertRaises(ValueError) as ctx:
            asset_ledger.fold_events(rows, CLOCK, RESOURCES, None)
        self.assertIn("opening", str(ctx.exception))

    def test_research_header_and_settle_diffs(self) -> None:
        events = asset_ledger.fold_events(
            private_ledger.read_jsonl(FIXTURES / "example_ledger.jsonl"),
            CLOCK,
            RESOURCES,
            None,
        )
        sheet = asset_ledger.load_sheet(FIXTURES / "example_sheet.csv", RESOURCES)
        rows = asset_ledger.settle_rows(events, sheet, asset_ledger.winter_query(CLOCK, 1), None, RESOURCES)
        self.assertEqual([(row["nation"], row["resource"], row["ledger"], row["sheet"], row["diff"]) for row in rows], [
            ("Redexample", "gold", 75, 80, -5),
            ("Redexample", "research", 0, 1, -1),
        ])
        text = asset_ledger.format_settle(rows, 1, CLOCK)
        self.assertIn("ledger minus sheet", text)
        self.assertIn("-5", text)
        self.assertNotIn("timber", text.split("nation\tresource")[1])


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.env = os.environ.get("NB_LEDGER_DIR")
        os.environ["NB_LEDGER_DIR"] = str(self.tmp)

    def tearDown(self) -> None:
        if self.env is None:
            os.environ.pop("NB_LEDGER_DIR", None)
        else:
            os.environ["NB_LEDGER_DIR"] = self.env
        shutil.rmtree(self.tmp)

    def run_nb(self, argv: list[str]) -> str:
        out = StringIO()
        err = StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            nb.main(argv)
        self.err = err.getvalue()
        return out.getvalue()

    def test_queue_due_list_and_marks(self) -> None:
        shutil.copy(FIXTURES / "example_builds.jsonl", self.tmp / "builds.jsonl")
        text = self.run_nb(["builds", "due", "--season", "1/Winter"])
        self.assertIn("ignoring finish", self.err)
        due, pending, overdue = text.split("Pending:")[0], text.split("Pending:")[1].split("Still open")[0], text.split("Still open")[1]
        self.assertIn("b-ex-1", due)
        self.assertIn("b-ex-2", pending)
        self.assertIn("b-ex-3", overdue)
        self.assertIn("Cycle 2 Summer 1101", pending)
        added = self.run_nb(
            [
                "builds",
                "add",
                "--nation",
                "Redexample",
                "--item",
                "recruits",
                "--qty",
                "3",
                "--location",
                "Example Camp",
                "--cycle",
                "1",
                "--season",
                "Winter",
                "--note",
                "FAKE",
                "--source",
                "test",
            ]
        )
        self.assertIn("finishes Cycle 2 Spring 1101", added)
        self.assertIn("class standard", added)
        listed = self.run_nb(["builds", "list", "--nation", "Redexample"])
        self.assertIn("recruits", listed)
        self.assertNotIn("Blueexample", listed)
        self.run_nb(["builds", "complete", "b-ex-1", "--note", "FAKE done"])
        after = self.run_nb(["builds", "due", "--season", "1/Winter"])
        self.assertNotIn("b-ex-1", after.split("Pending:")[0])
        listed = self.run_nb(["builds", "list"])
        self.assertIn("b-ex-1\tcompleted", listed)
        with self.assertRaises(SystemExit):
            self.run_nb(["builds", "cancel", "b-ex-1"])

    def test_ledger_commands_and_state_header(self) -> None:
        self.run_nb(
            [
                "ledger",
                "add",
                "--kind",
                "opening",
                "--nation",
                "Redexample",
                "--resource",
                "gold",
                "--amount",
                "100",
                "--reason",
                "FAKE seed",
                "--source",
                "test",
                "--cycle",
                "1",
                "--season",
                "Spring",
            ]
        )
        self.run_nb(
            [
                "ledger",
                "add",
                "--kind",
                "spend",
                "--nation",
                "Redexample",
                "--resource",
                "gold",
                "--amount",
                "40",
                "--reason",
                "FAKE farm",
                "--source",
                "b-0001",
                "--cycle",
                "1",
                "--season",
                "Summer",
            ]
        )
        self.run_nb(
            [
                "ledger",
                "add",
                "--kind",
                "income",
                "--nation",
                "Redexample",
                "--resource",
                "rp",
                "--amount",
                "2",
                "--reason",
                "FAKE study",
                "--source",
                "test",
                "--cycle",
                "1",
                "--season",
                "Summer",
            ]
        )
        balance = self.run_nb(["ledger", "balance", "--nation", "Redexample", "--at", "1/Summer"])
        self.assertIn("gold\t60", balance)
        self.assertIn("research\t2", balance)
        early = self.run_nb(["ledger", "balance", "--at", "1/Spring"])
        self.assertIn("gold\t100", early)
        self.assertNotIn("research", early)
        history = self.run_nb(["ledger", "history", "--nation", "Redexample"])
        self.assertIn("spend", history)
        self.assertIn("-40", history)
        with self.assertRaises(SystemExit):
            self.run_nb(
                [
                    "ledger",
                    "add",
                    "--kind",
                    "opening",
                    "--nation",
                    "Redexample",
                    "--resource",
                    "gold",
                    "--amount",
                    "1",
                    "--cycle",
                    "1",
                    "--season",
                    "Winter",
                ]
            )
        state = self.run_nb(["state", "--nation", "Redexample", "--date", "2026-10-31"])
        self.assertIn("Generated ", state)
        self.assertRegex(state, r"Generated \d{4}-\d{2}-\d{2}T")
        self.assertIn("by nb.py state.", state)
        self.assertIn("Do not edit this file by hand.", state)
        self.assertIn("never from memory.", state)
        self.assertIn("Cycle 1", state)
        self.assertIn("Season Summer", state)
        self.assertIn("gold\t60", state)
        self.assertIn("not on the published map", state)
        out = self.tmp / "state-of-play.md"
        self.run_nb(["state", "--date", "2026-10-31", "--out", str(out)])
        self.assertIn("Generated ", out.read_text(encoding="utf-8"))

    def test_settle_check_lists_only_mismatches(self) -> None:
        shutil.copy(FIXTURES / "example_ledger.jsonl", self.tmp / "ledger.jsonl")
        text = self.run_nb(["settle-check", "--sheet", str(FIXTURES / "example_sheet.csv"), "--cycle", "1"])
        self.assertIn("Redexample\tgold\t75\t80\t-5", text)
        self.assertIn("Redexample\tresearch\t0\t1\t-1", text)
        self.assertNotIn("timber", text)
        self.assertIn("2 mismatches.", text)

    def test_ledger_flag_works_on_either_side(self) -> None:
        other = Path(tempfile.mkdtemp())
        try:
            self.run_nb(
                [
                    "--ledger",
                    str(other),
                    "ledger",
                    "add",
                    "--kind",
                    "opening",
                    "--nation",
                    "Blueexample",
                    "--resource",
                    "iron",
                    "--amount",
                    "5",
                    "--cycle",
                    "1",
                    "--season",
                    "Spring",
                    "--reason",
                    "FAKE",
                    "--source",
                    "test",
                ]
            )
            text = self.run_nb(["ledger", "balance", "--ledger", str(other), "--at", "1/Spring"])
            self.assertIn("iron\t5", text)
            self.assertFalse((self.tmp / "ledger.jsonl").exists())
        finally:
            shutil.rmtree(other)


class PrivacyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = os.environ.get("NB_LEDGER_DIR")
        os.environ.pop("NB_LEDGER_DIR", None)

    def tearDown(self) -> None:
        if self.env is None:
            os.environ.pop("NB_LEDGER_DIR", None)
        else:
            os.environ["NB_LEDGER_DIR"] = self.env

    def refuse(self, argv: list[str]) -> str:
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(argv)
        self.assertEqual(ctx.exception.code, 2)
        return err.getvalue()

    def test_a_ledger_inside_the_repo_is_refused(self) -> None:
        inside = ROOT / "player-ledger-do-not-create"
        self.assertFalse(inside.exists())
        text = self.refuse(["ledger", "balance", "--ledger", str(inside)])
        self.assertIn("inside the repo", text)
        self.assertIn("refusing ledger path", text)
        self.assertFalse(inside.exists())

    def test_env_var_and_relative_path_inside_the_repo_are_refused(self) -> None:
        os.environ["NB_LEDGER_DIR"] = str(ROOT)
        text = self.refuse(["ledger", "balance"])
        self.assertIn("inside the repo", text)
        cwd = os.getcwd()
        os.chdir(ROOT)
        try:
            text = self.refuse(["--ledger", "data", "builds", "list"])
        finally:
            os.chdir(cwd)
        self.assertIn("inside the repo", text)

    def test_a_symlink_into_the_repo_is_refused(self) -> None:
        link = Path(tempfile.mkdtemp()) / "ledger-link"
        link.symlink_to(ROOT)
        try:
            text = self.refuse(["builds", "list", "--ledger", str(link)])
            self.assertIn("inside the repo", text)
        finally:
            link.unlink()
            link.parent.rmdir()

    def test_state_output_inside_the_repo_is_refused(self) -> None:
        outside = Path(tempfile.mkdtemp())
        os.environ["NB_LEDGER_DIR"] = str(outside)
        dest = ROOT / "state-of-play.md"
        try:
            text = self.refuse(["state", "--out", str(dest), "--date", "2026-12-07"])
            self.assertIn("refusing output path", text)
            self.assertIn("inside the repo", text)
            self.assertFalse(dest.exists())
        finally:
            shutil.rmtree(outside)

    def test_gitignore_covers_the_ledger_filenames(self) -> None:
        text = (ROOT / ".gitignore").read_text(encoding="utf-8")
        for pattern in ("/ledger/", "builds.jsonl", "ledger.jsonl", "state-of-play.md"):
            self.assertIn(pattern, text)
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "check-ignore", "-v", "builds.jsonl", "ledger.jsonl", "ledger/ledger.jsonl", "state-of-play.md"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        ignored = proc.stdout
        for name in ("builds.jsonl", "ledger.jsonl", "state-of-play.md"):
            self.assertIn(name, ignored)


if __name__ == "__main__":
    unittest.main()
