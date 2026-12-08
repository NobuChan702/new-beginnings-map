#!/usr/bin/env python3
"""NPC turn runner and the rolls.jsonl seed log. Fixtures are invented."""

import json
import os
import random
import shutil
import sys
import tempfile
import threading
import unittest
from io import StringIO
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import nb  # noqa: E402
import npc_relations  # noqa: E402
import npc_runner  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "npc"
EXAMPLE = ROOT / "docs" / "npc_runner.example.json"
PY = sys.executable
SEASON_ORDER = ["personality_prep", "npc_cycle", "specials_growth_tick", "war_steps"]
SETTLEMENT_ORDER = [
    "audit_check",
    "unions_position",
    "income",
    "trade_income",
    "income_apply",
    "diffusion",
    "apply_research",
    "research_discount",
    "npc_economy_step",
    "specials_growth",
    "spending_builds",
    "vassal_prep",
    "vassal_loyalty",
    "coalitions",
    "coalitions_rows",
    "unions_progression",
]


def stage(name, **overrides):
    row = {
        "name": name,
        "modes": ["settlement"],
        "kind": "script",
        "argv": [],
        "cwd": None,
        "dry_argv": None,
        "writes": [],
        "ok_exit_codes": [0],
        "skip_exit_patterns": [],
        "seeded": False,
        "seed_rows_from": None,
        "manual_instructions": "",
    }
    row.update(overrides)
    return row


class RunnerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.ledger = self.tmp / "ledger"
        self.ledger.mkdir()
        self.scripts = self.tmp / "scripts"
        self.scripts.mkdir()
        self.env = os.environ.get("NB_LEDGER_DIR")
        self.rolls_env = os.environ.get("NB_ROLLS_LOG")
        self.specials_env = os.environ.get("NB_SPECIALS_LEDGER_DIR")
        self.traits_env = os.environ.get("NB_SPECIALS_TRAITS_PATH")
        os.environ["NB_LEDGER_DIR"] = str(self.ledger)
        os.environ.pop("NB_ROLLS_LOG", None)
        os.environ.pop("NB_SPECIALS_LEDGER_DIR", None)
        os.environ.pop("NB_SPECIALS_TRAITS_PATH", None)
        self.err = ""
        self.code = 0

    def tearDown(self) -> None:
        if self.env is None:
            os.environ.pop("NB_LEDGER_DIR", None)
        else:
            os.environ["NB_LEDGER_DIR"] = self.env
        if self.rolls_env is None:
            os.environ.pop("NB_ROLLS_LOG", None)
        else:
            os.environ["NB_ROLLS_LOG"] = self.rolls_env
        if self.specials_env is None:
            os.environ.pop("NB_SPECIALS_LEDGER_DIR", None)
        else:
            os.environ["NB_SPECIALS_LEDGER_DIR"] = self.specials_env
        if self.traits_env is None:
            os.environ.pop("NB_SPECIALS_TRAITS_PATH", None)
        else:
            os.environ["NB_SPECIALS_TRAITS_PATH"] = self.traits_env
        shutil.rmtree(self.tmp)

    def invoke(self, argv: list[str]) -> str:
        out = StringIO()
        err = StringIO()
        code = 0
        try:
            with redirect_stdout(out), redirect_stderr(err):
                nb.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
        self.err = err.getvalue()
        self.code = code
        return out.getvalue()

    def write_config(self, stages: list[dict], **extra) -> Path:
        body = {
            "income_only_allowlist": extra.pop("allowlist", []),
            "rolls_log": "{ledger}/rolls.jsonl",
            "stages": stages,
        }
        body.update(extra)
        path = self.ledger / "npc_runner.json"
        path.write_text(json.dumps(body), encoding="utf-8")
        return path

    def script(self, name: str, body: str) -> Path:
        path = self.scripts / name
        path.write_text(body, encoding="utf-8")
        return path

    def run_id(self, text: str) -> str:
        for line in text.splitlines():
            if line.startswith("run "):
                return line.split()[1]
        self.fail(f"no run id in:\n{text}\n{self.err}")
        return ""

    def quiet_gates(self) -> None:
        (self.ledger / "npc_personality.csv").write_text(
            "nation,personality,cycle_rolled,seed\n", encoding="utf-8"
        )
        (self.ledger / "specials_growth.csv").write_text(
            "nation,type,provinces,levels_before,levels_after,note\n", encoding="utf-8"
        )
        (self.ledger / "starting_armies.csv").write_text(
            ",".join(npc_relations.ARMY_COLUMNS) + "\n", encoding="utf-8"
        )
        (self.ledger / "npc_tech.csv").write_text(
            "nation,arms,sail,crown,craft,lore,focus\n", encoding="utf-8"
        )
        (self.ledger / "special-npc-traits-GM-ONLY.md").write_text("Private notes.\n", encoding="utf-8")

    def income_economy(self, gold: int) -> None:
        header = (FIXTURES / "economy_state.csv").read_text(encoding="utf-8").splitlines()[0]
        cells = ["0"] * (header.count(",") + 1)
        cells[0] = "Redexample"
        cells[1] = "NPC"
        cells[2] = "2"
        cells[3] = str(gold)
        (self.ledger / "economy_state.csv").write_text(header + "\n" + ",".join(cells) + "\n", encoding="utf-8")
        (self.ledger / "nation_id_map.csv").write_text(
            "nation_name,nation_id,sheet_id,capital_province,tier,provinces\n"
            "Redexample,801,S801,1,NPC,2\n",
            encoding="utf-8",
        )


class ExampleTests(unittest.TestCase):
    def test_example_order_and_placeholders(self) -> None:
        raw = EXAMPLE.read_text(encoding="utf-8")
        config = json.loads(raw)
        loaded = npc_runner.load_config(EXAMPLE)
        self.assertEqual([row["name"] for row in loaded["stages"]], [row["name"] for row in config["stages"]])
        by_mode = {"season": [], "settlement": []}
        for row in config["stages"]:
            for mode in row["modes"]:
                by_mode[mode].append(row["name"])
        self.assertEqual(by_mode["season"], SEASON_ORDER)
        self.assertEqual(by_mode["settlement"], SETTLEMENT_ORDER)
        kinds = {row["name"]: row["kind"] for row in config["stages"]}
        self.assertEqual(kinds["income"], "report")
        self.assertEqual(kinds["trade_income"], "report")
        self.assertEqual(kinds["unions_position"], "manual")
        self.assertEqual(kinds["diffusion"], "script")
        by_name = {row["name"]: row for row in config["stages"]}
        self.assertIsNone(by_name["diffusion"]["dry_argv"])
        self.assertIsNone(by_name["apply_research"]["dry_argv"])
        self.assertIn("--apply-pending", by_name["apply_research"]["argv"])
        self.assertTrue(by_name["apply_research"]["writes"])
        self.assertIn("--apply", by_name["npc_economy_step"]["argv"])
        self.assertNotIn("--apply", by_name["npc_economy_step"]["dry_argv"])
        self.assertIn("--apply", by_name["specials_growth"]["argv"])
        self.assertEqual(by_name["vassal_loyalty"]["dry_argv"][-1], "list")
        self.assertTrue(by_name["vassal_loyalty"]["seeded"])
        self.assertTrue(str(by_name["vassal_loyalty"]["seed_rows_from"]).endswith("vassal_loyalty.csv"))
        self.assertEqual(by_name["coalitions"]["seed_rows_from"], "count_new_rolls")
        self.assertIn("no candidates to roll", by_name["coalitions"]["skip_exit_patterns"])
        self.assertIn("unplaced", by_name["income"]["exit_branches"]["2"])
        self.assertIn("KeyError", by_name["income"]["exit_branches"]["1"])
        self.assertEqual(by_name["income"]["foreach"]["source"], "nation_id_map")
        self.assertEqual(by_name["income"]["foreach"]["key"], "sheet_id")
        self.assertEqual(by_name["income"]["foreach"]["filter"], "starting_armies")
        income = next(row for row in loaded["stages"] if row["name"] == "income")
        self.assertEqual(income["foreach"]["key"], "sheet_id")
        self.assertEqual(income["foreach"]["filter"], "starting_armies")
        self.assertEqual(loaded["specials_ledger_dir"], "/PLACEHOLDER/specials-ledger")
        self.assertIsNone(loaded["name_aliases_csv"])
        self.assertEqual(loaded["player_nations"], [])
        self.assertEqual(loaded["gate_waive_classes"], ["subject", "integrating"])
        self.assertIsNone(loaded["specials_traits_path"])
        self.assertIsNone(loaded["vassal_loyalty_csv"])
        self.assertIsNone(loaded["unions_csv"])
        self.assertIn("{nation}", by_name["income"]["argv"])
        self.assertIsNone(by_name["trade_income"].get("foreach"))
        self.assertIsNone(by_name["audit_check"]["argv"][-1])
        self.assertNotIn("seed_counter", raw)
        self.assertIn("/PLACEHOLDER/", raw)
        self.assertNotIn(str(ROOT), raw)
        self.assertEqual(loaded["reconcile"], {"enabled": False, "threshold": 0, "resource": None})


class RollsTests(RunnerCase):
    def test_floor_log_and_roller_lines(self) -> None:
        log = self.ledger / "rolls.jsonl"
        log.write_text(
            "\n".join(
                [
                    json.dumps({"type": "scout", "seed": 2026111778, "nation": "Redexample"}),
                    json.dumps(
                        {
                            "type": "battle",
                            "seed": 2026111999,
                            "timestamp": "2026-12-08T00:00:00Z",
                            "run_id": "entropy",
                        }
                    ),
                    json.dumps({"type": "battle", "seed": 2**63, "timestamp": "2026-12-08T00:00:00Z", "run": "npc_cycle"}),
                    "# comment",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        before = log.read_bytes()
        text = self.invoke(["rolls", "next"])
        self.assertEqual(self.code, 0, self.err)
        self.assertEqual(text.strip(), "2026111779")
        self.assertEqual(log.read_bytes(), before)
        self.assertFalse((self.ledger / "rolls_floor.json").exists())
        text = self.invoke(["rolls", "floor", "--set", "2026111806"])
        self.assertEqual(text.strip(), "floor 2026111806")
        text = self.invoke(["rolls", "next", "--n", "2"])
        self.assertEqual(text.splitlines(), ["2026111807", "2026111808"])
        self.assertEqual(log.read_bytes(), before)
        self.assertFalse((self.ledger / "seed_counter.json").exists())
        refused = self.invoke(["rolls", "floor", "--set", "2026111800"])
        self.assertEqual(self.code, 2)
        self.assertIn("lower", self.err)
        self.assertEqual(refused, "")
        self.assertEqual(self.invoke(["rolls", "floor"]).strip(), "floor 2026111806")

    def test_next_with_only_a_floor_writes_nothing(self) -> None:
        missing = self.invoke(["rolls", "next"])
        self.assertEqual(self.code, 2)
        self.assertIn("rolls log not found", self.err)
        self.assertEqual(missing, "")
        self.assertFalse((self.ledger / "rolls.jsonl").exists())
        self.invoke(["rolls", "floor", "--set", "2026111806", "--init"])
        self.assertEqual(self.code, 0, self.err)
        text = self.invoke(["rolls", "next"])
        self.assertEqual(text.strip(), "2026111807")
        self.assertEqual((self.ledger / "rolls.jsonl").read_text(encoding="utf-8"), "")
        kept = (self.ledger / "rolls.jsonl").read_bytes()
        again = self.invoke(["rolls", "next", "--init"])
        self.assertEqual(again.strip(), "2026111807")
        self.assertEqual((self.ledger / "rolls.jsonl").read_bytes(), kept)

    def test_append_format_refusals_and_roll_under(self) -> None:
        self.invoke(["rolls", "floor", "--set", "2026111806", "--init"])
        low = self.invoke(
            [
                "rolls", "append", "--type", "scout", "--cycle", "6", "--nation", "Redexample",
                "--basis", "70", "--seed", "2026111806", "--roll", "10", "--outcome", "seen",
            ]
        )
        self.assertEqual(self.code, 2)
        self.assertIn("below next", self.err)
        self.assertEqual((self.ledger / "rolls.jsonl").read_text(encoding="utf-8"), "")
        self.assertEqual(low, "")
        text = self.invoke(
            [
                "rolls", "append", "--type", "scout", "--cycle", "6",
                "--nation", "Redexample", "--target", "Blueexample",
                "--basis", "70", "--parts", '{"eyes": 1}',
                "--seed", "2026111807", "--roll", "55", "--outcome", "seen",
            ]
        )
        self.assertEqual(self.code, 0, self.err)
        self.assertIn("appended scout seed 2026111807", text)
        line = (self.ledger / "rolls.jsonl").read_text(encoding="utf-8").strip()
        self.assertEqual(
            line,
            '{"type": "scout", "cycle": 6, "nation": "Redexample", "target": "Blueexample", '
            '"basis": 70, "parts": {"eyes": 1}, "seed": 2026111807, "roll": 55, "outcome": "seen"}',
        )
        again = self.invoke(
            [
                "rolls", "append", "--from-json",
                json.dumps({"seed": 2026111807, "type": "scout", "cycle": 6, "nation": "Redexample", "outcome": "seen", "roll": 1, "basis": 1, "parts": {}}),
            ]
        )
        self.assertEqual(again, "")
        self.assertIn("already", self.err)
        reordered = self.invoke(
            [
                "rolls", "append", "--from-json",
                json.dumps({
                    "outcome": "seen", "roll": 3, "seed": 2026111808, "parts": {},
                    "basis": 10, "nation": "Redexample", "cycle": 6, "type": "scout",
                }),
            ]
        )
        self.assertEqual(self.code, 0, self.err)
        self.assertIn("2026111808", reordered)
        second = (self.ledger / "rolls.jsonl").read_text(encoding="utf-8").splitlines()[1]
        self.assertTrue(second.startswith('{"type": "scout", "cycle": 6, "nation": "Redexample", "basis": 10,'))
        rolled = self.invoke(
            ["rolls", "roll", "--type", "scout", "--cycle", "6", "--nation", "Redexample", "--basis", "100"]
        )
        self.assertEqual(self.code, 0, self.err)
        record = json.loads((self.ledger / "rolls.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(record["seed"], 2026111809)
        self.assertEqual(record["roll"], random.Random(2026111809).randint(1, 100))
        self.assertEqual(record["outcome"], "pass")
        self.assertNotIn("target", record)
        self.assertIn(f"roll {record['roll']} pass", rolled)
        fail = self.invoke(
            ["rolls", "roll", "--type", "scout", "--cycle", "6", "--nation", "Redexample", "--basis", "0"]
        )
        self.assertIn("fail", fail)
        record = json.loads((self.ledger / "rolls.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(record["outcome"], "fail")
        self.assertGreaterEqual(record["roll"], 1)
        self.assertLessEqual(record["roll"], 100)

    def test_two_writers_do_not_interleave(self) -> None:
        self.invoke(["rolls", "floor", "--set", "2026111806", "--init"])
        errors = []

        def once() -> None:
            try:
                npc_runner.roll_and_append(
                    self.ledger / "rolls.jsonl",
                    kind="scout",
                    cycle=6,
                    nation="Redexample",
                    basis=100,
                    parts={},
                    target=None,
                )
            except Exception as exc:  # pragma: no cover - assertion below
                errors.append(exc)

        threads = [threading.Thread(target=once) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        lines = (self.ledger / "rolls.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        seeds = []
        for line in lines:
            obj = json.loads(line)
            seeds.append(obj["seed"])
            self.assertEqual(obj["nation"], "Redexample")
        self.assertEqual(sorted(seeds), [2026111807, 2026111808])


class RunTests(RunnerCase):
    def test_run_order(self) -> None:
        order = self.tmp / "order.txt"
        body = (
            "import pathlib, sys\n"
            f"path = pathlib.Path({str(order)!r})\n"
            "path.parent.mkdir(parents=True, exist_ok=True)\n"
            "with path.open('a', encoding='utf-8') as handle:\n"
            "    handle.write(sys.argv[1] + '\\n')\n"
        )
        script = self.script("order.py", body)
        stages = [
            stage("alpha", argv=[PY, str(script), "alpha"], cwd=str(self.scripts)),
            stage("beta", kind="report", argv=[PY, str(script), "beta"], cwd=str(self.scripts), dry_argv=[PY, str(script), "beta"]),
            stage("gamma", argv=[PY, str(script), "gamma"], cwd=str(self.scripts)),
        ]
        self.write_config(stages)
        self.quiet_gates()
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, text + self.err)
        self.assertEqual(order.read_text(encoding="utf-8").splitlines(), ["alpha", "beta", "gamma"])
        self.assertIn("CLEARED TO POST", text)
        run = self.run_id(text)
        state = json.loads((self.ledger / "runs" / run / "state.json").read_text(encoding="utf-8"))
        self.assertEqual([row["name"] for row in state["stages"]], ["alpha", "beta", "gamma"])
        self.assertEqual([row["status"] for row in state["stages"]], ["done", "done", "done"])
        raw = (self.ledger / "runs" / run / "state.json").read_text(encoding="utf-8")
        self.assertEqual(raw, json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
        self.assertFalse((self.ledger / "runs" / run / "state.json.tmp").exists())
        listed = self.invoke(["npc", "run", "--list"])
        self.assertIn(run, listed)
        status = self.invoke(["npc", "run", "--status", run])
        self.assertIn("alpha\tdone\texit 0", status)
        self.assertIn("cleared", status)

    def test_resume_after_failure_and_changed_fingerprint(self) -> None:
        target = self.tmp / "a.txt"
        flag = self.tmp / "b-fail"
        flag.write_text("yes\n", encoding="utf-8")
        script_a = self.script("a.py", f"import pathlib\npathlib.Path({str(target)!r}).write_text('one\\n', encoding='utf-8')\n")
        script_b = self.script(
            "b.py",
            "import pathlib, sys\n"
            f"flag = pathlib.Path({str(flag)!r})\n"
            "if flag.is_file():\n"
            "    sys.exit(1)\n",
        )
        later = self.tmp / "c.txt"
        script_c = self.script("c.py", f"import pathlib\npathlib.Path({str(later)!r}).write_text('c\\n', encoding='utf-8')\n")
        self.write_config(
            [
                stage("alpha", argv=[PY, str(script_a)], cwd=str(self.scripts), writes=[str(target)]),
                stage("beta", argv=[PY, str(script_b)], cwd=str(self.scripts)),
                stage("gamma", argv=[PY, str(script_c)], cwd=str(self.scripts)),
            ]
        )
        self.quiet_gates()
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1)
        self.assertIn("NOT CLEARED TO POST", text)
        self.assertFalse(later.exists())
        run = self.run_id(text)
        flag.unlink()
        resumed = self.invoke(["npc", "run", "--resume", run])
        self.assertEqual(self.code, 0, resumed + self.err)
        self.assertIn("stage alpha: skip", resumed)
        self.assertIn("CLEARED TO POST", resumed)
        self.assertEqual(later.read_text(encoding="utf-8"), "c\n")
        target.write_text("tampered\n", encoding="utf-8")
        warned = self.invoke(["npc", "run", "--resume", run])
        self.assertIn("WARNING", warned)
        self.assertIn("alpha", warned)
        self.assertEqual(target.read_text(encoding="utf-8"), "one\n")

    def test_manual_stop_and_confirm(self) -> None:
        marker = self.tmp / "after.txt"
        script = self.script("after.py", f"import pathlib\npathlib.Path({str(marker)!r}).write_text('after\\n', encoding='utf-8')\n")
        self.write_config(
            [
                stage("book", kind="manual", manual_instructions="Book the union rows for Redexample."),
                stage("after", argv=[PY, str(script)], cwd=str(self.scripts)),
            ]
        )
        self.quiet_gates()
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1)
        self.assertIn("Book the union rows for Redexample.", text)
        self.assertIn("waiting_manual", text)
        self.assertIn("NOT CLEARED TO POST", text)
        self.assertFalse(marker.exists())
        run = self.run_id(text)
        again = self.invoke(["npc", "run", "--resume", run])
        self.assertEqual(self.code, 1)
        self.assertIn("Book the union rows", again)
        self.assertFalse(marker.exists())
        done = self.invoke(["npc", "run", "--resume", run, "--confirm", "book"])
        self.assertEqual(self.code, 0, done + self.err)
        self.assertIn("confirmed", done)
        self.assertEqual(marker.read_text(encoding="utf-8"), "after\n")
        self.assertIn("CLEARED TO POST", done)

    def test_income_exit_2_is_its_own_branch(self) -> None:
        script = self.script("income.py", "import sys\nsys.stderr.write('building missing\\n')\nsys.exit(int(sys.argv[1]))\n")
        later = self.tmp / "later.txt"
        follow = self.script("later.py", f"import pathlib\npathlib.Path({str(later)!r}).write_text('no\\n', encoding='utf-8')\n")
        self.write_config(
            [
                stage(
                    "income",
                    kind="report",
                    argv=[PY, str(script), "2"],
                    cwd=str(self.scripts),
                    exit_branches={
                        "2": "unplaced buildings: income.py exited 2. A building is not placed.",
                        "1": "KeyError: income.py exited 1. A nation or column was missing.",
                    },
                ),
                stage("later", argv=[PY, str(follow)], cwd=str(self.scripts)),
            ]
        )
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1)
        self.assertIn("unplaced buildings", text)
        self.assertIn("exit 2", text)
        self.assertNotIn("KeyError", text)
        self.assertIn("NOT CLEARED TO POST", text)
        self.assertFalse(later.exists())
        self.write_config(
            [
                stage(
                    "income",
                    kind="report",
                    argv=[PY, str(script), "1"],
                    cwd=str(self.scripts),
                    exit_branches={
                        "2": "unplaced buildings: income.py exited 2.",
                        "1": "KeyError: income.py exited 1. A nation or column was missing.",
                    },
                )
            ]
        )
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertIn("KeyError", text)
        self.assertNotIn("unplaced", text)

    def test_no_candidates_is_an_ok_skip(self) -> None:
        self.invoke(["rolls", "floor", "--set", "2026111806", "--init"])
        script = self.script(
            "coalitions.py",
            "import sys\n"
            "if sys.argv[1] == 'empty':\n"
            "    sys.stdout.write('no candidates to roll\\n')\n"
            "    sys.exit(1)\n"
            "sys.exit(1)\n",
        )
        later = self.tmp / "later.txt"
        follow = self.script("later.py", f"import pathlib\npathlib.Path({str(later)!r}).write_text('yes\\n', encoding='utf-8')\n")
        self.write_config(
            [
                stage(
                    "coalitions",
                    argv=[PY, str(script), "empty"],
                    cwd=str(self.scripts),
                    seeded=True,
                    seed_rows_from="count_new_rolls",
                    skip_exit_patterns=["no candidates to roll"],
                ),
                stage("later", argv=[PY, str(follow)], cwd=str(self.scripts)),
            ]
        )
        self.quiet_gates()
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, text + self.err)
        self.assertIn("coalitions: skipped", text)
        self.assertEqual(later.read_text(encoding="utf-8"), "yes\n")
        self.assertEqual((self.ledger / "rolls.jsonl").read_text(encoding="utf-8"), "")
        self.write_config(
            [
                stage("coalitions", argv=[PY, str(script), "boom"], cwd=str(self.scripts), skip_exit_patterns=["no candidates to roll"]),
                stage("later", argv=[PY, str(follow)], cwd=str(self.scripts)),
            ]
        )
        later.unlink()
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1)
        self.assertIn("NOT CLEARED TO POST", text)
        self.assertFalse(later.exists())

    def test_seed_match_and_mismatch(self) -> None:
        self.invoke(["rolls", "floor", "--set", "2026111806", "--init"])
        rolls = self.ledger / "rolls.jsonl"
        csv_path = self.ledger / "loyalty_rows.csv"
        csv_path.write_text("subject,overlord\nRedexample,Blueexample\n\nGreencase,Blueexample\n", encoding="utf-8")
        script = self.script(
            "loyalty.py",
            "import json, sys\n"
            "seed = int(sys.argv[1])\n"
            "mode = sys.argv[2]\n"
            f"path = {str(rolls)!r}\n"
            "if mode == 'match':\n"
            "    seeds = [seed, seed + 1]\n"
            "elif mode == 'short':\n"
            "    seeds = [seed]\n"
            "else:\n"
            "    seeds = [seed, seed + 2]\n"
            "with open(path, 'a', encoding='utf-8') as handle:\n"
            "    handle.write('# note\\n')\n"
            "    for item in seeds:\n"
            "        handle.write(json.dumps({'type': 'loyalty', 'seed': item, 'nation': 'Redexample'}) + '\\n')\n"
            "    handle.write(json.dumps({'type': 'battle', 'seed': 99, 'timestamp': 't', 'run_id': 'entropy'}) + '\\n')\n",
        )
        self.write_config(
            [
                stage(
                    "vassal_loyalty",
                    argv=[PY, str(script), "{seed_base}", "match"],
                    cwd=str(self.scripts),
                    seeded=True,
                    seed_rows_from=str(csv_path),
                    writes=[str(rolls)],
                )
            ]
        )
        self.quiet_gates()
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, text + self.err)
        self.assertIn("CLEARED TO POST", text)
        seeds = [json.loads(line)["seed"] for line in rolls.read_text(encoding="utf-8").splitlines() if line.startswith("{") and '"loyalty"' in line]
        self.assertEqual(seeds, [2026111807, 2026111808])
        nxt = self.invoke(["rolls", "next"])
        self.assertEqual(nxt.strip(), "2026111809")
        self.write_config(
            [
                stage(
                    "vassal_loyalty",
                    argv=[PY, str(script), "{seed_base}", "short"],
                    cwd=str(self.scripts),
                    seeded=True,
                    seed_rows_from=str(csv_path),
                )
            ]
        )
        bad = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1)
        self.assertIn("SEED MISMATCH", bad)
        self.assertIn("2026111809", bad)
        self.assertIn("2026111810", bad)
        self.assertIn("NOT CLEARED TO POST", bad)
        gap_script_mode = "gap"
        self.write_config(
            [
                stage(
                    "coalitions",
                    argv=[PY, str(script), "{seed_base}", gap_script_mode],
                    cwd=str(self.scripts),
                    seeded=True,
                    seed_rows_from="count_new_rolls",
                )
            ]
        )
        # The short run appended one counter seed, so next has moved. A gap from that base must fail.
        gap = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1)
        self.assertIn("SEED MISMATCH", gap)

    def test_snapshot_and_rollback_leave_the_log(self) -> None:
        target = self.tmp / "sheet.txt"
        target.write_text("before\n", encoding="utf-8")
        rolls = self.ledger / "rolls.jsonl"
        rolls.write_text('{"type": "scout", "seed": 2026111800, "nation": "Redexample"}\n', encoding="utf-8")
        script = self.script(
            "write.py",
            "import json, pathlib, sys\n"
            f"pathlib.Path({str(target)!r}).write_text('after\\n', encoding='utf-8')\n"
            f"handle = open({str(rolls)!r}, 'a', encoding='utf-8')\n"
            "handle.write(json.dumps({'type': 'loyalty', 'seed': 2026111807, 'nation': 'Redexample'}) + '\\n')\n"
            "handle.close()\n",
        )
        self.write_config(
            [stage("apply", argv=[PY, str(script)], cwd=str(self.scripts), writes=[str(target), str(rolls)])]
        )
        self.quiet_gates()
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, text + self.err)
        self.assertEqual(target.read_text(encoding="utf-8"), "after\n")
        run = self.run_id(text)
        rolled = self.invoke(["npc", "run", "--rollback", run, "--stage", "apply"])
        self.assertEqual(self.code, 0, rolled + self.err)
        self.assertIn("append-only", rolled)
        self.assertIn("never rolled back", rolled)
        self.assertEqual(target.read_text(encoding="utf-8"), "before\n")
        self.assertIn("2026111807", rolls.read_text(encoding="utf-8"))

    def test_dry_run_writes_nothing_but_the_run_dir(self) -> None:
        touched = self.ledger / "touched.txt"
        script = self.script(
            "step.py",
            "import pathlib, sys\n"
            f"dest = pathlib.Path({str(touched)!r})\n"
            "if 'APPLY' in sys.argv:\n"
            "    dest.write_text('written\\n', encoding='utf-8')\n",
        )
        self.invoke(["rolls", "floor", "--set", "2026111806", "--init"])
        floor_before = (self.ledger / "rolls_floor.json").read_bytes()
        log_before = (self.ledger / "rolls.jsonl").read_bytes()
        self.write_config(
            [
                stage(
                    "economy",
                    argv=[PY, str(script), "APPLY"],
                    dry_argv=[PY, str(script)],
                    cwd=str(self.scripts),
                    writes=[str(touched)],
                ),
                stage("research", argv=[PY, str(script), "APPLY"], cwd=str(self.scripts), dry_argv=None, writes=[str(touched)]),
                stage("note", kind="manual", manual_instructions="Apply the sheet by hand."),
            ]
        )
        self.quiet_gates()
        text = self.invoke(["--dry-run", "npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, text + self.err)
        self.assertIn("dry-run finished", text)
        self.assertIn("PROVISIONAL (dry run):", text)
        self.assertIn("Only a live run can clear.", text)
        self.assertNotIn("CLEARED TO POST", text)
        self.assertFalse(any(line == "CLEARED TO POST" for line in text.splitlines()))
        self.assertIn("manual stage not run", text)
        self.assertIn("no dry-run", text)
        self.assertFalse(touched.exists())
        self.assertEqual((self.ledger / "rolls.jsonl").read_bytes(), log_before)
        self.assertEqual((self.ledger / "rolls_floor.json").read_bytes(), floor_before)
        self.assertFalse((self.ledger / "seed_counter.json").exists())
        run = self.run_id(text)
        self.assertTrue((self.ledger / "runs" / run / "state.json").is_file())

    def test_gates_fail_on_income_only_and_pass_when_allowlisted(self) -> None:
        script = self.script("ok.py", "raise SystemExit(0)\n")
        self.write_config([stage("ok", argv=[PY, str(script)], cwd=str(self.scripts))])
        self.quiet_gates()
        self.income_economy(4)
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1)
        self.assertIn("NOT CLEARED TO POST", text)
        self.assertIn("Redexample", text)
        run = self.run_id(text)
        confirmed = self.invoke(["npc", "run", "--resume", run, "--confirm", "gates"])
        self.assertEqual(self.code, 1)
        self.assertIn("NOT CLEARED TO POST", confirmed)
        self.assertIn("allowlist", confirmed.casefold())
        config = json.loads((self.ledger / "npc_runner.json").read_text(encoding="utf-8"))
        config["income_only_allowlist"] = ["The Redexample"]
        (self.ledger / "npc_runner.json").write_text(json.dumps(config), encoding="utf-8")
        cleared = self.invoke(["npc", "run", "--resume", run])
        self.assertEqual(self.code, 0, cleared + self.err)
        self.assertIn("CLEARED TO POST", cleared)

    def test_reconcile_gate_is_optional_and_confirm_does_not_waive_it(self) -> None:
        script = self.script("ok.py", "raise SystemExit(0)\n")
        self.write_config(
            [stage("ok", argv=[PY, str(script)], cwd=str(self.scripts))],
            reconcile={"enabled": True, "threshold": 0, "resource": None},
        )
        self.quiet_gates()
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1, text + self.err)
        self.assertIn("Reconcile: missing resources.csv", text)
        self.assertIn("NOT CLEARED TO POST", text)
        self.assertIn("does not waive", text)
        run = self.run_id(text)
        confirmed = self.invoke(["npc", "run", "--resume", run, "--confirm", "gates"])
        self.assertEqual(self.code, 1, confirmed + self.err)
        self.assertIn("NOT CLEARED TO POST", confirmed)
        self.assertIn("does not waive", confirmed)
        config = json.loads((self.ledger / "npc_runner.json").read_text(encoding="utf-8"))
        config["reconcile"]["enabled"] = False
        (self.ledger / "npc_runner.json").write_text(json.dumps(config), encoding="utf-8")
        cleared = self.invoke(["npc", "run", "--resume", run])
        self.assertEqual(self.code, 0, cleared + self.err)
        self.assertIn("Reconcile: off.", cleared)
        self.assertIn("CLEARED TO POST", cleared)

    def test_a_missing_specials_file_is_not_skipped(self) -> None:
        script = self.script("ok.py", "raise SystemExit(0)\n")
        self.write_config([stage("ok", argv=[PY, str(script)], cwd=str(self.scripts))])
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1)
        self.assertIn("missing file: npc_personality.csv", text)
        self.assertIn("GM action items", text)
        self.assertIn("NOT CLEARED TO POST", text)
        self.assertNotIn("auto-skip", text.casefold())
        run = self.run_id(text)
        cleared = self.invoke(["npc", "run", "--resume", run, "--confirm", "gates"])
        self.assertEqual(self.code, 0, cleared + self.err)
        self.assertIn("CLEARED TO POST", cleared)
        self.assertIn("confirmed", cleared.casefold())

    def test_in_repo_paths_are_refused(self) -> None:
        text = self.invoke(["--ledger", str(ROOT), "rolls", "next"])
        self.assertEqual(self.code, 2)
        self.assertIn("inside the repo", self.err)
        self.assertEqual(text, "")
        link = self.tmp / "into-repo"
        link.symlink_to(ROOT)
        self.invoke(["--ledger", str(link), "npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 2)
        self.assertIn("inside the repo", self.err)
        self.invoke(["rolls", "next", "--rolls", str(EXAMPLE)])
        self.assertEqual(self.code, 2)
        self.assertIn("inside the repo", self.err)
        self.invoke(["npc", "run", "--config", str(EXAMPLE), "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 2)
        self.assertIn("inside the repo", self.err)
        world = ROOT / "data" / "world.json"
        before = world.read_bytes()
        marker = self.tmp / "ran.txt"
        script = self.script("ran.py", f"import pathlib\npathlib.Path({str(marker)!r}).write_text('ran\\n', encoding='utf-8')\n")
        self.write_config(
            [stage("bad", argv=[PY, str(script)], cwd=str(ROOT), writes=[str(world)])]
        )
        self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 2)
        self.assertIn("inside the repo", self.err)
        self.assertEqual(world.read_bytes(), before)
        self.assertFalse(marker.exists())

    def test_foreach_collects_failures_and_resume_reruns_those_names(self) -> None:
        calls = self.tmp / "calls.txt"
        flag = self.tmp / "bad-fails"
        flag.write_text("yes\n", encoding="utf-8")
        script = self.script(
            "income.py",
            "import pathlib, sys\n"
            "nation = sys.argv[1]\n"
            f"path = pathlib.Path({str(calls)!r})\n"
            "with path.open('a', encoding='utf-8') as handle:\n"
            "    handle.write(nation + '\\n')\n"
            f"if nation == 'Bad' and pathlib.Path({str(flag)!r}).is_file():\n"
            "    sys.stderr.write('KeyError: Bad\\n')\n"
            "    sys.exit(1)\n"
            "if nation == 'Unplaced':\n"
            "    sys.exit(2)\n"
            "print('report ' + nation)\n",
        )
        self.quiet_gates()
        (self.ledger / "nation_id_map.csv").write_text(
            "nation_name,nation_id,sheet_id,capital_province,tier,provinces\n"
            "Redexample,1,Redexample,1,NPC,1\n"
            "Bad,2,Bad,1,NPC,1\n"
            "Unplaced,3,Unplaced,1,NPC,1\n"
            "NoArmy,4,NoArmy,1,NPC,1\n"
            "Out,5,Out,1,NPC,1\n",
            encoding="utf-8",
        )
        (self.ledger / "starting_armies.csv").write_text(
            "nation,tier\nRedexample,NPC\nBad,NPC\nUnplaced,NPC\nOut,NPC\n",
            encoding="utf-8",
        )
        self.write_config(
            [
                stage(
                    "income",
                    kind="report",
                    argv=[PY, str(script), "{nation}"],
                    cwd=str(self.scripts),
                    dry_argv=[PY, str(script), "{nation}"],
                    exit_branches={
                        "1": "KeyError: income.py exited 1. A nation or column was missing.",
                        "2": "unplaced buildings: income.py exited 2. A building is not placed.",
                    },
                    foreach={
                        "source": "csv",
                        "path": str(self.ledger / "nation_id_map.csv"),
                        "column": "sheet_id",
                        "require_in": [{"path": str(self.ledger / "starting_armies.csv"), "column": "nation"}],
                        "exclude": ["Out"],
                    },
                )
            ]
        )
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1)
        self.assertIn("NOT CLEARED TO POST", text)
        self.assertIn("skipped: no starting_armies.csv row", text)
        self.assertIn("NoArmy", text)
        self.assertIn("failed nations:", text)
        self.assertIn("Bad", text)
        self.assertIn("Unplaced", text)
        self.assertIn("unplaced buildings", text)
        self.assertNotIn("Out:", text)
        self.assertEqual(calls.read_text(encoding="utf-8").splitlines(), ["Redexample", "Bad", "Unplaced"])
        run = self.run_id(text)
        combined = (self.ledger / "runs" / run / "reports" / "income" / "combined.txt").read_text(encoding="utf-8")
        self.assertIn("## Redexample", combined)
        self.assertIn("report Redexample", combined)
        self.assertIn("## NoArmy", combined)
        flag.unlink()
        resumed = self.invoke(["npc", "run", "--resume", run])
        self.assertIn("Redexample: skip (done)", resumed)
        self.assertIn("Unplaced: failed", resumed)
        self.assertEqual(
            calls.read_text(encoding="utf-8").splitlines(),
            ["Redexample", "Bad", "Unplaced", "Bad", "Unplaced"],
        )
        self.assertNotIn("\nRedexample\n", "\n" + calls.read_text(encoding="utf-8").split("Unplaced\n", 1)[1])

    def test_placeholder_forms_flag_is_omitted(self) -> None:
        seen = self.tmp / "argv.txt"
        script = self.script(
            "audit.py",
            "import json, pathlib, sys\n"
            f"pathlib.Path({str(seen)!r}).write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n",
        )
        self.write_config(
            [
                stage(
                    "audit_check",
                    argv=[PY, str(script), "--forms", None, "--keep", "yes"],
                    cwd=str(self.scripts),
                    dry_argv=[PY, str(script), "--forms", "/PLACEHOLDER/forms.csv", "--keep", "yes"],
                )
            ]
        )
        self.quiet_gates()
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, text + self.err)
        self.assertEqual(json.loads(seen.read_text(encoding="utf-8")), ["--keep", "yes"])
        seen.unlink()
        self.invoke(["--dry-run", "npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Autumn"])
        self.assertEqual(self.code, 0, self.err)
        self.assertEqual(json.loads(seen.read_text(encoding="utf-8")), ["--keep", "yes"])

    def test_rolls_log_resolution_order_and_floor_beside_the_log(self) -> None:
        canonical = self.tmp / "gm" / "rolls.jsonl"
        canonical.parent.mkdir()
        canonical.write_text(json.dumps({"type": "scout", "seed": 2026111778, "nation": "Redexample"}) + "\n", encoding="utf-8")
        self.write_config([], extra_rolls=str(canonical))
        # write_config doesn't take extra_rolls; write the file directly.
        body = json.loads((self.ledger / "npc_runner.json").read_text(encoding="utf-8"))
        body["rolls_log"] = str(canonical)
        body["stages"] = [stage("noop", argv=[PY, "-c", "raise SystemExit(0)"], cwd=str(self.scripts))]
        (self.ledger / "npc_runner.json").write_text(json.dumps(body), encoding="utf-8")
        text = self.invoke(["rolls", "next"])
        self.assertEqual(self.code, 0, self.err)
        self.assertEqual(text.strip(), "2026111779")
        self.invoke(["rolls", "floor", "--set", "2026111806"])
        self.assertTrue((canonical.parent / "rolls_floor.json").is_file())
        self.assertFalse((self.ledger / "rolls_floor.json").exists())
        self.assertEqual(self.invoke(["rolls", "next"]).strip(), "2026111807")
        other = self.tmp / "other" / "rolls.jsonl"
        other.parent.mkdir()
        other.write_text(json.dumps({"type": "scout", "seed": 2026111810, "nation": "Redexample"}) + "\n", encoding="utf-8")
        os.environ["NB_ROLLS_LOG"] = str(other)
        try:
            self.assertEqual(self.invoke(["rolls", "next"]).strip(), "2026111811")
            flagged = self.tmp / "flagged.jsonl"
            flagged.write_text(json.dumps({"type": "scout", "seed": 2026111820, "nation": "Redexample"}) + "\n", encoding="utf-8")
            self.assertEqual(self.invoke(["rolls", "next", "--rolls", str(flagged)]).strip(), "2026111821")
        finally:
            os.environ.pop("NB_ROLLS_LOG", None)
        before = canonical.read_bytes()
        self.invoke(["rolls", "next", "--rolls", str(canonical), "--init"])
        self.assertEqual(canonical.read_bytes(), before)
        missing = self.tmp / "missing-rolls.jsonl"
        self.invoke(["rolls", "next", "--rolls", str(missing)])
        self.assertEqual(self.code, 2)
        self.assertIn("rolls log not found", self.err)
        self.assertFalse(missing.exists())

    def test_foreach_joins_sheet_codes_to_army_names(self) -> None:
        calls = self.tmp / "calls.txt"
        script = self.script(
            "income.py",
            "import pathlib, sys\n"
            f"path = pathlib.Path({str(calls)!r})\n"
            "with path.open('a', encoding='utf-8') as handle:\n"
            "    handle.write(sys.argv[1] + '\\n')\n",
        )
        self.quiet_gates()
        (self.ledger / "nation_id_map.csv").write_text(
            "nation_name,nation_id,sheet_id,capital_province,tier,provinces\n"
            "Pelmora,701,S701,1,NPC,1\n"
            "Tarmeld,702,S702,1,NPC,1\n"
            "  Quelmor ,703,S703,1,NPC,1\n"
            "NoArmy,704,S704,1,NPC,1\n"
            "Out,705,S705,1,NPC,1\n",
            encoding="utf-8",
        )
        blank = [""] * (len(npc_relations.ARMY_COLUMNS) - 2)

        def army_row(name: str) -> str:
            return ",".join([name, "NPC", *blank])

        (self.ledger / "starting_armies.csv").write_text(
            ",".join(npc_relations.ARMY_COLUMNS)
            + "\n"
            + "\n".join(army_row(name) for name in ("Pelmora (Ada)", "s702", "the quelmor"))
            + "\n",
            encoding="utf-8",
        )
        (self.ledger / "aliases.csv").write_text("alias,canonical\ns702,Tarmeld\n", encoding="utf-8")

        def use(foreach: dict) -> None:
            self.write_config(
                [
                    stage(
                        "income",
                        kind="report",
                        argv=[PY, str(script), "{nation}"],
                        cwd=str(self.scripts),
                        dry_argv=[PY, str(script), "{nation}"],
                        foreach=foreach,
                    )
                ]
            )

        use(
            {
                "source": "nation_id_map",
                "key": "sheet_id",
                "filter": "starting_armies",
                "exclude": ["Out"],
            }
        )
        dry = self.invoke(["--dry-run", "npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, dry + self.err)
        self.assertIn("dry-run: 3 nations matched", dry)
        self.assertIn("income S704: skipped: no starting_armies.csv row", dry)
        self.assertNotIn("Out:", dry)
        self.assertEqual(calls.read_text(encoding="utf-8").splitlines(), ["S701", "S702", "S703"])
        calls.write_text("", encoding="utf-8")
        use(
            {
                "source": "nation_id_map",
                "filter": "starting_armies",
                "exclude": ["Out"],
            }
        )
        omitted = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, omitted + self.err)
        self.assertEqual(calls.read_text(encoding="utf-8").splitlines(), ["S701", "S702", "S703"])
        calls.write_text("", encoding="utf-8")
        use(
            {
                "source": "csv",
                "path": str(self.ledger / "nation_id_map.csv"),
                "column": "sheet_id",
                "require_in": [{"path": str(self.ledger / "starting_armies.csv"), "column": "nation"}],
                "exclude": ["Out"],
            }
        )
        legacy = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, legacy + self.err)
        self.assertEqual(calls.read_text(encoding="utf-8").splitlines(), ["S701", "S702", "S703"])
        calls.write_text("", encoding="utf-8")
        specials = self.tmp / "specials"
        specials.mkdir()
        for name in ("specials_growth.csv", "npc_tech.csv", "special-npc-traits-GM-ONLY.md"):
            (specials / name).write_text((self.ledger / name).read_text(encoding="utf-8"), encoding="utf-8")
        (self.ledger / "starting_armies.csv").rename(specials / "starting_armies.csv")
        body = json.loads((self.ledger / "npc_runner.json").read_text(encoding="utf-8"))
        body["specials_ledger_dir"] = str(specials)
        body["stages"][0]["foreach"] = {
            "source": "nation_id_map",
            "key": "nation_name",
            "filter": "starting_armies",
            "exclude": ["Out"],
        }
        (self.ledger / "npc_runner.json").write_text(json.dumps(body), encoding="utf-8")
        named = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, named + self.err)
        self.assertEqual(calls.read_text(encoding="utf-8").splitlines(), ["Pelmora", "Tarmeld", "Quelmor"])
        self.write_config(
            [
                stage(
                    "income",
                    argv=[PY, str(script)],
                    cwd=str(self.scripts),
                    foreach={"source": "nation_id_map", "key": "nation_id", "filter": "starting_armies"},
                )
            ]
        )
        self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 2)
        self.assertIn("sheet_id or nation_name", self.err)

    def test_foreach_counts_an_alias_and_passes_the_canonical_nation_name(self) -> None:
        calls = self.tmp / "calls.txt"
        script = self.script(
            "income.py",
            "import pathlib, sys\n"
            f"path = pathlib.Path({str(calls)!r})\n"
            "with path.open('a', encoding='utf-8') as handle:\n"
            "    handle.write(sys.argv[1] + '\\n')\n",
        )
        self.quiet_gates()
        (self.ledger / "nation_id_map.csv").write_text(
            "nation_name,nation_id,sheet_id,capital_province,tier,provinces\n"
            "Pelmora,701,S701,1,NPC,1\n"
            "Tarmeld,702,S702,1,NPC,1\n"
            "NoArmy,704,S704,1,NPC,1\n",
            encoding="utf-8",
        )
        blank = [""] * (len(npc_relations.ARMY_COLUMNS) - 2)

        def army_row(name: str) -> str:
            return ",".join([name, "NPC", *blank])

        specials = self.tmp / "specials"
        specials.mkdir()
        for name in ("specials_growth.csv", "npc_tech.csv", "special-npc-traits-GM-ONLY.md"):
            (self.ledger / name).rename(specials / name)
        (specials / "starting_armies.csv").write_text(
            ",".join(npc_relations.ARMY_COLUMNS)
            + "\n"
            + "\n".join(army_row(name) for name in ("The Host of Pelmora (Ada)", "S702"))
            + "\n",
            encoding="utf-8",
        )
        (specials / "name_aliases.csv").write_text(
            "alias,nation_name\nHost of Pelmora,Pelmora\n",
            encoding="utf-8",
        )
        (self.ledger / "aliases.csv").write_text("alias,canonical\ns702,Tarmeld\n", encoding="utf-8")
        self.write_config(
            [
                stage(
                    "income",
                    kind="report",
                    argv=[PY, str(script), "{nation}"],
                    cwd=str(self.scripts),
                    dry_argv=[PY, str(script), "{nation}"],
                    foreach={
                        "source": "nation_id_map",
                        "key": "nation_name",
                        "filter": "starting_armies",
                    },
                )
            ],
            specials_ledger_dir=str(specials),
        )
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, text + self.err)
        self.assertEqual(calls.read_text(encoding="utf-8").splitlines(), ["Pelmora", "Tarmeld"])
        self.assertIn("income NoArmy: skipped: no starting_armies.csv row", text)
        calls.write_text("", encoding="utf-8")
        override = self.tmp / "only.csv"
        override.write_text("alias,nation_name\n", encoding="utf-8")
        body = json.loads((self.ledger / "npc_runner.json").read_text(encoding="utf-8"))
        body["name_aliases_csv"] = str(override)
        body["stages"][0]["foreach"]["key"] = "sheet_id"
        (self.ledger / "npc_runner.json").write_text(json.dumps(body), encoding="utf-8")
        overridden = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(calls.read_text(encoding="utf-8").splitlines(), ["S702"])
        self.assertIn("income S701: skipped: no starting_armies.csv row", overridden)
        self.assertEqual(self.code, 1)
        self.assertIn("unresolved name: The Host of Pelmora (Ada)", overridden)

    def test_nation_name_key_passes_the_alias_target_not_the_alias(self) -> None:
        aliases = {"host of pelmora": "Pelmora"}
        planned = npc_runner._plan_map_nations(
            [{"nation_name": "Host of Pelmora", "sheet_id": "S701"}],
            "nation_name",
            [("starting_armies.csv", {"host of pelmora"})],
            set(),
            aliases,
        )
        self.assertEqual(planned, [{"name": "Pelmora", "skip": None}])
        sheet = npc_runner._plan_map_nations(
            [{"nation_name": "Host of Pelmora", "sheet_id": "S701"}],
            "sheet_id",
            [("starting_armies.csv", {"host of pelmora", "pelmora"})],
            set(),
            aliases,
        )
        self.assertEqual(sheet[0]["name"], "S701")
        self.assertIsNone(sheet[0]["skip"])

    def test_specials_ledger_order_and_gate_names_the_directory(self) -> None:
        self.quiet_gates()
        script = self.script("noop.py", "raise SystemExit(0)\n")
        wrong = self.tmp / "wrong"
        wrong.mkdir()
        specials = self.tmp / "specials"
        specials.mkdir()
        names = (
            "specials_growth.csv",
            "starting_armies.csv",
            "npc_tech.csv",
            "special-npc-traits-GM-ONLY.md",
        )
        for name in names:
            (self.ledger / name).rename(specials / name)
        self.write_config(
            [stage("noop", argv=[PY, str(script)], cwd=str(self.scripts), dry_argv=[PY, str(script)])],
            specials_ledger_dir=str(wrong),
        )
        missed = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1)
        self.assertIn(f"Specials ledger: {wrong.resolve()}", missed)
        self.assertIn("missing file: specials_growth.csv", missed)
        self.assertIn("missing file: starting_armies.csv", missed)
        self.assertIn("missing file: npc_tech.csv", missed)
        self.assertIn("missing file: special-npc-traits-GM-ONLY.md", missed)
        self.assertNotIn("missing file: npc_personality.csv", missed)
        os.environ["NB_SPECIALS_LEDGER_DIR"] = str(specials)
        found = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, found + self.err)
        self.assertIn(f"Specials ledger: {specials.resolve()}", found)
        self.assertNotIn("missing file:", found)
        flagged = self.tmp / "flagged"
        flagged.mkdir()
        for name in names:
            (specials / name).rename(flagged / name)
        chosen = self.invoke(
            [
                "npc",
                "run",
                "--mode",
                "settlement",
                "--cycle",
                "6",
                "--season",
                "Winter",
                "--specials-ledger",
                str(flagged),
            ]
        )
        self.assertEqual(self.code, 0, chosen + self.err)
        self.assertIn(f"Specials ledger: {flagged.resolve()}", chosen)
        self.assertNotIn(f"Specials ledger: {specials.resolve()}", chosen)
        self.invoke(
            [
                "npc",
                "run",
                "--mode",
                "settlement",
                "--cycle",
                "6",
                "--season",
                "Winter",
                "--specials-ledger",
                str(ROOT),
            ]
        )
        self.assertEqual(self.code, 2)
        self.assertIn("inside the repo", self.err)

    def test_closing_gate_reads_size_words_and_integers(self) -> None:
        script = self.script("noop.py", "raise SystemExit(0)\n")
        for name in (
            "npc_personality.csv",
            "specials_growth.csv",
            "starting_armies.csv",
            "npc_tech.csv",
            "special-npc-traits-GM-ONLY.md",
            "nation_id_map.csv",
            "claims.csv",
            "aliases.csv",
        ):
            shutil.copy(FIXTURES / name, self.ledger / name)
        self.write_config(
            [stage("noop", argv=[PY, str(script)], cwd=str(self.scripts), dry_argv=[PY, str(script)])]
        )
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertNotEqual(self.code, 2, text + self.err)
        self.assertNotIn("must be an integer", self.err)
        self.assertNotIn("Yarveth: Missing starting armies", text)
        self.assertIn("Tarmeld: Missing starting armies baseline.", text)
        run = self.run_id(text)
        report = (self.ledger / "runs" / run / "logs" / "gates-specials.txt").read_text(encoding="utf-8")
        self.assertIn("army Small, fleet Large", report)
        self.assertIn("army 10, fleet 2", report)
        self.assertIn("army 4, fleet 0", report)
        header = ",".join(npc_relations.ARMY_COLUMNS)
        (self.ledger / "starting_armies.csv").write_text(
            header + "\nPelmora,NPC,4,yes,2,6,1,0,1,1,9,Giant,Small,Capital,3,4\n",
            encoding="utf-8",
        )
        refused = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 2, refused + self.err)
        self.assertIn("starting_armies.csv:2", self.err)
        self.assertIn("army_size", self.err)

    def _economy_csv(self, path: Path, rows: list[dict]) -> None:
        import npc_ledger

        fields = list(npc_ledger.ECONOMY_FIELDS) + ["status", "spend", "research", "builds", "cycle"]
        lines = [",".join(fields)]
        for item in rows:
            cells = ["0"] * len(npc_ledger.ECONOMY_FIELDS)
            cells[0] = item["nation"]
            cells[1] = item.get("tier", "NPC")
            cells[2] = "2"
            cells[3] = str(item.get("gold", 0))
            extra = [
                item.get("status", ""),
                item.get("spend", ""),
                item.get("research", ""),
                item.get("builds", ""),
                item.get("cycle", ""),
            ]
            lines.append(",".join(cells + extra))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _map(self, names: list[str]) -> None:
        lines = ["nation_name,nation_id,sheet_id,capital_province,tier,provinces"]
        for index, name in enumerate(names, start=801):
            lines.append(f"{name},{index},S{index},1,NPC,2")
        (self.ledger / "nation_id_map.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _blocked(self, text: str) -> str:
        for line in text.splitlines():
            if line.startswith("Blocked income-only nations:"):
                return line
        return ""

    def _cleared_line(self, text: str) -> bool:
        return any(line == "CLEARED TO POST" for line in text.splitlines())

    def test_income_gate_reads_economy_state_after_the_stage(self) -> None:
        import npc_ledger

        governing = self.tmp / "governing" / "economy_state.csv"
        governing.parent.mkdir()
        self._map(["Redexample"])
        self._economy_csv(self.ledger / "economy_state.csv", [{"nation": "Redexample", "gold": 4}])
        self._economy_csv(governing, [{"nation": "Redexample", "gold": 4}])
        (self.ledger / "resources.csv").write_text(
            "Nation,Gold,Food,Timber,Iron,Manpower\nRedexample,9,1,1,1,1\n",
            encoding="utf-8",
        )
        fields = list(npc_ledger.ECONOMY_FIELDS) + ["status", "spend", "research", "builds", "cycle"]
        cells = ["0"] * len(npc_ledger.ECONOMY_FIELDS)
        cells[0] = "Redexample"
        cells[1] = "NPC"
        cells[2] = "2"
        cells[3] = "4"
        spent = ",".join(cells + ["", "1", "", "", "6"])
        script = self.script(
            "step.py",
            "import pathlib\n"
            f"path = pathlib.Path({str(governing)!r})\n"
            f"path.write_text({','.join(fields)!r} + '\\n' + {spent!r} + '\\n', encoding='utf-8')\n",
        )
        self.write_config(
            [
                stage(
                    "npc_economy_step",
                    argv=[PY, str(script)],
                    dry_argv=[PY, str(script)],
                    cwd=str(self.scripts),
                    writes=[str(governing)],
                )
            ]
        )
        self.quiet_gates()
        stale = (self.ledger / "economy_state.csv").read_text(encoding="utf-8")
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, text + self.err)
        self.assertTrue(self._cleared_line(text))
        self.assertIn("Post-step activity: Redexample", text)
        self.assertEqual(self._blocked(text), "")
        self.assertEqual((self.ledger / "economy_state.csv").read_text(encoding="utf-8"), stale)
        self.assertIn("Redexample,9,1,1,1,1", (self.ledger / "resources.csv").read_text(encoding="utf-8"))
        self.assertIn(",1,", governing.read_text(encoding="utf-8"))

    def test_dry_run_uses_recorded_plan_and_never_clears(self) -> None:
        self._map(["Redexample"])
        self._economy_csv(self.ledger / "economy_state.csv", [{"nation": "Redexample", "gold": 4}])
        (self.ledger / "resources.csv").write_text(
            "Nation,Gold,Food,Timber,Iron,Manpower\nRedexample,9,0,0,0,1\n",
            encoding="utf-8",
        )
        script = self.script(
            "plan.py",
            "import json, pathlib, sys\n"
            "path = pathlib.Path(sys.argv[1])\n"
            "path.write_text(json.dumps({'cycle': 6, 'nations': [{'name': 'Redexample', 'spend': True}]}), encoding='utf-8')\n"
            "print('activity: Redexample spend')\n",
        )
        self.write_config(
            [
                stage(
                    "npc_economy_step",
                    argv=[PY, str(script), "{run_dir}/economy_record.json"],
                    dry_argv=[PY, str(script), "{run_dir}/economy_record.json"],
                    cwd=str(self.scripts),
                    writes=[str(self.ledger / "economy_state.csv")],
                )
            ]
        )
        self.quiet_gates()
        before = (self.ledger / "economy_state.csv").read_text(encoding="utf-8")
        text = self.invoke(["--dry-run", "npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, text + self.err)
        self.assertIn("PROVISIONAL (dry run):", text)
        self.assertIn("Only a live run can clear.", text)
        self.assertIn("dry-run finished", text)
        self.assertIn("Post-step activity: Redexample", text)
        self.assertFalse(self._cleared_line(text))
        self.assertNotIn("CLEARED TO POST", text)
        self.assertEqual((self.ledger / "economy_state.csv").read_text(encoding="utf-8"), before)
        bare = self.script("bare.py", "print('no plan')\n")
        self.write_config(
            [
                stage(
                    "npc_economy_step",
                    argv=[PY, str(bare)],
                    dry_argv=[PY, str(bare)],
                    cwd=str(self.scripts),
                    writes=[str(self.ledger / "economy_state.csv")],
                )
            ]
        )
        unevaluated = self.invoke(["--dry-run", "npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1, unevaluated + self.err)
        self.assertIn("PROVISIONAL (dry run):", unevaluated)
        self.assertIn("Only a live run can clear.", unevaluated)
        self.assertIn("NOT CLEARED TO POST", unevaluated)
        self.assertIn("Redexample", self._blocked(unevaluated))
        self.assertFalse(self._cleared_line(unevaluated))
        self.assertIn("pre-step exports", unevaluated)

    def test_class_waivers_are_counted_apart_from_the_allowlist(self) -> None:
        names = ["Redexample", "Silverexample", "Greenexample", "Goldexample", "Dunexample"]
        self._map(names)
        self._economy_csv(
            self.ledger / "economy_state.csv",
            [
                {"nation": "Redexample", "gold": 4},
                {"nation": "Silverexample", "gold": 4, "status": "integrating"},
                {"nation": "Greenexample", "gold": 4},
                {"nation": "Goldexample", "gold": 4},
                {"nation": "Dunexample", "gold": 4},
            ],
        )
        vassal_header = (
            "subject,overlord,tier,origin_class,since_cycle,cycles_served,support_pts,leniency_pts,"
            "overlord_threat,discontent,basis,last_roll,last_outcome,last_cycle_rolled,notes,status"
        )
        blank = "march,oath,2,1,0,0,0,0,border,1,hold,5,sample"
        (self.ledger / "vassal_loyalty.csv").write_text(
            vassal_header
            + "\n"
            + f"Redexample,Greenexample,{blank},\n"
            + f"Dunexample,Greenexample,{blank},independent\n",
            encoding="utf-8",
        )
        (self.ledger / "unions.csv").write_text(
            "senior,junior,type,cycle_formed,cycles_left,status\n"
            "Greenexample,Goldexample,annex,4,0,complete\n",
            encoding="utf-8",
        )
        script = self.script("ok.py", "raise SystemExit(0)\n")
        self.write_config([stage("ok", argv=[PY, str(script)], cwd=str(self.scripts))])
        self.quiet_gates()
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1, text + self.err)
        self.assertIn("Allowlist count: 0", text)
        self.assertIn("Class waivers (subject): 1", text)
        self.assertIn("Class waivers (integrating): 1", text)
        blocked = self._blocked(text)
        self.assertIn("Greenexample", blocked)
        self.assertIn("Goldexample", blocked)
        self.assertIn("Dunexample", blocked)
        self.assertNotIn("Redexample", blocked)
        self.assertNotIn("Silverexample", blocked)
        run = self.run_id(text)
        config = json.loads((self.ledger / "npc_runner.json").read_text(encoding="utf-8"))
        config["gate_waive_classes"] = []
        (self.ledger / "npc_runner.json").write_text(json.dumps(config), encoding="utf-8")
        none = self.invoke(["npc", "run", "--resume", run])
        self.assertEqual(self.code, 1, none + self.err)
        self.assertIn("Class waivers (subject): off", none)
        self.assertIn("Class waivers (integrating): off", none)
        closed = self._blocked(none)
        for name in names:
            self.assertIn(name, closed)
        config["gate_waive_classes"] = ["integrating"]
        (self.ledger / "npc_runner.json").write_text(json.dumps(config), encoding="utf-8")
        only_integrating = self.invoke(["npc", "run", "--resume", run])
        integrating_blocked = self._blocked(only_integrating)
        self.assertNotIn("Silverexample", integrating_blocked)
        self.assertIn("Redexample", integrating_blocked)
        self.assertIn("Class waivers (subject): off", only_integrating)
        self.assertIn("Class waivers (integrating): 1", only_integrating)
        config["gate_waive_classes"] = ["subject"]
        config["income_only_allowlist"] = ["The Greenexample"]
        (self.ledger / "npc_runner.json").write_text(json.dumps(config), encoding="utf-8")
        mixed = self.invoke(["npc", "run", "--resume", run])
        self.assertIn("Allowlist: The Greenexample", mixed)
        self.assertIn("Allowlist count: 1", mixed)
        self.assertIn("Class waivers (subject): 1", mixed)
        self.assertIn("Class waivers (integrating): off", mixed)
        mixed_blocked = self._blocked(mixed)
        self.assertNotIn("Redexample", mixed_blocked)
        self.assertNotIn("Greenexample", mixed_blocked)
        self.assertIn("Silverexample", mixed_blocked)
        self.assertIn("NOT CLEARED TO POST", mixed)
        self.assertFalse(self._cleared_line(mixed))

    def test_unknown_waiver_class_is_rejected(self) -> None:
        script = self.script("ok.py", "raise SystemExit(0)\n")
        self.write_config(
            [stage("ok", argv=[PY, str(script)], cwd=str(self.scripts))],
            gate_waive_classes=["vassal"],
        )
        self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 2)
        self.assertIn("subject or integrating", self.err)

    def _special_sheet(self, *names: str) -> None:
        traits = []
        personalities = ["nation,personality,cycle_rolled,seed"]
        armies = [",".join(npc_relations.ARMY_COLUMNS)]
        tech = ["nation,arms,sail,crown,craft,lore,focus"]
        for name in names:
            personalities.append(f"{name},expansionist,1,11")
            tech.append(f"{name},1,1,1,1,1,arms")
            traits.append(f"## Expansionists\n### {name}")
            for index in range(7):
                traits.append(f"- Trait{index}: each turn, does one thing")
            traits.append("- Weakness — Thin: the first thing falls short")
            cells = []
            for column in npc_relations.ARMY_COLUMNS:
                if column == "nation":
                    cells.append(name)
                elif column == "tier":
                    cells.append("NPC")
                elif column == "army_size":
                    cells.append("Small")
                elif column == "fleet_size":
                    cells.append("None")
                elif column == "coastal":
                    cells.append("no")
                elif column == "location":
                    cells.append("Capital")
                else:
                    cells.append("0")
            armies.append(",".join(cells))
        (self.ledger / "npc_personality.csv").write_text("\n".join(personalities) + "\n", encoding="utf-8")
        (self.ledger / "special-npc-traits-GM-ONLY.md").write_text("\n".join(traits) + "\n", encoding="utf-8")
        (self.ledger / "starting_armies.csv").write_text("\n".join(armies) + "\n", encoding="utf-8")
        (self.ledger / "npc_tech.csv").write_text("\n".join(tech) + "\n", encoding="utf-8")
        (self.ledger / "specials_growth.csv").write_text(
            "nation,cycle,type,provinces,levels_before,levels_after,note\n",
            encoding="utf-8",
        )

    def test_growth_stage_confirms_a_due_pass_live_and_provisional_when_dry(self) -> None:
        self._map(["Redexample", "Blueexample"])
        self._special_sheet("Redexample", "Blueexample")
        script = self.script(
            "grow.py",
            "import json, sys\n"
            "print(json.dumps({'growth': ['Redexample']}))\n",
        )
        self.write_config(
            [
                stage(
                    "specials_growth",
                    argv=[PY, str(script)],
                    dry_argv=[PY, str(script)],
                    cwd=str(self.scripts),
                    writes=[str(self.ledger / "specials_growth.csv")],
                )
            ]
        )
        live = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1, live + self.err)
        self.assertNotIn("Redexample: growth pass due", live)
        self.assertIn("Blueexample: growth pass due", live)
        self.assertIn("Growth passes applied by this run: Redexample", live)
        self.assertTrue(self._cleared_line(live) is False)
        named = self.script("allgrow.py", "print('growth pass for the cycle')\n")
        self.write_config(
            [
                stage(
                    "specials_growth",
                    argv=[PY, str(named)],
                    dry_argv=[PY, str(named)],
                    cwd=str(self.scripts),
                    writes=[str(self.ledger / "specials_growth.csv")],
                )
            ]
        )
        self._special_sheet("Redexample")
        cleared = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, cleared + self.err)
        self.assertTrue(self._cleared_line(cleared))
        self.assertNotIn("growth pass due", cleared)
        self.assertIn("Growth passes applied by this run: Redexample", cleared)
        dry = self.invoke(["--dry-run", "npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Autumn"])
        self.assertEqual(self.code, 0, dry + self.err)
        self.assertIn("PROVISIONAL (dry run):", dry)
        self.assertIn("Only a live run can clear.", dry)
        self.assertIn("dry-run finished", dry)
        self.assertIn("Growth passes planned by this run: Redexample", dry)
        self.assertNotIn("growth pass due", dry)
        self.assertFalse(self._cleared_line(dry))
        self.assertNotIn("CLEARED TO POST", dry)

    def test_gate_traits_path_falls_back_to_the_main_ledger(self) -> None:
        self.quiet_gates()
        specials = self.tmp / "specials"
        specials.mkdir()
        for name in ("specials_growth.csv", "starting_armies.csv", "npc_tech.csv", "npc_personality.csv"):
            (self.ledger / name).rename(specials / name)
        traits = self.ledger / "special-npc-traits-GM-ONLY.md"
        script = self.script("ok.py", "raise SystemExit(0)\n")
        self.write_config(
            [stage("ok", argv=[PY, str(script)], cwd=str(self.scripts))],
            specials_ledger_dir=str(specials),
        )
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 0, text + self.err)
        self.assertIn(f"Traits: {traits.resolve()}", text)
        self.assertNotIn("missing file: special-npc-traits-GM-ONLY.md", text)
        pointed = self.tmp / "traits.md"
        pointed.write_text(traits.read_text(encoding="utf-8"), encoding="utf-8")
        os.environ["NB_SPECIALS_TRAITS_PATH"] = str(pointed)
        from_env = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertIn(f"Traits: {pointed.resolve()}", from_env)
        self.assertNotIn(f"Traits: {traits.resolve()}", from_env)

    def test_dry_run_class_waivers_read_the_specials_ledger_not_stage_output(self) -> None:
        import npc_ledger

        names = ["Redexample", "Silverexample", "Greenexample"]
        self._map(names)
        fields = list(npc_ledger.ECONOMY_FIELDS)
        rows = [",".join(fields)]
        for name in names:
            cells = ["0"] * len(fields)
            cells[0] = name
            cells[1] = "NPC"
            cells[2] = "2"
            cells[3] = "4"
            rows.append(",".join(cells))
        (self.ledger / "economy_state.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        self.quiet_gates()
        specials = self.tmp / "specials"
        specials.mkdir()
        (specials / "name_aliases.csv").write_text(
            "alias,nation_name\nRed Crown,Redexample\n",
            encoding="utf-8",
        )
        header = (
            "subject,overlord,tier,origin_class,since_cycle,cycles_served,support_pts,leniency_pts,"
            "overlord_threat,discontent,basis,last_roll,last_outcome,last_cycle_rolled,notes"
        )
        blank = "march,oath,2,1,0,0,0,0,border,1,hold,5,sample"
        vassal = specials / "vassal_loyalty.csv"
        unions = specials / "unions.csv"
        vassal.write_text(
            header + "\n" + f"Red Crown,Greenexample,{blank}\n" + f"The Silverexample,Greenexample,{blank}\n",
            encoding="utf-8",
        )
        unions.write_text(
            "senior,junior,type,cycle_formed,cycles_left,status\n"
            "Greenexample,Silverexample,annex,4,1,integrating\n"
            "Greenexample,Redexample,annex,4,1,annexed\n"
            "Greenexample,Greenexample,annex,4,0,complete\n",
            encoding="utf-8",
        )
        script = self.script("list.py", "print('subjects 0')\nprint('integrating 0')\n")
        self.write_config(
            [
                stage(
                    "vassal_loyalty",
                    argv=[PY, str(script)],
                    dry_argv=[PY, str(script)],
                    cwd=str(self.scripts),
                )
            ],
            specials_ledger_dir=str(specials),
        )
        text = self.invoke(["--dry-run", "npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertIn("PROVISIONAL (dry run):", text)
        self.assertIn(f"vassal_loyalty.csv: {vassal.resolve()}", text)
        self.assertIn(f"unions.csv: {unions.resolve()}", text)
        self.assertIn(f"Subject rows in {vassal.resolve()}: 2", text)
        self.assertIn(f"Subject rows in {unions.resolve()}: 2", text)
        self.assertIn(f"Integrating rows in {vassal.resolve()}: status column not in this file", text)
        self.assertIn(f"Integrating rows in {unions.resolve()}: 2 (integrating or annexed)", text)
        economy = (self.ledger / "economy_state.csv").resolve()
        self.assertIn(f"Integrating rows in {economy}: status column not in this file", text)
        self.assertIn("Class waivers (subject): 2", text)
        self.assertIn("Class waivers (integrating): 2", text)
        self.assertNotIn("Class waivers (subject): 0", text)
        self.assertNotIn("Class waivers (integrating): 0", text)
        blocked = self._blocked(text)
        self.assertIn("Greenexample", blocked)
        self.assertNotIn("Redexample", blocked)
        self.assertNotIn("Silverexample", blocked)
        vassal.unlink()
        unions.unlink()
        missed = self.invoke(["--dry-run", "npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertIn("WARNING: vassal_loyalty.csv was not found", missed)
        self.assertIn("WARNING: unions.csv was not found", missed)
        self.assertIn("The class waiver is inactive for this file.", missed)
        self.assertIn(str(self.ledger.resolve()), missed)
        self.assertIn(str(specials.resolve()), missed)
        self.assertIn("Class waivers (subject): inactive", missed)
        self.assertIn("Class waivers (integrating): inactive", missed)
        self.assertNotIn("Class waivers (subject): 0", missed)
        self.assertNotIn("Class waivers (integrating): 0", missed)
        closed = self._blocked(missed)
        for name in names:
            self.assertIn(name, closed)

    def test_gate_reports_traits_and_weakness_apart(self) -> None:
        self._map(["Redexample", "Blueexample"])
        self.quiet_gates()
        personalities = ["nation,personality,cycle_rolled,seed"]
        armies = [",".join(npc_relations.ARMY_COLUMNS)]
        tech = ["nation,arms,sail,crown,craft,lore,focus"]
        growth = ["nation,cycle,type,provinces,levels_before,levels_after,note"]
        traits = ["## Expansionists"]
        red = [f"- Trait{index}: each turn, does one thing" for index in range(7)]
        red.extend(
            [
                "Weakness: Thin ice on the first levy",
                "- Signature: Ada",
                "- Notes: drafted early",
            ]
        )
        blue = [f"- Trait{index}: each turn, does one thing" for index in range(8)]
        blue.append("- Notes: not a trait")
        for name, bullets in (("Redexample", red), ("Blueexample", blue)):
            personalities.append(f"{name},expansionist,1,11")
            tech.append(f"{name},1,1,1,1,1,arms")
            growth.append(f"{name},6,expansionist,2,1,2,held")
            traits.append(f"### {name}")
            traits.extend(bullets)
            cells = []
            for column in npc_relations.ARMY_COLUMNS:
                if column == "nation":
                    cells.append(name)
                elif column == "tier":
                    cells.append("NPC")
                elif column == "army_size":
                    cells.append("Small")
                elif column == "fleet_size":
                    cells.append("None")
                elif column == "coastal":
                    cells.append("no")
                elif column == "location":
                    cells.append("Capital")
                else:
                    cells.append("0")
            armies.append(",".join(cells))
        (self.ledger / "npc_personality.csv").write_text("\n".join(personalities) + "\n", encoding="utf-8")
        (self.ledger / "special-npc-traits-GM-ONLY.md").write_text("\n".join(traits) + "\n", encoding="utf-8")
        (self.ledger / "starting_armies.csv").write_text("\n".join(armies) + "\n", encoding="utf-8")
        (self.ledger / "npc_tech.csv").write_text("\n".join(tech) + "\n", encoding="utf-8")
        (self.ledger / "specials_growth.csv").write_text("\n".join(growth) + "\n", encoding="utf-8")
        script = self.script("ok.py", "raise SystemExit(0)\n")
        self.write_config([stage("ok", argv=[PY, str(script)], cwd=str(self.scripts))])
        text = self.invoke(["npc", "run", "--mode", "settlement", "--cycle", "6", "--season", "Winter"])
        self.assertEqual(self.code, 1, text + self.err)
        report = (self.ledger / "runs" / self.run_id(text) / "logs" / "gates-specials.txt").read_text(encoding="utf-8")
        self.assertIn("traits 7/7, weakness 1/1", report)
        self.assertIn("traits 8/7, weakness 0/1", report)
        self.assertIn("Blueexample: traits 8/7, weakness 0/1", text)
        self.assertNotIn("Redexample: traits", text)
        self.assertNotIn("trait count", text)
        self.assertNotIn("weakness count", text)


if __name__ == "__main__":
    unittest.main()
