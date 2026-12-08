#!/usr/bin/env python3
"""Ledger validation. Fixtures use invented nations and stay outside the repo tree."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import ledger_checks  # noqa: E402
import nb  # noqa: E402
import npc_runner  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "npc"
DATA = ROOT / "data"


def _world() -> dict:
    return {
        "nations": [
            {"id": 1, "name": "Redexample", "short_name": "Redexample", "provinces": [10, 12]},
            {"id": 2, "name": "Blueexample", "short_name": "Blueexample", "provinces": [11]},
        ],
        "provinces": {
            "10": {"nation_id": 1, "state": "known"},
            "11": {"nation_id": 2, "state": "known"},
            "12": {"nation_id": 1, "state": "known"},
        },
    }


class ReconcileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.ledger = self.tmp / "ledger"
        self.ledger.mkdir()
        for name in ("nation_id_map.csv", "claims.csv", "aliases.csv", "resources.csv", "economy_state.csv"):
            shutil.copy(FIXTURES / name, self.ledger / name)
        self.env = os.environ.get("NB_LEDGER_DIR")
        os.environ["NB_LEDGER_DIR"] = str(self.ledger)

    def tearDown(self) -> None:
        if self.env is None:
            os.environ.pop("NB_LEDGER_DIR", None)
        else:
            os.environ["NB_LEDGER_DIR"] = self.env
        shutil.rmtree(self.tmp)

    def test_deltas_skip_players_and_sort_by_size(self) -> None:
        report = ledger_checks.reconcile(
            self.ledger,
            DATA,
            self.ledger / "resources.csv",
            self.ledger / "economy_state.csv",
            world={"nations": [], "provinces": {}},
        )
        self.assertIn("Vesper Hold", report["skipped_players"])
        self.assertNotIn("Vesper Hold", {row["name"] for row in report["only_economy"]})
        self.assertEqual(report["deltas"][0]["name"], "Pelmora")
        self.assertEqual(report["deltas"][0]["resource"], "gold")
        self.assertEqual(report["deltas"][0]["delta"], 30)
        names = {row["name"] for row in report["only_economy"]}
        self.assertEqual(names, {"Iskel", "Yarveth"})
        self.assertTrue(report["failed"])
        text = ledger_checks.format_reconcile(report)
        self.assertIn("gold\t40\t10\t+30", text)
        self.assertIn("Only in economy_state.csv:", text)
        self.assertIn("Iskel\t705", text)
        self.assertIn("Gate: failed", text)
        phrase = ledger_checks.divergence_phrase(
            {"gold": 40, "food": 10, "timber": 8, "iron": 2, "manpower": 15},
            {"gold": 10, "food": 9, "timber": 8, "iron": 7},
        )
        self.assertEqual(phrase, "DIVERGES from economy_state by gold +30, iron -5, food +1")
        self.assertNotIn("manpower", phrase)

    def test_control_and_player_nations_decide_who_is_skipped(self) -> None:
        lines = (self.ledger / "nation_id_map.csv").read_text(encoding="utf-8").splitlines()
        body = [lines[0] + ",control"]
        for line in lines[1:]:
            if not line.strip():
                continue
            control = "player" if line.startswith("Pelmora,") else ""
            body.append(line + "," + control)
        (self.ledger / "nation_id_map.csv").write_text("\n".join(body) + "\n", encoding="utf-8")
        report = ledger_checks.reconcile(
            self.ledger,
            DATA,
            self.ledger / "resources.csv",
            self.ledger / "economy_state.csv",
            world={"nations": [], "provinces": {}},
            root=ROOT,
        )
        self.assertIn("Pelmora", report["skipped_players"])
        self.assertNotIn("Pelmora", {row["name"] for row in report["deltas"]})
        (self.ledger / "nation_id_map.csv").write_text(
            (FIXTURES / "nation_id_map.csv").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        (self.ledger / "npc_runner.json").write_text(
            json.dumps({"player_nations": ["Pel"]}),
            encoding="utf-8",
        )
        near = ledger_checks.reconcile(
            self.ledger,
            DATA,
            self.ledger / "resources.csv",
            self.ledger / "economy_state.csv",
            world={"nations": [], "provinces": {}},
            root=ROOT,
        )
        self.assertNotIn("Pelmora", near["skipped_players"])
        self.assertEqual(near["deltas"][0]["name"], "Pelmora")
        (self.ledger / "name_aliases.csv").write_text(
            "alias,nation_name\nReed Crown,Pelmora\n",
            encoding="utf-8",
        )
        (self.ledger / "npc_runner.json").write_text(
            json.dumps({"player_nations": ["Reed Crown"]}),
            encoding="utf-8",
        )
        aliased = ledger_checks.reconcile(
            self.ledger,
            DATA,
            self.ledger / "resources.csv",
            self.ledger / "economy_state.csv",
            world={"nations": [], "provinces": {}},
            root=ROOT,
        )
        self.assertIn("Pelmora", aliased["skipped_players"])
        self.assertNotIn("Pelmora", {row["name"] for row in aliased["deltas"]})

    def test_threshold_and_one_nation(self) -> None:
        report = ledger_checks.reconcile(
            self.ledger,
            DATA,
            self.ledger / "resources.csv",
            self.ledger / "economy_state.csv",
            nation="Pelmora",
            resource="timber",
            threshold=0,
            world={"nations": [], "provinces": {}},
        )
        self.assertEqual(report["deltas"], [])
        self.assertFalse(report["failed"])
        wide = ledger_checks.reconcile(
            self.ledger,
            DATA,
            self.ledger / "resources.csv",
            self.ledger / "economy_state.csv",
            nation="The Pelmora (Ada)",
            threshold=30,
            world={"nations": [], "provinces": {}},
        )
        self.assertTrue(any(row["resource"] == "gold" and row["delta"] == 30 for row in wide["deltas"]))
        self.assertEqual(wide["over"], [])
        self.assertFalse(wide["failed"])

    def test_cli_writes_csv_outside_the_repo_and_refuses_an_inside_path(self) -> None:
        dest = self.tmp / "reconcile.csv"
        out = StringIO()
        err = StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "reconcile", "--csv", str(dest)])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("Gate: failed", out.getvalue())
        text = dest.read_text(encoding="utf-8")
        self.assertIn("delta,Pelmora,701,gold,40,10,30", text)
        self.assertIn("only_economy,Iskel,705", text)
        self.assertNotIn("Vesper Hold", text)
        inside = ROOT / "reconcile.csv"
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "reconcile", "--csv", str(inside)])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("inside the repo", err.getvalue())
        self.assertFalse(inside.exists())


class BuildingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.ledger = self.tmp / "ledger"
        self.data = self.tmp / "data"
        self.history = self.data / "history"
        self.ledger.mkdir()
        self.history.mkdir(parents=True)
        shutil.copy(DATA / "season_clock.json", self.data / "season_clock.json")
        shutil.copy(DATA / "build_classes.json", self.data / "build_classes.json")
        (self.data / "world.json").write_text(json.dumps(_world()), encoding="utf-8")
        (self.data / "province_names.csv").write_text("province,name\n10,Northwatch\n", encoding="utf-8")
        (self.history / "index.json").write_text(json.dumps(["cycle-1.json"]), encoding="utf-8")
        (self.history / "cycle-1.json").write_text(
            json.dumps({"cycle": 1, "transfers": [{"province": 12, "owner": 2}]}),
            encoding="utf-8",
        )
        self.env = os.environ.get("NB_LEDGER_DIR")
        os.environ["NB_LEDGER_DIR"] = str(self.ledger)

    def tearDown(self) -> None:
        if self.env is None:
            os.environ.pop("NB_LEDGER_DIR", None)
        else:
            os.environ["NB_LEDGER_DIR"] = self.env
        shutil.rmtree(self.tmp)

    def _sheet(self, text: str) -> Path:
        path = self.tmp / "buildings-current.csv"
        path.write_text(text, encoding="utf-8")
        return path

    def test_ownership_follows_history_and_early_completions_fail(self) -> None:
        sheet = self._sheet(
            "\n".join(
                [
                    "nation,province,sector_id,building,cycle_built,status",
                    "Redexample,12,12-A,Farm,6,active",
                    "Blueexample,12,12-A,Farm,6,active",
                    "Redexample,10,,Fort,6,building (ordered Autumn C6; completes end of Autumn 1105)",
                    "Redexample,10,,Farm,6,building (ordered Autumn C6; completes end of Autumn 1105)",
                    "Redexample,10,,Mine,2,building (ordered Opening C2; completes end of Autumn 1100)",
                ]
            )
            + "\n"
        )
        queue = self.ledger / "builds.jsonl"
        queue.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "id": "b-0001",
                            "kind": "order",
                            "nation": "Redexample",
                            "item": "Castle",
                            "qty": 1,
                            "location": "Province 10",
                            "cycle": 6,
                            "season": "Autumn",
                            "note": "completes end of Autumn 1105",
                            "source": "hand",
                            "finish_cycle": 6,
                            "finish_season": "Autumn",
                        }
                    ),
                    json.dumps({"id": "b-0001", "kind": "complete", "note": "standing"}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        report = ledger_checks.validate_buildings(self.ledger, self.data, sheet)
        details = [row["detail"] for row in report["findings"]]
        self.assertTrue(any("province 12 is owned by Blueexample (2), not Redexample (1)" in row for row in details))
        self.assertFalse(any("Blueexample" in row and "not Blueexample" in row for row in details))
        self.assertTrue(any("Fort" == row["item"] and "earlier than the heavy finish" in row["detail"] for row in report["findings"]))
        self.assertTrue(any(row["item"] == "Mine" and "earlier than the standard finish" in row["detail"] for row in report["findings"]))
        self.assertTrue(any("stored stated" in row["detail"] and row["where"] == "queue b-0001" for row in report["findings"]))
        farm_rows = [row for row in report["findings"] if row["item"] == "Farm" and row["kind"] == "completion"]
        self.assertEqual(farm_rows, [])
        self.assertTrue(report["failed"])
        text = ledger_checks.format_validate(report)
        self.assertIn("Opening counts as the preceding Winter.", text)
        clear = self._sheet(
            "nation,province,sector_id,building,cycle_built,status\n"
            "Blueexample,12,,Farm,6,active\n"
        )
        (self.ledger / "builds.jsonl").unlink()
        quiet = ledger_checks.validate_buildings(self.ledger, self.data, clear)
        self.assertFalse(quiet["failed"])
        self.assertIn("None.", ledger_checks.format_validate(quiet))

    def test_check_matches_name_variants_and_active_duplicates(self) -> None:
        sheet = self._sheet(
            "\n".join(
                [
                    "nation,province,sector_id,building,cycle_built,status",
                    "Redexample,10,,Fort,6,active",
                    "Redexample,11,,Farm,6,active",
                ]
            )
            + "\n"
        )
        (self.ledger / "builds.jsonl").write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "id": "b-0001",
                            "kind": "order",
                            "nation": "Redexample",
                            "item": "Castle",
                            "qty": 1,
                            "location": "Northwach",
                            "cycle": 6,
                            "season": "Autumn",
                            "note": "",
                            "source": "hand",
                        }
                    ),
                    json.dumps({"id": "b-0001", "kind": "complete", "note": "standing"}),
                    json.dumps(
                        {
                            "id": "b-0002",
                            "kind": "order",
                            "nation": "Redexample",
                            "item": "Farm",
                            "qty": 1,
                            "location": "Province 11",
                            "cycle": 6,
                            "season": "Autumn",
                            "note": "",
                            "source": "message",
                        }
                    ),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        report = ledger_checks.check_buildings(self.ledger, self.data, sheet)
        self.assertEqual(len(report["overlaps"]), 2)
        fort = next(row for row in report["overlaps"] if row["item"] == "Fort")
        self.assertTrue(fort["active"])
        self.assertTrue(fort["cross_source"])
        farm = next(row for row in report["overlaps"] if row["item"] == "Farm")
        self.assertFalse(farm["active"])
        self.assertTrue(farm["cross_source"])
        text = ledger_checks.format_overlaps(report["overlaps"])
        self.assertIn("active-vs-active", text)
        self.assertIn("hand-booked and imported", text)

    def test_cli_exits_on_findings_and_refuses_repo_paths(self) -> None:
        self._sheet(
            "nation,province,sector_id,building,cycle_built,status\n"
            "Redexample,12,,Farm,6,active\n"
        )
        # The command's default file name.
        shutil.copy(self.tmp / "buildings-current.csv", self.ledger / "buildings-current.csv")
        out = StringIO()
        err = StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["builds", "validate", "--world", str(self.data)])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("owned by Blueexample", out.getvalue())
        dest = self.tmp / "validate.txt"
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["builds", "validate", "--world", str(self.data), "--out", str(dest)])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("owned by Blueexample", dest.read_text(encoding="utf-8"))
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["builds", "validate", "--buildings", str(FIXTURES / "buildings.csv"), "--out", str(ROOT / "bad.txt")])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("inside the repo", err.getvalue())
        self.assertFalse((ROOT / "bad.txt").exists())

    def test_add_and_import_warn_and_strict_refuses(self) -> None:
        with redirect_stdout(StringIO()):
            nb.main(
                [
                    "builds",
                    "add",
                "--nation",
                "Redexample",
                "--item",
                "Farm",
                "--location",
                "Province 10",
                "--cycle",
                "6",
                "--season",
                "Autumn",
                "--source",
                "hand",
            ]
        )
        err = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(err):
            nb.main(
                [
                    "builds",
                    "add",
                    "--nation",
                    "Redexample",
                    "--item",
                    "Farm",
                    "--location",
                    "province 10",
                    "--cycle",
                    "6",
                    "--season",
                    "Summer",
                    "--source",
                    "hand-2",
                ]
            )
        self.assertIn("WARNING overlap", err.getvalue())
        self.assertEqual((self.ledger / "builds.jsonl").read_text(encoding="utf-8").count('"kind":"order"'), 2)
        err = StringIO()
        before = (self.ledger / "builds.jsonl").read_text(encoding="utf-8")
        with redirect_stdout(StringIO()), redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(
                    [
                        "builds",
                        "add",
                        "--nation",
                        "Redexample",
                        "--item",
                        "Farm",
                        "--location",
                        "Province 10",
                        "--cycle",
                        "6",
                        "--season",
                        "Spring",
                        "--strict",
                    ]
                )
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("WARNING overlap", err.getvalue())
        self.assertEqual((self.ledger / "builds.jsonl").read_text(encoding="utf-8"), before)
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["builds", "check"])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("Overlaps: 1.", out.getvalue())
        sheet = self._sheet(
            "nation,province,sector_id,building,cycle_built,status\n"
            "Redexample,10,,Farm,6,active\n"
        )
        out = StringIO()
        err = StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["builds", "import-buildings", str(sheet), "--strict"])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("Refused: overlaps", out.getvalue())
        self.assertIn("WARNING overlap", err.getvalue())
        self.assertNotIn("buildings:", (self.ledger / "builds.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(npc_runner.load_config(ROOT / "docs" / "npc_runner.example.json")["reconcile"]["enabled"], False)


class SheetsCredentialTests(unittest.TestCase):
    def test_credentials_detect_the_file_type_and_token_refuses_a_service_account(self) -> None:
        import sheets_writer as sheets

        service = {"type": "service_account", "private_key": "secret", "client_email": "a@b.c"}
        token = {
            "type": "authorized_user",
            "refresh_token": "refresh",
            "client_id": "client",
            "client_secret": "secret",
        }
        self.assertEqual(sheets.credential_kind(service), "service_account")
        self.assertEqual(sheets.credential_kind(token), "authorized_user")
        self.assertEqual(sheets.credential_kind({"refresh_token": "r", "client_id": "c", "client_secret": "s"}), "authorized_user")
        with self.assertRaises(ValueError):
            sheets.credential_kind(service, force_token=True)
        info = sheets.user_info(token)
        self.assertEqual(info["refresh_token"], "refresh")
        self.assertIn("token_uri", info)

    def test_an_expired_token_is_refreshed_and_a_valid_one_is_not(self) -> None:
        import sheets_writer as sheets

        class Creds:
            def __init__(self, valid: bool, token: str | None) -> None:
                self.refresh_token = "refresh"
                self.valid = valid
                self.expired = not valid
                self.token = token
                self.refreshed = False

            def refresh(self, _request) -> None:
                self.refreshed = True
                self.valid = True
                self.token = "new"

        expired = Creds(False, None)
        calls = []
        sheets.prepare_user_credentials(expired, refresher=lambda creds: calls.append(creds) or creds.refresh(None))
        self.assertEqual(calls, [expired])
        self.assertEqual(expired.token, "new")
        fresh = Creds(True, "still-good")
        sheets.prepare_user_credentials(fresh, refresher=lambda creds: calls.append("nope"))
        self.assertEqual(calls, [expired])
        self.assertTrue(sheets.user_credentials_need_refresh(Creds(False, "old")))
        self.assertFalse(sheets.user_credentials_need_refresh(Creds(True, "kept")))

    def test_cli_rejects_both_flags_and_a_token_that_is_a_service_account(self) -> None:
        import sheets_writer as sheets

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "xp.json"
            source.write_text(json.dumps({"ranges": [{"range": "XP!A1", "values": [["a"]]}]}), encoding="utf-8")
            service = folder / "service.json"
            service.write_text(json.dumps({"type": "service_account", "private_key": "x", "client_email": "a@b.c"}), encoding="utf-8")
            token = folder / "token.json"
            token.write_text(
                json.dumps({"type": "authorized_user", "refresh_token": "r", "client_id": "c", "client_secret": "s"}),
                encoding="utf-8",
            )
            err = StringIO()
            with redirect_stderr(err):
                code = sheets.main(
                    ["--spreadsheet", "sheet", "--input", str(source), "--checkpoint", str(folder / "c.json"), "--dry-run", "--credentials", str(token), "--token", str(token)]
                )
            self.assertEqual(code, 2)
            self.assertIn("not both", err.getvalue())
            self.assertFalse((folder / "c.json").exists())
            err = StringIO()
            with redirect_stderr(err):
                code = sheets.main(
                    [
                        "--spreadsheet",
                        "sheet",
                        "--input",
                        str(source),
                        "--checkpoint",
                        str(folder / "c.json"),
                        "--token",
                        str(service),
                    ]
                )
            self.assertEqual(code, 2)
            self.assertIn("authorized-user", err.getvalue())


if __name__ == "__main__":
    unittest.main()
