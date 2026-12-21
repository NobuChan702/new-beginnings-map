#!/usr/bin/env python3
"""NPC state, building import, and experience checks. Fixtures are invented."""

import csv
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(ROOT / "tools"))

import build_queue  # noqa: E402
import name_key  # noqa: E402
import nb  # noqa: E402
import npc_ledger  # noqa: E402
import private_ledger  # noqa: E402
import season_clock  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "npc"
CLOCK = season_clock.load_clock(ROOT / "data" / "season_clock.json")
EMPTY_WORLD = {"nations": []}
NAME_FILES = ("nation_id_map.csv", "claims.csv", "aliases.csv")


def seed_names(ledger: Path, *, with_events: bool = False) -> None:
    for name in NAME_FILES:
        shutil.copy(FIXTURES / name, ledger / name)
    if with_events:
        shutil.copy(FIXTURES / "events.jsonl", ledger / "ledger.jsonl")


class NormalizerTests(unittest.TestCase):
    def test_strips_player_suffix_the_and_annexed(self) -> None:
        self.assertEqual(name_key.normalize_name("Pelmora (Player)"), "pelmora")
        self.assertEqual(name_key.normalize_name("Quelmor (Bran)"), "quelmor")
        self.assertEqual(name_key.normalize_name("The Tarmeld"), "tarmeld")
        self.assertEqual(name_key.normalize_name("Quelmor — ANNEXED"), "quelmor")
        self.assertEqual(name_key.normalize_name("Quelmor - ANNEXED"), "quelmor")
        self.assertEqual(name_key.normalize_name("  The   Pelmora  (Ada) — ANNEXED "), "pelmora")
        self.assertEqual(name_key.normalize_name("PELMORA"), "pelmora")
        self.assertEqual(name_key.cleaned_display("The Pelmora (Ada) — ANNEXED"), "Pelmora")
        self.assertEqual(name_key.normalize_name("North The Hold"), "north the hold")

    def test_alias_resolves_and_unresolved_is_not_a_guess(self) -> None:
        ledger = Path(tempfile.mkdtemp())
        try:
            seed_names(ledger)
            resolver = name_key.load_resolver(ledger, ROOT / "data", world=EMPTY_WORLD)
            annexed = resolver.resolve("Quelmor — ANNEXED")
            self.assertTrue(annexed.resolved)
            self.assertEqual(annexed.nation_id, "703")
            self.assertEqual(annexed.display, "Quelmor")
            alias = resolver.resolve("Quelmor Annex")
            self.assertEqual(alias.nation_id, "703")
            self.assertEqual(alias.via, "alias")
            pelmora = resolver.resolve("The Pelmora (Ada)")
            self.assertEqual((pelmora.nation_id, pelmora.tier), ("701", "NPC"))
            player = resolver.resolve("Vesper Hold (Player)")
            self.assertEqual(player.tier, "minor")
            self.assertEqual(resolver.resolve("701").display, "Pelmora")
            missing = resolver.resolve("Brannoc")
            self.assertFalse(missing.resolved)
            self.assertEqual(missing.via, "unresolved")
            self.assertEqual(missing.nation_id, "")
            self.assertNotEqual(missing.key, "701")
        finally:
            shutil.rmtree(ledger)

    def test_ambiguous_names_are_reported_and_not_chosen(self) -> None:
        resolver = name_key.NameResolver()
        resolver.add_record("1", "Pelmora", tier="NPC", source="nation_id_map")
        resolver.add_record("2", "Other Pelmora", tier="NPC", source="nation_id_map")
        resolver.add_name("Pelmora", "1")
        resolver.add_name("The Pelmora", "2")
        hit = resolver.resolve("Pelmora (Player)")
        self.assertFalse(hit.resolved)
        self.assertEqual(hit.via, "ambiguous")
        self.assertEqual(set(hit.ambiguous), {"1", "2"})
        self.assertEqual(hit.nation_id, "")


class ParserTests(unittest.TestCase):
    def test_economy_accepts_a_bom_and_crlf(self) -> None:
        rows = npc_ledger.parse_economy(FIXTURES / "economy_state_crlf.csv")
        by_name = {name_key.normalize_name(row["nation"]): row for row in rows}
        self.assertEqual(set(by_name), {"pelmora", "tarmeld", "quelmor", "vesper hold", "iskel", "yarveth"})
        self.assertEqual(by_name["quelmor"]["nation"], "Quelmor (Bran)")
        self.assertEqual(by_name["quelmor"]["tier"], "NPC")
        self.assertEqual(by_name["vesper hold"]["tier"], "minor")
        self.assertEqual(by_name["pelmora"]["inc_gold"], 5)
        self.assertEqual(by_name["pelmora"]["net_manpower"], 4)
        self.assertEqual(by_name["tarmeld"]["stock_gold"], 9)

    def test_resources_skip_a_title_row_and_tech_sheet_focus(self) -> None:
        stocks = {name_key.normalize_name(row["nation"]): row["stocks"] for row in npc_ledger.parse_resources(FIXTURES / "resources.csv")}
        self.assertEqual(stocks["pelmora"]["gold"], 40)
        self.assertEqual(stocks["quelmor"]["gold"], 7)
        bare = Path(tempfile.mkdtemp()) / "resources.csv"
        bare.write_text("Nation,Gold,Food,Timber,Iron,Manpower\nPelmora,3,0,0,0,1\n", encoding="utf-8")
        self.assertEqual(npc_ledger.parse_resources(bare)[0]["stocks"]["gold"], 3)
        tech = npc_ledger.parse_tech(FIXTURES / "tech_sheet.csv")
        pelmora = tech[0]
        self.assertEqual(pelmora["focus"], "lore")
        self.assertIsNone(pelmora["banks"])
        self.assertEqual(pelmora["levels"]["arms"], 2)
        self.assertEqual(tech[1]["focus"], "")
        muse = {name_key.normalize_name(row["nation"]): row for row in npc_ledger.parse_tech(FIXTURES / "npc_tech.csv")}
        self.assertEqual(muse["pelmora"]["banks"]["craft"], 1.5)
        self.assertEqual(muse["pelmora"]["banks"]["sail"], 0.25)
        self.assertEqual(muse["tarmeld"]["focus"], "")
        self.assertEqual(muse["quelmor"]["personality"], "bold")

    def test_buildings_rejoin_commas_skip_blanks_and_name_the_order(self) -> None:
        rows = npc_ledger.parse_buildings(FIXTURES / "buildings.csv", CLOCK)
        self.assertEqual(len(rows), 13)
        university = next(row for row in rows if row["building"] == "University")
        self.assertIn("7 Dec 2026", university["status"])
        self.assertIn("Spring 1105", university["status"])
        self.assertEqual(university["order"], (6, "Autumn"))
        self.assertEqual(university["order_source"], "date")
        self.assertEqual(university["stated"]["season"], "Spring")
        self.assertEqual(university["stated"]["year"], 1105)
        self.assertEqual(university["cycle_built"], 5)
        farm = next(row for row in rows if row["building"] == "Farm" and row["nation"].startswith("The"))
        self.assertEqual(farm["order"], (6, "Autumn"))
        self.assertEqual(farm["province"], "12")
        port = next(row for row in rows if row["building"] == "Port")
        self.assertEqual(port["province"], "1675-1642")
        self.assertEqual(port["sector_id"], "4102-B")
        self.assertIn("sector 4102-B", port["location"])
        self.assertIn("province 1675-1642", port["location"])
        blank_place = next(row for row in rows if row["building"] == "Farm" and row["nation"] == "Quelmor")
        self.assertEqual(blank_place["location"], "unspecified")
        guildhall = next(row for row in rows if row["building"] == "Guildhall")
        self.assertEqual(guildhall["order"], (5, "Winter"))
        self.assertEqual(guildhall["order_source"], "settlement")
        voids = [row for row in rows if row["status_kind"] == "void"]
        self.assertEqual(len(voids), 2)
        self.assertTrue(any("cancelled, see note" in row["status"] for row in voids))
        dated = season_clock.describe(season_clock.parse_when("2026-12-07", CLOCK), CLOCK)
        self.assertEqual((dated["cycle"], dated["season"], dated["year"]), (6, "Autumn", 1105))

    def test_a_makeup_label_without_a_date_is_not_an_order_cycle(self) -> None:
        folder = Path(tempfile.mkdtemp())
        path = folder / "buildings.csv"
        path.write_text(
            "nation,province,sector_id,building,cycle_built,status\n"
            "Pelmora,1,4101-A,Farm,5,building (C5 makeup step)\n",
            encoding="utf-8",
        )
        try:
            row = npc_ledger.parse_buildings(path, CLOCK)[0]
        finally:
            shutil.rmtree(folder)
        self.assertIsNone(row["order"])
        self.assertEqual(row["makeup_cycle"], 5)

    def test_cycle_built_outside_the_recorded_range_is_refused(self) -> None:
        folder = Path(tempfile.mkdtemp())
        path = folder / "buildings.csv"
        path.write_text(
            "nation,province,sector_id,building,cycle_built,status\n"
            "Pelmora,1,1-A,Farm,7,active\n",
            encoding="utf-8",
        )
        try:
            row = npc_ledger.parse_buildings(path, CLOCK)[0]
            self.assertEqual(row["cycle_built"], 7)
            path.write_text(
                "nation,province,sector_id,building,cycle_built,status\n"
                "Pelmora,1,1-A,Farm,100,active\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as ctx:
                npc_ledger.parse_buildings(path, CLOCK)
        finally:
            shutil.rmtree(folder)
        self.assertIn("outside 0 to 99", str(ctx.exception))

    def test_cycle_built_follows_cycles_csv(self) -> None:
        folder = Path(tempfile.mkdtemp())
        books = folder / "private-ledger"
        books.mkdir()
        state = folder / "reconciliation" / "state"
        state.mkdir(parents=True)
        (state / "cycles.csv").write_text(
            "cycle,in_game_year,real_start,real_end\n"
            "1,1100,2026-10-28,2026-11-04\n"
            "8,1107,2026-12-16,2026-12-23\n",
            encoding="utf-8",
        )
        path = books / "buildings-current.csv"
        path.write_text(
            "nation,province,sector_id,building,cycle_built,status\n"
            "Pelmora,1,1-A,Farm,8,active\n",
            encoding="utf-8",
        )
        try:
            row = npc_ledger.parse_buildings(path, CLOCK)[0]
            self.assertEqual(row["cycle_built"], 8)
            path.write_text(
                "nation,province,sector_id,building,cycle_built,status\n"
                "Pelmora,1,1-A,Farm,9,active\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as ctx:
                npc_ledger.parse_buildings(path, CLOCK)
        finally:
            shutil.rmtree(folder)
        self.assertIn("outside 0 to 8", str(ctx.exception))

    def test_wars_split_parties_and_experience_skips_the_banner(self) -> None:
        wars, warnings = npc_ledger.parse_wars(FIXTURES / "wars.csv", CLOCK)
        reed = wars[0]
        self.assertEqual(reed["attackers"], ["The Pelmora", "Tarmeld", "Brannoc"])
        self.assertEqual(reed["defenders"], ["Quelmor", "Vesper Hold"])
        self.assertEqual(reed["started_cycle"], 5)
        self.assertEqual(reed["score"], 0.35)
        self.assertEqual(reed["status_kind"], "ongoing")
        closed = next(war for war in wars if war["name"] == "The Closed War")
        self.assertEqual(closed["ended_cycle"], 5)
        self.assertTrue(npc_ledger.war_in_cycle(closed, 5))
        old = next(war for war in wars if war["name"] == "The Old War")
        self.assertFalse(npc_ledger.war_in_cycle(old, 5))
        talk = next(war for war in wars if war["name"] == "The Talk")
        self.assertTrue(npc_ledger.war_in_cycle(talk, 5))
        self.assertTrue(any("1100" in warning and "cycle 1" in warning for warning in warnings))
        rows = npc_ledger.parse_experience(FIXTURES / "experience.csv")
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0]["xp"], 12.5)
        self.assertEqual(rows[1]["xp"], 4.0)
        self.assertEqual(rows[3]["general_xp"], 2.5)
        self.assertEqual(rows[3]["nation"], "Tarmeld")
        self.assertTrue(rows[0]["notes"].startswith("C5 Autumn"))


class ImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        seed_names(self.tmp)
        self.env = os.environ.get("NB_LEDGER_DIR")
        os.environ["NB_LEDGER_DIR"] = str(self.tmp)

    def tearDown(self) -> None:
        if self.env is None:
            os.environ.pop("NB_LEDGER_DIR", None)
        else:
            os.environ["NB_LEDGER_DIR"] = self.env
        shutil.rmtree(self.tmp)

    def test_import_flags_impossible_completions_and_is_idempotent(self) -> None:
        text = npc_ledger.import_buildings(
            self.tmp,
            ROOT / "data",
            FIXTURES / "buildings.csv",
            world=EMPTY_WORLD,
        )
        self.assertIn("Imported 11.", text)
        self.assertIn("Skipped VOID 2.", text)
        self.assertIn("Flagged 3.", text)
        self.assertIn("cancelled, see note", text)
        flagged = text.split("Flagged (sheet completion left as written):")[1].split("Assumed season:")[0]
        self.assertIn("earlier than the order", flagged)
        self.assertIn("University", flagged)
        self.assertIn("C5 makeup step", flagged)
        fort = next(line for line in flagged.splitlines() if "\tFort\t" in line)
        self.assertNotIn("earlier than the order", fort)
        self.assertIn("heavy", fort)
        shop = next(line for line in flagged.splitlines() if "Print Shop" in line)
        self.assertIn("standard", shop)
        self.assertIn("Winter", shop)
        self.assertNotIn("\tFarm\t", flagged)
        self.assertIn("cycle_built 0", text)
        path = self.tmp / "builds.jsonl"
        raw = path.read_text(encoding="utf-8")
        rows = private_ledger.read_jsonl(path)
        orders = [row for row in rows if row["kind"] == "order"]
        university = next(row for row in orders if row["item"] == "University")
        self.assertEqual((university["cycle"], university["season"]), (6, "Autumn"))
        self.assertIn("completes end of Spring 1105", university["note"])
        self.assertNotIn("finish", university)
        self.assertTrue(str(university["source"]).startswith("buildings:"))
        self.assertEqual(university["date"], "2026-12-07")
        mine = next(row for row in orders if row["item"] == "Mine")
        self.assertTrue(any(row["kind"] == "complete" and row["id"] == mine["id"] for row in rows))
        guildhall = next(row for row in orders if row["item"] == "Guildhall")
        self.assertEqual((guildhall["cycle"], guildhall["season"]), (5, "Winter"))
        again = npc_ledger.import_buildings(
            self.tmp,
            ROOT / "data",
            FIXTURES / "buildings.csv",
            world=EMPTY_WORLD,
        )
        self.assertIn("Imported 0.", again)
        self.assertIn("Skipped 11 already imported.", again)
        self.assertEqual(path.read_text(encoding="utf-8"), raw)

    def test_dry_run_writes_nothing_and_only_building_skips_active(self) -> None:
        dry = npc_ledger.import_buildings(
            self.tmp,
            ROOT / "data",
            FIXTURES / "buildings.csv",
            dry_run=True,
            world=EMPTY_WORLD,
        )
        self.assertIn("(dry-run: not writing)", dry)
        self.assertFalse((self.tmp / "builds.jsonl").exists())
        text = npc_ledger.import_buildings(
            self.tmp,
            ROOT / "data",
            FIXTURES / "buildings.csv",
            only_status="building",
            world=EMPTY_WORLD,
        )
        self.assertIn("Skipped VOID 2.", text)
        rows = private_ledger.read_jsonl(self.tmp / "builds.jsonl")
        self.assertTrue(rows)
        self.assertTrue(all(row["kind"] == "order" for row in rows))
        self.assertNotIn("Mine", {row["item"] for row in rows})
        self.assertIn("University", {row["item"] for row in rows})

    def test_supersede_lump_appends_a_cancel_and_keeps_the_old_line(self) -> None:
        lump = {
            "id": "b-lump-1",
            "kind": "order",
            "nation": "Pelmora",
            "item": "Farm",
            "qty": 9,
            "location": "lump",
            "cycle": 6,
            "season": "Autumn",
            "note": "lump",
            "source": "npc-lump",
        }
        private_ledger.append_jsonl(self.tmp / "builds.jsonl", lump)
        before = (self.tmp / "builds.jsonl").read_text(encoding="utf-8")
        text = npc_ledger.import_buildings(
            self.tmp,
            ROOT / "data",
            FIXTURES / "buildings.csv",
            supersede_lump="npc-lump",
            nation="The Pelmora",
            world=EMPTY_WORLD,
        )
        self.assertIn("b-lump-1\tcancel", text)
        after = (self.tmp / "builds.jsonl").read_text(encoding="utf-8")
        self.assertTrue(after.startswith(before))
        rows = private_ledger.read_jsonl(self.tmp / "builds.jsonl")
        self.assertEqual(rows[0], lump)
        self.assertTrue(any(row["kind"] == "cancel" and row["id"] == "b-lump-1" for row in rows))
        self.assertNotIn("University", {row.get("item") for row in rows})
        second = npc_ledger.import_buildings(
            self.tmp,
            ROOT / "data",
            FIXTURES / "buildings.csv",
            supersede_lump="npc-lump",
            nation="Pelmora",
            world=EMPTY_WORLD,
        )
        self.assertIn("Imported 0.", second)
        self.assertIn("No rows imported, so lump orders were left open.", second)

    def test_a_makeup_row_without_a_date_is_not_imported(self) -> None:
        path = self.tmp / "one.csv"
        path.write_text(
            "nation,province,sector_id,building,cycle_built,status\n"
            "Pelmora,1,4101-A,Farm,5,building (C5 makeup step)\n",
            encoding="utf-8",
        )
        text = npc_ledger.import_buildings(self.tmp, ROOT / "data", path, world=EMPTY_WORLD)
        self.assertIn("Not imported:", text)
        self.assertIn("no date", text)
        self.assertIn("Imported 0.", text)
        self.assertFalse((self.tmp / "builds.jsonl").exists())


class StateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        seed_names(self.tmp, with_events=True)
        self.env = os.environ.get("NB_LEDGER_DIR")
        os.environ["NB_LEDGER_DIR"] = str(self.tmp)

    def tearDown(self) -> None:
        if self.env is None:
            os.environ.pop("NB_LEDGER_DIR", None)
        else:
            os.environ["NB_LEDGER_DIR"] = self.env
        shutil.rmtree(self.tmp)

    def report(self, cycle: int, season: str, **kwargs):
        return npc_ledger.build_npc_report(
            self.tmp,
            ROOT / "data",
            cycle,
            season,
            resources=FIXTURES / "resources.csv",
            tech=FIXTURES / "npc_tech.csv",
            economy=FIXTURES / "economy_state.csv",
            buildings=FIXTURES / "buildings.csv",
            wars=FIXTURES / "wars.csv",
            world=EMPTY_WORLD,
            **kwargs,
        )

    def test_cycle_5_lists_idle_npcs_and_prefers_live_stocks(self) -> None:
        report = self.report(5, "Autumn")
        by_name = {row["name"]: row for row in report["nations"]}
        self.assertEqual(set(by_name), {"Iskel", "Pelmora", "Quelmor", "Tarmeld", "Yarveth"})
        pelmora = by_name["Pelmora"]
        self.assertEqual(pelmora["stocks"]["gold"], 40)
        self.assertEqual(pelmora["stocks_source"], "resources")
        self.assertFalse(pelmora["stale"])
        self.assertTrue(pelmora["builds"])
        self.assertFalse(pelmora["empty"])
        self.assertEqual(pelmora["income"]["gold"], 5)
        self.assertEqual(pelmora["tech"]["levels"]["lore"], 4)
        self.assertEqual(pelmora["tech"]["focus"], "lore")
        self.assertEqual(pelmora["tech"]["banks"]["sail"], 0.25)
        tarmeld = by_name["Tarmeld"]
        self.assertTrue(tarmeld["empty"])
        self.assertEqual(tarmeld["stocks"]["gold"], 1)
        self.assertFalse(tarmeld["stale"])
        iskel = by_name["Iskel"]
        self.assertTrue(iskel["stale"])
        self.assertEqual(iskel["stocks"]["gold"], 2)
        self.assertTrue(iskel["empty"])
        self.assertFalse(iskel["income_positive"])
        quelmor = by_name["Quelmor"]
        self.assertTrue(quelmor["spend"])
        self.assertTrue(quelmor["research"])
        self.assertFalse(quelmor["builds"])
        self.assertEqual(quelmor["stocks"]["gold"], 7)
        self.assertEqual(report["summary"]["income_only"], ["Tarmeld", "Yarveth"])
        unresolved = {row["name"] for row in report["unresolved"]}
        self.assertIn("Brannoc", unresolved)
        text = npc_ledger.format_npc_state(report)
        self.assertIn("by nb.py npc state.", text)
        self.assertIn("State of play", text)
        self.assertIn("Due this season:", text)
        self.assertIn("Pending:", text)
        self.assertIn("Still open, finish season already passed:", text)
        self.assertIn(npc_ledger.EMPTY_ACTIVITY, text)
        iskel_text = text.split("\nIskel\n", 1)[1].split("\nPelmora\n", 1)[0]
        pelmora_text = text.split("\nPelmora\n", 1)[1].split("\nQuelmor\n", 1)[0]
        quelmor_text = text.split("\nQuelmor\n", 1)[1].split("\nTarmeld\n", 1)[0]
        self.assertIn("STALE source", iskel_text)
        self.assertNotIn("STALE source", pelmora_text)
        self.assertIn("source: Resources export", pelmora_text)
        self.assertIn("DIVERGES from economy_state by gold +30, iron -5, food +1", pelmora_text)
        self.assertNotIn("DIVERGES", iskel_text)
        self.assertIn("This cycle: builds.", pelmora_text)
        self.assertIn("This cycle: spend, research.", quelmor_text)
        self.assertNotIn("\nVesper Hold\n", text)
        summary = npc_ledger.format_npc_summary(report)
        self.assertIn("Income only, no spend / no research / no builds this cycle: 2", summary)
        self.assertIn("Tarmeld", summary)
        self.assertIn("Yarveth", summary)
        self.assertNotIn("Pelmora", summary.split("Income only")[1])
        self.assertNotIn("Stocks:", summary)

    def test_cycle_6_activity_follows_the_date_not_the_stale_label(self) -> None:
        report = self.report(6, "Autumn")
        by_name = {row["name"]: row for row in report["nations"]}
        self.assertTrue(by_name["Quelmor"]["builds"])
        self.assertFalse(by_name["Quelmor"]["spend"])
        self.assertTrue(by_name["Tarmeld"]["builds"])
        self.assertEqual(report["summary"]["income_only"], ["Yarveth"])
        pelmora_due = {row["item"] for row in by_name["Pelmora"]["due"]}
        self.assertIn("Farm", pelmora_due)
        self.assertIn("Print Shop", pelmora_due)
        self.assertNotIn("Scriptorium", pelmora_due)
        tarmeld_due = {row["item"] for row in by_name["Tarmeld"]["due"]}
        self.assertNotIn("Port", tarmeld_due)
        self.assertTrue(any(item["building"] == "Port" for item in by_name["Tarmeld"]["building"]))
        ongoing = {war["name"] for war in by_name["Pelmora"]["wars"]}
        self.assertIn("The Reed War", ongoing)
        self.assertIn("The Bad Clock", ongoing)
        self.assertNotIn("The Talk", ongoing)
        self.assertTrue(any("1100" in warning for warning in report["warnings"]))

    def test_all_includes_a_player_without_calling_them_an_idle_npc(self) -> None:
        report = self.report(5, "Autumn", all_nations=True)
        names = {row["name"] for row in report["nations"]}
        self.assertIn("Vesper Hold", names)
        self.assertNotIn("Vesper Hold", report["summary"]["income_only"])
        self.assertEqual(report["summary"]["classes"]["player"], 1)
        one = self.report(5, "Autumn", nation="702")
        self.assertEqual([row["name"] for row in one["nations"]], ["Tarmeld"])
        self.assertIn(npc_ledger.EMPTY_ACTIVITY, npc_ledger.format_npc_state(one))

    def test_summary_lists_every_map_and_economy_nation(self) -> None:
        (self.tmp / "nation_id_map.csv").write_text(
            "nation_name,nation_id,sheet_id,capital_province,tier,provinces\n"
            "Pelmora,701,S701,1,NPC,1\n"
            "Vesper Hold,704,S704,1,minor,1\n"
            "Dunmere,708,S708,1,,1\n"
            "Oddling,709,S709,1,vassal,1\n",
            encoding="utf-8",
        )
        fields = npc_ledger.ECONOMY_FIELDS
        rows = [("Pelmora", "NPC"), ("Brannoc", "NPC"), ("Iskel", "major")]
        body = [",".join(fields)]
        for nation, tier in rows:
            body.append(",".join([nation, tier] + ["0"] * (len(fields) - 2)))
        economy = self.tmp / "economy_state.csv"
        economy.write_text("\n".join(body) + "\n", encoding="utf-8")
        report = npc_ledger.build_npc_report(
            self.tmp,
            ROOT / "data",
            5,
            "Autumn",
            economy=economy,
            world=EMPTY_WORLD,
        )
        classes = report["summary"]["by_class"]
        self.assertEqual(classes["npc"], ["Brannoc", "Pelmora"])
        self.assertEqual(classes["player"], ["Iskel", "Vesper Hold"])
        self.assertEqual(classes["unclassified"], ["Dunmere", "Oddling"])
        self.assertEqual(report["summary"]["classes"], {"npc": 2, "player": 2, "unclassified": 2})
        text = npc_ledger.format_npc_summary(report)
        self.assertIn("NPC nations: 2", text)
        self.assertIn("Player nations: 2", text)
        self.assertIn("Unclassified: 2", text)
        self.assertIn("Unclassified:\nDunmere\nOddling", text)
        self.assertNotIn("\nVesper Hold\n", text)
        self.assertNotIn("\nBrannoc\n", "\n" + text)
        self.assertIn("Control npc: 0", text)
        self.assertIn("Fell back to tier: 6", text)
        self.assertIn("Named in player_nations: 0", text)


class GovernanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        seed_names(self.tmp, with_events=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def _write_control(self, controls: dict[str, str]) -> None:
        lines = (FIXTURES / "nation_id_map.csv").read_text(encoding="utf-8").splitlines()
        body = [lines[0] + ",control"]
        for line in lines[1:]:
            if not line.strip():
                continue
            name = line.split(",")[0]
            body.append(line + "," + controls.get(name, ""))
        (self.tmp / "nation_id_map.csv").write_text("\n".join(body) + "\n", encoding="utf-8")

    def report(self, **kwargs):
        params = {
            "resources": FIXTURES / "resources.csv",
            "tech": FIXTURES / "npc_tech.csv",
            "economy": FIXTURES / "economy_state.csv",
            "buildings": FIXTURES / "buildings.csv",
            "wars": FIXTURES / "wars.csv",
            "world": EMPTY_WORLD,
        }
        params.update(kwargs)
        return npc_ledger.build_npc_report(self.tmp, ROOT / "data", 5, "Autumn", **params)

    def test_control_overrides_tier_for_the_summary_and_the_idle_list(self) -> None:
        self._write_control({"Yarveth": "player", "Vesper Hold": "NPC"})
        report = self.report()
        classes = report["summary"]["by_class"]
        self.assertIn("Yarveth", classes["player"])
        self.assertNotIn("Yarveth", classes["npc"])
        self.assertIn("Vesper Hold", classes["npc"])
        self.assertNotIn("Vesper Hold", classes["player"])
        self.assertNotIn("Yarveth", report["summary"]["income_only"])
        self.assertIn("Vesper Hold", report["summary"]["income_only"])
        self.assertIn("Tarmeld", report["summary"]["income_only"])
        self.assertEqual(report["summary"]["control_player"], 1)
        self.assertEqual(report["summary"]["control_npc"], 1)
        self.assertEqual(report["summary"]["tier_fallback"], 4)
        text = npc_ledger.format_npc_summary(report)
        self.assertIn("Control npc: 1", text)
        self.assertIn("Control player: 1", text)
        self.assertIn("Fell back to tier: 4", text)

    def test_player_nations_is_exact_after_alias_resolution_and_wins(self) -> None:
        self._write_control({"Yarveth": "npc"})
        (self.tmp / "npc_runner.json").write_text(json.dumps({"player_nations": ["Yarv"]}), encoding="utf-8")
        near = self.report()
        self.assertIn("Yarveth", near["summary"]["by_class"]["npc"])
        self.assertEqual(near["summary"]["player_nations_named"], 0)
        self.assertIn("Yarveth", near["summary"]["income_only"])
        (self.tmp / "npc_runner.json").write_text(json.dumps({"player_nations": ["Yarveth"]}), encoding="utf-8")
        exact = self.report()
        self.assertIn("Yarveth", exact["summary"]["by_class"]["player"])
        self.assertNotIn("Yarveth", exact["summary"]["income_only"])
        self.assertEqual(exact["summary"]["player_nations_named"], 1)
        (self.tmp / "name_aliases.csv").write_text(
            "alias,nation_name\nReed of Yarveth,Yarveth\n",
            encoding="utf-8",
        )
        (self.tmp / "npc_runner.json").write_text(
            json.dumps({"player_nations": ["The Reed of Yarveth (Ada)"]}),
            encoding="utf-8",
        )
        aliased = self.report()
        self.assertIn("Yarveth", aliased["summary"]["by_class"]["player"])
        self.assertEqual(aliased["summary"]["player_nations_unresolved"], [])
        (self.tmp / "npc_runner.json").write_text(
            json.dumps({"player_nations": ["Not A Nation"]}),
            encoding="utf-8",
        )
        missed = self.report()
        self.assertEqual(missed["summary"]["player_nations_unresolved"], ["Not A Nation"])
        self.assertIn("Yarveth", missed["summary"]["by_class"]["npc"])
        self.assertIn("player_nations not resolved:\nNot A Nation", npc_ledger.format_npc_summary(missed))

    def test_a_name_alias_is_the_same_nation_in_npc_state(self) -> None:
        (self.tmp / "name_aliases.csv").write_text("alias,nation_name\nReed Crown,Pelmora\n", encoding="utf-8")
        fields = list(npc_ledger.ECONOMY_FIELDS)
        row = ["Reed Crown", "NPC"] + ["1"] * (len(fields) - 2)
        economy = self.tmp / "economy.csv"
        economy.write_text(",".join(fields) + "\n" + ",".join(row) + "\n", encoding="utf-8")
        report = self.report(economy=economy, resources=None, tech=None, buildings=None, wars=None)
        self.assertNotIn("Reed Crown", {item["name"] for item in report["unresolved"]})
        names = {item["name"] for item in report["nations"]}
        self.assertIn("Pelmora", names)
        self.assertNotIn("Reed Crown", names)

    def test_a_bad_control_value_names_the_line(self) -> None:
        (self.tmp / "nation_id_map.csv").write_text(
            "nation_name,nation_id,sheet_id,capital_province,tier,provinces,control\n"
            "Pelmora,701,S701,1,NPC,1,mayor\n",
            encoding="utf-8",
        )
        with self.assertRaises(ValueError) as ctx:
            name_key.load_resolver(self.tmp, ROOT / "data", world=EMPTY_WORLD)
        self.assertIn("nation_id_map.csv:2", str(ctx.exception))
        self.assertIn("control", str(ctx.exception))


class ExperienceTests(unittest.TestCase):
    def test_owed_entries_training_fleet_and_later_duplicates(self) -> None:
        ledger = Path(tempfile.mkdtemp())
        try:
            seed_names(ledger)
            report = npc_ledger.check_experience(
                ledger,
                ROOT / "data",
                FIXTURES / "experience.csv",
                FIXTURES / "wars.csv",
                5,
                "Autumn",
                world=EMPTY_WORLD,
            )
        finally:
            shutil.rmtree(ledger)
        self.assertFalse(report["computes_xp"])
        self.assertTrue(report["checks_entries_only"])
        self.assertIn("Does not compute XP amounts.", report["note"])
        self.assertIn("no fought, won, or decisive", report["note"])
        owed = {row["nation"]: row["reason"] for row in report["owed_battle_xp"]}
        self.assertIn("Home Fleet", owed["Pelmora"])
        self.assertIn("Home Fleet", owed["Quelmor"])
        self.assertIn("no ledger row", owed["Brannoc"])
        self.assertNotIn("Tarmeld", owed)
        self.assertNotIn("Vesper Hold", owed)
        self.assertNotIn("Iskel", owed)
        self.assertEqual(report["training_missing"], ["Iskel", "Vesper Hold"])
        self.assertEqual(report["missing_fleet"], ["Tarmeld"])
        self.assertEqual(report["duplicates"], [
            {"nation": "Tarmeld", "force": "Standing Army", "rows": 2, "kept_xp": 11.0},
        ])
        self.assertIn("The Old War", {war["name"] for war in npc_ledger.parse_wars(FIXTURES / "wars.csv", CLOCK)[0]})
        self.assertNotIn("The Old War", report["wars_checked"])
        self.assertIn("The Reed War", report["wars_checked"])
        self.assertIn("The Closed War", report["wars_checked"])
        text = npc_ledger.format_xp(report)
        self.assertIn("Checks that entries exist. Does not compute XP amounts.", text)
        self.assertIn("The war sheet has no fought, won, or decisive columns.", text)
        self.assertIn("Owed a battle-XP entry:", text)
        self.assertIn("Training accrual missing:", text)
        self.assertIn("War parties with no ledger row:", text)
        self.assertIn("Ledger nations missing a fleet row:", text)
        self.assertIn("Duplicate pairs (later row kept):", text)
        self.assertIn("kept sheet XP 11", text)
        self.assertIn("Brannoc", text)


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.exports = self.tmp / "exports"
        self.exports.mkdir()
        self.ledger = self.tmp / "ledger"
        self.ledger.mkdir()
        seed_names(self.ledger, with_events=True)
        for name in (
            "economy_state.csv",
            "resources.csv",
            "npc_tech.csv",
            "buildings.csv",
            "wars.csv",
            "experience.csv",
        ):
            shutil.copy(FIXTURES / name, self.exports / name)
        shutil.copy(self.exports / "buildings.csv", self.exports / "buildings-current.csv")
        self.env = os.environ.get("NB_LEDGER_DIR")
        os.environ["NB_LEDGER_DIR"] = str(self.ledger)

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

    def test_cli_summary_json_and_conventional_names(self) -> None:
        for name in ("economy_state.csv", "resources.csv", "npc_tech.csv", "wars.csv"):
            shutil.copy(self.exports / name, self.ledger / name)
        shutil.copy(self.exports / "buildings-current.csv", self.ledger / "buildings-current.csv")
        text = self.run_nb(["npc", "state", "--summary", "--cycle", "5", "--season", "Autumn"])
        self.assertIn("Income only, no spend / no research / no builds this cycle: 2", text)
        self.assertIn("NPC nations: 5", text)
        self.assertIn("Player nations: 1", text)
        self.assertIn("Unclassified: 0", text)
        self.assertNotIn("Stocks:", text)
        raw = self.run_nb(["npc", "state", "--summary", "--json", "--cycle", "5", "--season", "Autumn"])
        payload = json.loads(raw)
        self.assertEqual(payload["income_only"], ["Tarmeld", "Yarveth"])
        self.assertEqual(payload["classes"], {"npc": 5, "player": 1, "unclassified": 0})
        self.assertEqual(payload["by_class"]["player"], ["Vesper Hold"])
        explicit = self.run_nb(
            [
                "npc",
                "state",
                "--cycle",
                "5",
                "--season",
                "Autumn",
                "--json",
                "--economy",
                str(self.exports / "economy_state.csv"),
                "--resources",
                str(self.exports / "resources.csv"),
                "--tech",
                str(self.exports / "npc_tech.csv"),
                "--buildings",
                str(self.exports / "buildings.csv"),
                "--wars",
                str(self.exports / "wars.csv"),
            ]
        )
        report = json.loads(explicit)
        pelmora = next(row for row in report["nations"] if row["name"] == "Pelmora")
        self.assertEqual(pelmora["stocks"]["gold"], 40)
        self.assertIn(npc_ledger.EMPTY_ACTIVITY, self.run_nb(["npc", "state", "--nation", "Yarveth", "--cycle", "5", "--season", "Autumn"]))
        dest = self.tmp / "npc-state.md"
        self.run_nb(["npc", "state", "--cycle", "5", "--season", "Autumn", "--out", str(dest)])
        self.assertIn("by nb.py npc state.", dest.read_text(encoding="utf-8"))

    def test_cli_import_and_xp(self) -> None:
        imported = self.run_nb(["builds", "import-buildings", str(self.exports / "buildings.csv"), "--dry-run"])
        self.assertIn("(dry-run: not writing)", imported)
        self.assertFalse((self.ledger / "builds.jsonl").exists())
        self.run_nb(["builds", "import-buildings", str(self.exports / "buildings.csv")])
        listed = self.run_nb(["builds", "list"])
        self.assertIn("University", listed)
        self.assertIn("Cycle 6 Autumn", listed)
        self.assertNotIn("finish_cycle", (self.ledger / "builds.jsonl").read_text(encoding="utf-8"))
        xp = self.run_nb(
            [
                "xp",
                "check",
                "--ledger-csv",
                str(self.exports / "experience.csv"),
                "--wars",
                str(self.exports / "wars.csv"),
                "--cycle",
                "5",
                "--season",
                "Autumn",
                "--json",
            ]
        )
        report = json.loads(xp)
        self.assertFalse(report["computes_xp"])
        self.assertIn("Does not compute XP amounts.", report["note"])
        self.assertIn("Brannoc", {row["nation"] for row in report["owed_battle_xp"]})

    def test_player_state_points_npcs_at_npc_state(self) -> None:
        self.run_nb(
            [
                "builds",
                "add",
                "--nation",
                "Pelmora",
                "--item",
                "Farm",
                "--location",
                "Example Field",
                "--cycle",
                "5",
                "--season",
                "Autumn",
                "--note",
                "FAKE",
                "--source",
                "test",
            ]
        )
        self.run_nb(
            [
                "builds",
                "add",
                "--nation",
                "Redexample",
                "--item",
                "Farm",
                "--location",
                "Example Field",
                "--cycle",
                "5",
                "--season",
                "Autumn",
                "--note",
                "FAKE",
                "--source",
                "test",
            ]
        )
        # Drop the Quelmor ledger lines so both sample nations have no stocks.
        (self.ledger / "ledger.jsonl").unlink()
        text = self.run_nb(["state", "--date", "2026-11-25"])
        pelmora = text.split("\nPelmora\n", 1)[1].split("\n\n", 1)[0]
        redexample = text.split("\nRedexample\n", 1)[1].split("\n\n", 1)[0]
        self.assertIn("Stocks:\nSee `npc state`.", pelmora)
        self.assertNotIn("Stocks:\nNone.", pelmora)
        self.assertIn("Stocks:\nNone.", redexample)

    def test_paths_inside_the_repo_are_refused(self) -> None:
        inside = FIXTURES / "buildings.csv"
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["builds", "import-buildings", str(inside)])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("inside the repo", err.getvalue())
        self.assertFalse((self.ledger / "builds.jsonl").exists())
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(
                    [
                        "npc",
                        "state",
                        "--economy",
                        str(FIXTURES / "economy_state.csv"),
                        "--cycle",
                        "5",
                        "--season",
                        "Autumn",
                    ]
                )
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("inside the repo", err.getvalue())
        link_dir = Path(tempfile.mkdtemp())
        link = link_dir / "buildings.csv"
        link.symlink_to(inside)
        try:
            err = StringIO()
            with redirect_stderr(err):
                with self.assertRaises(SystemExit) as ctx:
                    nb.main(["builds", "import-buildings", str(link)])
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("inside the repo", err.getvalue())
        finally:
            shutil.rmtree(link_dir)
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(
                    [
                        "xp",
                        "check",
                        "--ledger-csv",
                        str(FIXTURES / "experience.csv"),
                        "--wars",
                        str(self.exports / "wars.csv"),
                        "--cycle",
                        "5",
                    ]
                )
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("inside the repo", err.getvalue())
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "state", "--cycle", "5", "--season", "Autumn", "--out", str(ROOT / "state-of-play.md")])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("inside the repo", err.getvalue())
        self.assertFalse((ROOT / "state-of-play.md").exists())


if __name__ == "__main__":
    unittest.main()
