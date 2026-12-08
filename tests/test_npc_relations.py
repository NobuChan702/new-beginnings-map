#!/usr/bin/env python3
"""Subject views and the special-NPC checklist. Fixtures are invented."""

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

import nb  # noqa: E402
import npc_ledger  # noqa: E402
import npc_relations  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "npc"
SHEETS = (
    "vassal_loyalty.csv",
    "unions.csv",
    "coalitions.csv",
    "npc_personality.csv",
    "starting_armies.csv",
    "specials_growth.csv",
    "special-npc-traits-GM-ONLY.md",
    "npc_tech.csv",
    "nation_id_map.csv",
    "claims.csv",
    "aliases.csv",
)


def seed(ledger: Path) -> None:
    for name in SHEETS:
        shutil.copy(FIXTURES / name, ledger / name)


def block(text: str, heading: str) -> str:
    return text.split(f"\n{heading}\n", 1)[1].split("\n\n", 1)[0]


class RuleTests(unittest.TestCase):
    def test_loyalty_union_and_lockout_rules(self) -> None:
        self.assertTrue(npc_relations.loyalty_due(5, 6))
        self.assertFalse(npc_relations.loyalty_due(6, 6))
        self.assertTrue(npc_relations.loyalty_due(None, 6))
        self.assertEqual(npc_relations.union_flag(0, "integrating"), "finishes this cycle")
        self.assertEqual(npc_relations.union_flag(-2, "Integrating"), "overdue")
        self.assertIsNone(npc_relations.union_flag(0, "complete"))
        self.assertIsNone(npc_relations.union_flag(0, "Completed"))
        self.assertIsNone(npc_relations.union_flag(1, "integrating"))
        self.assertEqual(npc_relations.lockout_label(8, 6), "lockout until cycle 8 (in force)")
        self.assertEqual(npc_relations.lockout_label(6, 6), "lockout until cycle 6 (ended)")
        self.assertEqual(npc_relations.lockout_label(None, 6), "no lockout")

    def test_a_note_names_c6_and_not_c16(self) -> None:
        self.assertTrue(npc_relations.note_names_cycle("no backfill C6", 6))
        self.assertTrue(npc_relations.note_names_cycle("cycle 6 held", 6))
        self.assertFalse(npc_relations.note_names_cycle("C16", 6))
        self.assertFalse(npc_relations.note_names_cycle("cycle 16", 6))
        self.assertFalse(npc_relations.note_names_cycle("no backfill", 6))
        self.assertTrue(npc_relations.growth_matches({"cycle": 6, "note": "no backfill"}, 6, True))
        self.assertFalse(npc_relations.growth_matches({"cycle": 5, "note": "C6"}, 6, True))
        self.assertTrue(npc_relations.growth_matches({"cycle": None, "note": "cycle 6"}, 6, True))
        self.assertTrue(npc_relations.growth_matches({"cycle": None, "note": "C6 held"}, 6, False))

    def test_a_weakness_is_separate_from_traits_and_notes_are_not_traits(self) -> None:
        folder = Path(tempfile.mkdtemp())
        path = folder / "traits.md"
        traits = [f"- Trait{index}: each turn, does one thing" for index in range(6)]
        traits.append("- Long Reach: each turn, the weakness of the border shows")
        path.write_text(
            "\n".join(
                [
                    "## Underdogs",
                    "",
                    "### Quelmor",
                    "- Weakness: not a trait",
                    "- Weakness - Real gap: short",
                    "- Signature: Ada",
                    "- Notes: margin",
                    "Signature: also skipped",
                    "",
                    "### Pelmora",
                    *traits,
                    "### Weakness",
                    "- Thin Ice: the first levy arrives short",
                    "### Notes",
                    "- Traitlike: this is a note, not a trait",
                    "",
                    "**Goldexample**",
                    *[f"- Trait{index}: each turn, does one thing" for index in range(8)],
                    "- Notes: ignored",
                    "",
                    "### Dunexample",
                    *[f"- Trait{index}: each turn, does one thing" for index in range(7)],
                    "**Weakness**",
                    "- Short levy: arrives late",
                    "",
                    "### Silverexample",
                    *[f"- Trait{index}: each turn, does one thing" for index in range(7)],
                    "Weakness: Thin ice on the first levy",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        try:
            sections = {row["name"]: row for row in npc_relations.parse_traits(path)}
        finally:
            shutil.rmtree(folder)
        quelmor = sections["Quelmor"]
        self.assertEqual(quelmor["traits"], [])
        self.assertEqual(quelmor["weaknesses"], ["not a trait", "Real gap: short"])
        pelmora = sections["Pelmora"]
        self.assertEqual(len(pelmora["traits"]), 7)
        self.assertEqual(pelmora["traits"][-1]["name"], "Long Reach")
        self.assertEqual(pelmora["weaknesses"], ["Thin Ice: the first levy arrives short"])
        self.assertEqual(len(sections["Goldexample"]["traits"]), 8)
        self.assertEqual(sections["Goldexample"]["weaknesses"], [])
        self.assertEqual(len(sections["Dunexample"]["traits"]), 7)
        self.assertEqual(sections["Dunexample"]["weaknesses"], ["Short levy: arrives late"])
        self.assertEqual(len(sections["Silverexample"]["traits"]), 7)
        self.assertEqual(sections["Silverexample"]["weaknesses"], ["Thin ice on the first levy"])

    def test_union_columns_can_be_reordered_and_notes_can_hold_commas(self) -> None:
        folder = Path(tempfile.mkdtemp())
        path = folder / "unions.csv"
        path.write_text(
            "status,cycles_left,cycle_formed,type,junior,senior\nintegrating,0,4,annex,Tarmeld,Pelmora\n",
            encoding="utf-8",
        )
        vassal = folder / "vassal_loyalty.csv"
        vassal.write_text(
            "subject,overlord,tier,origin_class,since_cycle,cycles_served,support_pts,leniency_pts,"
            "overlord_threat,discontent,basis,last_roll,last_outcome,last_cycle_rolled,notes\n"
            'Tarmeld,Pelmora,march,oath,2,4,3,1,2,5,border,11,hold,5,"oath, kept"\n',
            encoding="utf-8",
        )
        try:
            union = npc_relations.parse_unions(path)[0]
            loyalty = npc_relations.parse_vassals(vassal)[0]
        finally:
            shutil.rmtree(folder)
        self.assertEqual((union["senior"], union["junior"], union["cycles_left"]), ("Pelmora", "Tarmeld", 0))
        self.assertEqual(loyalty["notes"], "oath, kept")


class WaiverTests(unittest.TestCase):
    def test_membership_uses_aliases_the_normaliser_and_main_before_specials(self) -> None:
        import name_key

        folder = Path(tempfile.mkdtemp())
        ledger = folder / "ledger"
        specials = folder / "specials"
        ledger.mkdir()
        specials.mkdir()
        (ledger / "nation_id_map.csv").write_text(
            "nation_name,nation_id,sheet_id,capital_province,tier,provinces\n"
            "Redexample,801,S801,1,NPC,2\n"
            "Silverexample,802,S802,1,NPC,2\n"
            "Greenexample,803,S803,1,NPC,2\n",
            encoding="utf-8",
        )
        (specials / "name_aliases.csv").write_text(
            "alias,nation_name\nRed Crown,Redexample\n",
            encoding="utf-8",
        )
        header = (
            "subject,overlord,tier,origin_class,since_cycle,cycles_served,support_pts,leniency_pts,"
            "overlord_threat,discontent,basis,last_roll,last_outcome,last_cycle_rolled,notes"
        )
        blank = "march,oath,2,1,0,0,0,0,border,1,hold,5,sample"
        (specials / "vassal_loyalty.csv").write_text(
            header + f"\nRed Crown,Greenexample,{blank}\nThe Silverexample,Greenexample,{blank}\n",
            encoding="utf-8",
        )
        (specials / "unions.csv").write_text(
            "senior,junior,type,cycle_formed,cycles_left,status\n"
            "Greenexample,Silverexample,annex,4,1,integrating\n"
            "Greenexample,Dunexample,annex,4,0,complete\n",
            encoding="utf-8",
        )
        try:
            resolver = name_key.load_resolver(ledger, ROOT / "data", world={"nations": []})
            npc_ledger._attach_name_aliases(resolver, ledger, ROOT, specials)
            report = npc_relations.waiver_membership(ledger, resolver, specials, None, [])
            self.assertTrue(npc_relations.membership_contains(report, "subject", "Redexample", resolver))
            self.assertTrue(npc_relations.membership_contains(report, "subject", "Red Crown", resolver))
            self.assertTrue(npc_relations.membership_contains(report, "subject", "Silverexample (Ada)", resolver))
            self.assertTrue(npc_relations.membership_contains(report, "integrating", "Silverexample", resolver))
            self.assertFalse(npc_relations.membership_contains(report, "subject", "Greenexample", resolver))
            self.assertFalse(report["inactive"]["subject"])
            vassal = next(row for row in report["sources"] if row["file"] == "vassal_loyalty.csv")
            self.assertEqual(vassal["path"], str((specials / "vassal_loyalty.csv").resolve()))
            self.assertIs(vassal["status_column"], False)
            self.assertEqual(vassal["subject_rows"], 2)
            union = next(row for row in report["sources"] if row["file"] == "unions.csv")
            self.assertEqual(union["integrating_rows"], 1)
            self.assertEqual(union["subject_rows"], 1)
            (ledger / "vassal_loyalty.csv").write_text(
                header + ",status\n" + f"Greenexample,Silverexample,{blank},integrating\n",
                encoding="utf-8",
            )
            from_main = npc_relations.waiver_membership(ledger, resolver, specials, None, [])
            main_vassal = next(row for row in from_main["sources"] if row["file"] == "vassal_loyalty.csv")
            self.assertEqual(main_vassal["path"], str((ledger / "vassal_loyalty.csv").resolve()))
            self.assertEqual(main_vassal["integrating_rows"], 1)
            self.assertTrue(npc_relations.membership_contains(from_main, "integrating", "Greenexample", resolver))
            self.assertFalse(npc_relations.membership_contains(from_main, "subject", "Redexample", resolver))
            absent = folder / "absent.csv"
            pinned = npc_relations.waiver_membership(
                ledger, resolver, specials, None, [], {"union": absent}
            )
            self.assertTrue(any("absent.csv" in line and "inactive" in line for line in pinned["warnings"]))
            pinned_union = next(row for row in pinned["sources"] if row["kind"] == "union")
            self.assertFalse(pinned_union["found"])
            self.assertFalse(npc_relations.membership_contains(pinned, "integrating", "Silverexample", resolver))
        finally:
            shutil.rmtree(folder)


class ReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ledger = Path(tempfile.mkdtemp())
        seed(self.ledger)

    def tearDown(self) -> None:
        shutil.rmtree(self.ledger)

    def subjects(self, **kwargs):
        return npc_relations.build_subjects_report(
            self.ledger,
            ROOT / "data",
            ROOT,
            kwargs.pop("cycle", 6),
            kwargs.pop("season", None),
            vassals=self.ledger / "vassal_loyalty.csv",
            coalitions=self.ledger / "coalitions.csv",
            unions=self.ledger / "unions.csv",
            **kwargs,
        )

    def test_one_view_combines_loyalty_and_the_union(self) -> None:
        report = self.subjects()
        pairs = {(rel["overlord"]["name"], rel["subject"]["name"]): rel for rel in report["relationships"]}
        pelmora = pairs[("Pelmora", "Tarmeld")]
        self.assertEqual(pelmora["loyalty"][0]["tier"], "march")
        self.assertEqual(pelmora["loyalty"][0]["cycles_served"], 4)
        self.assertEqual(pelmora["loyalty"][0]["discontent"], 5)
        self.assertTrue(pelmora["loyalty"][0]["roll_due"])
        self.assertEqual(pelmora["unions"][0]["flag"], "finishes this cycle")
        self.assertEqual(pelmora["overlord"]["name"], "Pelmora")
        self.assertTrue(pelmora["overlord"]["resolved"])
        quelmor = pairs[("Quelmor", "Yarveth")]
        self.assertFalse(quelmor["loyalty"][0]["roll_due"])
        self.assertEqual(quelmor["unions"][0]["flag"], "overdue")
        self.assertEqual(quelmor["overlord"]["name"], "Quelmor")
        vesper = pairs[("Vesper Hold", "Yarveth")]
        self.assertEqual(vesper["loyalty"], [])
        self.assertIsNone(vesper["unions"][0]["flag"])
        self.assertEqual(vesper["unions"][0]["status"], "complete")
        tarmeld = pairs[("Tarmeld", "Yarveth")]
        self.assertEqual(tarmeld["unions"][0]["cycles_left"], 1)
        self.assertIsNone(tarmeld["unions"][0]["flag"])
        self.assertEqual(report["world"]["label"], "data/world.json")
        self.assertTrue(report["history"]["label"].startswith("data/history"))
        self.assertGreater(report["history"]["snapshots"], 0)
        unknown = {row["name"]: row for row in report["unknown"]}
        self.assertEqual(set(unknown), {"Dunmere (Pat)", "Dunmere"})
        self.assertEqual(unknown["Dunmere (Pat)"]["role"], "overlord")
        self.assertEqual(unknown["Dunmere"]["role"], "target")
        text = npc_relations.format_subjects(report)
        self.assertIn("Pelmora -> Tarmeld", text)
        self.assertNotIn("Pelmora (Ada) ->", text)
        self.assertIn("Loyalty roll due: yes", text)
        self.assertIn("Flag: finishes this cycle", text)
        self.assertIn("Flag: overdue", text)
        self.assertIn("lockout until cycle 8 (in force)", text)
        self.assertIn("lockout until cycle 6 (ended)", text)
        self.assertIn("no lockout", text)
        self.assertIn("not on the published map", text)

    def test_nation_shows_both_sides_and_only_coalitions_that_target_it(self) -> None:
        pelmora = self.subjects(nation="Pelmora (Ada)")
        self.assertEqual(pelmora["nation"], "Pelmora")
        self.assertEqual([(rel["overlord"]["name"], rel["subject"]["name"]) for rel in pelmora["as_overlord"]], [("Pelmora", "Tarmeld")])
        self.assertEqual([(rel["overlord"]["name"], rel["subject"]["name"]) for rel in pelmora["as_subject"]], [("Dunmere", "Pelmora")])
        self.assertEqual([row["candidate"]["name"] for row in pelmora["coalitions"]], ["Iskel"])
        self.assertEqual({row["name"] for row in pelmora["unknown"]}, {"Dunmere (Pat)"})
        text = npc_relations.format_subjects(pelmora)
        self.assertIn("As overlord:", text)
        self.assertIn("As subject:", text)
        self.assertNotIn("lockout until cycle 6 (ended)", text)
        iskel = self.subjects(nation="Iskel")
        self.assertEqual(iskel["as_overlord"], [])
        self.assertEqual(iskel["as_subject"], [])
        self.assertEqual(iskel["coalitions"], [])
        iskel_text = npc_relations.format_subjects(iskel)
        self.assertIn("As overlord:\nNone.", iskel_text)
        self.assertIn("As subject:\nNone.", iskel_text)
        self.assertIn("Coalitions:\nNone.", iskel_text)
        vesper = npc_relations.format_subjects(self.subjects(nation="Vesper Hold (Player)"))
        vesper_block = vesper.split("As overlord:\n", 1)[1].split("As subject:", 1)[0]
        self.assertIn("Union status: complete", vesper_block)
        self.assertIn("Flag: none", vesper_block)
        self.assertNotIn("finishes this cycle", vesper_block)
        self.assertNotIn("overdue", vesper_block)
        with self.assertRaises(ValueError):
            self.subjects(nation="Dunmere")

    def test_specials_checklist_shows_notes_and_does_not_backfill(self) -> None:
        report = npc_relations.build_specials_report(
            self.ledger,
            ROOT / "data",
            ROOT,
            6,
            "Autumn",
            personalities=self.ledger / "npc_personality.csv",
            growth=self.ledger / "specials_growth.csv",
            armies=self.ledger / "starting_armies.csv",
            tech=self.ledger / "npc_tech.csv",
            traits=self.ledger / "special-npc-traits-GM-ONLY.md",
        )
        self.assertEqual(report["header"], "GM ONLY")
        by_name = {row["name"]: row for row in report["specials"]}
        self.assertEqual(set(by_name), {"Pelmora", "Quelmor", "Tarmeld", "Yarveth"})
        self.assertEqual([row["name"] for row in report["others"]], ["Iskel"])
        pelmora = by_name["Pelmora"]
        self.assertFalse(pelmora["growth_due"])
        self.assertEqual(pelmora["growth"][0]["note"], "no backfill")
        self.assertEqual(pelmora["growth"][0]["levels_before"], [2])
        self.assertEqual(pelmora["growth"][0]["levels_after"], [3])
        self.assertEqual(pelmora["growth"][0]["levels_before_text"], "2")
        self.assertEqual(pelmora["traits"]["trait_count"], 7)
        self.assertEqual(pelmora["traits"]["weaknesses"], 1)
        self.assertFalse(pelmora["armies_missing"])
        self.assertFalse(pelmora["tech_missing"])
        tarmeld = by_name["Tarmeld"]
        self.assertTrue(tarmeld["growth_due"])
        self.assertEqual(tarmeld["last_growth_cycle"], 5)
        self.assertEqual(tarmeld["traits"]["sections"], 0)
        self.assertTrue(tarmeld["armies_missing"])
        self.assertFalse(tarmeld["tech_missing"])
        quelmor = by_name["Quelmor"]
        self.assertEqual(quelmor["personality"], "underdog")
        self.assertEqual(quelmor["traits"]["trait_count"], 6)
        self.assertEqual(quelmor["traits"]["weaknesses"], 0)
        yarveth = by_name["Yarveth"]
        self.assertEqual(yarveth["traits"]["wrong_class"], "colonizer")
        self.assertTrue(yarveth["tech_missing"])
        text = npc_relations.format_specials(report)
        self.assertTrue(text.startswith("GM ONLY\n"))
        self.assertIn("map-push-autumn/data/", text)
        self.assertIn("data/world.json", text)
        pelmora_text = block(text, "Pelmora")
        self.assertIn("note: no backfill", pelmora_text)
        self.assertIn("levels 2 -> 3", pelmora_text)
        self.assertNotIn("growth pass due", pelmora_text)
        self.assertIn("traits 7/7, weakness 1/1", pelmora_text)
        self.assertIn("Starting armies: present (tier NPC, provinces 4, army 10, fleet 2).", pelmora_text)
        self.assertIn("Tech row: present.", pelmora_text)
        tarmeld_text = block(text, "Tarmeld")
        self.assertIn("growth pass due", tarmeld_text)
        self.assertIn("Last logged cycle: 5", tarmeld_text)
        self.assertIn("Missing nation section.", tarmeld_text)
        self.assertIn("Missing starting armies baseline.", tarmeld_text)
        self.assertNotIn("earlier pass", tarmeld_text)
        self.assertIn("traits 6/7, weakness 0/1", block(text, "Quelmor"))
        yarveth_text = block(text, "Yarveth")
        self.assertIn("Trait section is under colonizer, expected expansionist.", yarveth_text)
        self.assertIn("Missing tech row.", yarveth_text)
        self.assertIn("Starting armies: present (tier NPC, provinces 2, army Small, fleet Large).", yarveth_text)
        self.assertIn("Iskel\tmerchant", text)

    def test_army_and_fleet_sizes_keep_the_word_the_rank_and_the_integer(self) -> None:
        rows = {row["nation"]: row for row in npc_relations.parse_armies(self.ledger / "starting_armies.csv")}
        pelmora = rows["Pelmora"]["army_size"]
        self.assertEqual(pelmora, {"text": "10", "class": None, "rank": None, "integer": 10})
        self.assertEqual(npc_relations.force_number(pelmora), 10)
        self.assertEqual(npc_relations.force_text(pelmora), "10")
        self.assertEqual(npc_relations.force_number(rows["Pelmora"]["fleet_size"]), 2)
        yarveth_army = rows["Yarveth"]["army_size"]
        yarveth_fleet = rows["Yarveth"]["fleet_size"]
        self.assertEqual(yarveth_army, {"text": "Small", "class": "Small", "rank": 2, "integer": None})
        self.assertEqual(yarveth_fleet["class"], "Large")
        self.assertEqual(yarveth_fleet["rank"], 4)
        self.assertIsNone(yarveth_fleet["integer"])
        self.assertEqual(npc_relations.force_number(yarveth_army), 2)
        self.assertEqual(npc_relations.force_number(yarveth_fleet), 4)
        self.assertEqual(npc_relations.force_text(yarveth_fleet), "Large")
        vesper = rows["Vesper Hold"]
        self.assertEqual(vesper["army_size"]["integer"], 12)
        self.assertEqual(vesper["fleet_size"]["integer"], 4)
        self.assertIsNone(vesper["army_size"]["class"])
        self.assertEqual(npc_relations.force_number(vesper["army_size"]), 12)
        self.assertEqual(rows["Quelmor"]["fleet_size"]["integer"], 0)
        self.assertEqual(npc_relations.force_number(rows["Quelmor"]["fleet_size"]), 0)
        path = self.ledger / "sized.csv"
        path.write_text(
            ",".join(npc_relations.ARMY_COLUMNS)
            + "\n"
            + 'Trim,NPC,1,yes,0,0,0,0,0,0,0," Small ",NONE,Here,0,0\n'
            + "Blank,NPC,1,yes,0,0,0,0,0,0,0,,None,Here,0,0\n"
            + 'Count,NPC,1,yes,0,0,0,0,0,0,0,"1,000",+3,Here,0,0\n'
            + "Huge,NPC,1,yes,0,0,0,0,0,0,0,hUgE,tiny,Here,0,0\n",
            encoding="utf-8",
        )
        sized = {row["nation"]: row for row in npc_relations.parse_armies(path)}
        self.assertEqual(sized["Trim"]["army_size"], {"text": "Small", "class": "Small", "rank": 2, "integer": None})
        self.assertEqual(sized["Trim"]["fleet_size"]["text"], "NONE")
        self.assertEqual(sized["Trim"]["fleet_size"]["rank"], 0)
        self.assertEqual(npc_relations.force_number(sized["Trim"]["fleet_size"]), 0)
        self.assertEqual(sized["Blank"]["army_size"], {"text": "", "class": None, "rank": 0, "integer": None})
        self.assertEqual(npc_relations.force_number(sized["Blank"]["army_size"]), 0)
        self.assertEqual(npc_relations.force_text(sized["Blank"]["army_size"]), "(blank)")
        self.assertEqual(sized["Blank"]["fleet_size"]["class"], "None")
        self.assertEqual(npc_relations.force_text(sized["Blank"]["fleet_size"]), "None")
        self.assertEqual(sized["Count"]["army_size"]["text"], "1,000")
        self.assertEqual(sized["Count"]["army_size"]["integer"], 1000)
        self.assertIsNone(sized["Count"]["army_size"]["rank"])
        self.assertEqual(npc_relations.force_number(sized["Count"]["army_size"]), 1000)
        self.assertEqual(sized["Count"]["fleet_size"]["integer"], 3)
        self.assertEqual(sized["Count"]["fleet_size"]["text"], "+3")
        self.assertEqual(sized["Huge"]["army_size"]["class"], "hUgE")
        self.assertEqual(sized["Huge"]["army_size"]["rank"], 5)
        self.assertEqual(npc_relations.force_text(sized["Huge"]["army_size"]), "hUgE")
        self.assertEqual(sized["Huge"]["fleet_size"]["rank"], 1)
        bad = self.ledger / "bad_armies.csv"
        bad.write_text(
            ",".join(npc_relations.ARMY_COLUMNS)
            + "\n"
            + "Pelmora,NPC,4,yes,2,6,1,0,1,1,9,Small,Gigantic,Capital,3,4\n",
            encoding="utf-8",
        )
        with self.assertRaises(ValueError) as ctx:
            npc_relations.parse_armies(bad)
        message = str(ctx.exception)
        self.assertIn("bad_armies.csv:2", message)
        self.assertIn("fleet_size", message)
        self.assertNotIn("army_size", message)

    def test_slash_separated_levels_are_stored_and_a_bad_cell_names_the_line(self) -> None:
        path = self.ledger / "tracks.csv"
        path.write_text(
            "nation,cycle,type,provinces,levels_before,levels_after,levels_mid,note\n"
            "Pelmora,6,expansionist,4,4/4/4/4/4,5 / 5 / 5 / 5 / 6,3,tracks\n",
            encoding="utf-8",
        )
        row = npc_relations.parse_growth(path)["rows"][0]
        self.assertEqual(row["levels_before"], [4, 4, 4, 4, 4])
        self.assertEqual(row["levels_before_text"], "4/4/4/4/4")
        self.assertEqual(row["levels_after"], [5, 5, 5, 5, 6])
        self.assertEqual(row["levels_after_text"], "5 / 5 / 5 / 5 / 6")
        self.assertEqual(row["levels_mid"], [3])
        self.assertEqual(npc_relations.level_scalar(row["levels_before"]), 4)
        self.assertEqual(npc_relations.compare_levels([4, 1], [4, 2]), -1)
        self.assertEqual(npc_relations.compare_levels([1, 9], [8]), 1)
        self.assertEqual(npc_relations.compare_levels([4, 4], [4, 4]), 0)
        report = npc_relations.build_specials_report(
            self.ledger,
            ROOT / "data",
            ROOT,
            6,
            "Autumn",
            personalities=self.ledger / "npc_personality.csv",
            growth=path,
            armies=self.ledger / "starting_armies.csv",
            tech=self.ledger / "npc_tech.csv",
            traits=self.ledger / "special-npc-traits-GM-ONLY.md",
        )
        pelmora = next(item for item in report["specials"] if item["name"] == "Pelmora")
        self.assertIn("levels 4/4/4/4/4 -> 5 / 5 / 5 / 5 / 6", pelmora["growth_lines"][0])
        bad = self.ledger / "bad_levels.csv"
        bad.write_text(
            "nation,cycle,type,provinces,levels_before,levels_after,note\n"
            "Pelmora,6,expansionist,4,4/nope,5,bad\n",
            encoding="utf-8",
        )
        with self.assertRaises(ValueError) as ctx:
            npc_relations.parse_growth(bad)
        self.assertIn("bad_levels.csv:2", str(ctx.exception))
        self.assertIn("levels_before", str(ctx.exception))

    def test_personality_file_prefers_the_specials_ledger_and_warns_when_both_exist(self) -> None:
        specials = self.ledger / "specials"
        specials.mkdir()
        (specials / "npc_personality.csv").write_text(
            "nation,personality,cycle_rolled,seed\nTarmeld,colonizer,2,12\n",
            encoding="utf-8",
        )
        path, note = npc_relations.personality_file(None, specials, self.ledger)
        self.assertEqual(path, specials / "npc_personality.csv")
        self.assertIn("exactly one folder", note)
        report = npc_relations.build_specials_report(
            self.ledger,
            ROOT / "data",
            ROOT,
            6,
            None,
            personalities=path,
            personality_note=note,
            growth=self.ledger / "specials_growth.csv",
            armies=self.ledger / "starting_armies.csv",
            tech=self.ledger / "npc_tech.csv",
            traits=self.ledger / "special-npc-traits-GM-ONLY.md",
            specials_ledger=str(specials),
        )
        self.assertEqual([row["name"] for row in report["specials"]], ["Tarmeld"])
        text = npc_relations.format_specials(report)
        self.assertIn(f"Personality: {path}", text)
        self.assertIn("exactly one folder", text)
        (self.ledger / "npc_personality.csv").unlink()
        only_specials, quiet = npc_relations.personality_file(None, specials, self.ledger)
        self.assertEqual(only_specials, specials / "npc_personality.csv")
        self.assertEqual(quiet, "")
        (specials / "npc_personality.csv").unlink()
        shutil.copy(FIXTURES / "npc_personality.csv", self.ledger / "npc_personality.csv")
        only_main, quiet = npc_relations.personality_file(None, specials, self.ledger)
        self.assertEqual(only_main, self.ledger / "npc_personality.csv")
        self.assertEqual(quiet, "")

    def test_a_name_alias_resolves_a_subject_and_a_special(self) -> None:
        (self.ledger / "name_aliases.csv").write_text(
            "alias,nation_name\nReed Crown,Pelmora\nHost of Tarmeld,Tarmeld\n",
            encoding="utf-8",
        )
        vassals = (self.ledger / "vassal_loyalty.csv").read_text(encoding="utf-8")
        (self.ledger / "vassal_loyalty.csv").write_text(
            vassals.replace("Pelmora (Ada)", "Reed Crown", 1),
            encoding="utf-8",
        )
        personalities = self.ledger / "only_alias_personality.csv"
        personalities.write_text(
            "nation,personality,cycle_rolled,seed\nHost of Tarmeld,colonizer,2,12\n",
            encoding="utf-8",
        )
        blank = [""] * (len(npc_relations.ARMY_COLUMNS) - 2)
        armies = self.ledger / "alias_armies.csv"
        armies.write_text(
            ",".join(npc_relations.ARMY_COLUMNS) + "\n" + ",".join(["Host of Tarmeld", "NPC", *blank]) + "\n",
            encoding="utf-8",
        )
        subjects = self.subjects()
        pairs = {(rel["overlord"]["name"], rel["subject"]["name"]) for rel in subjects["relationships"]}
        self.assertIn(("Pelmora", "Tarmeld"), pairs)
        self.assertNotIn("Reed Crown", {row["name"] for row in subjects["unknown"]})
        specials = npc_relations.build_specials_report(
            self.ledger,
            ROOT / "data",
            ROOT,
            6,
            None,
            personalities=personalities,
            growth=self.ledger / "specials_growth.csv",
            armies=armies,
            tech=self.ledger / "npc_tech.csv",
            traits=self.ledger / "special-npc-traits-GM-ONLY.md",
        )
        tarmeld = next(row for row in specials["specials"] if row["name"] == "Tarmeld")
        self.assertTrue(tarmeld["resolved"])
        self.assertFalse(tarmeld["armies_missing"])

    def test_alias_check_lists_gaps_without_fuzzy_matching(self) -> None:
        (self.ledger / "nation_id_map.csv").write_text(
            "nation_name,nation_id,sheet_id,capital_province,tier,provinces\n"
            "Pelmora,701,S701,1,NPC,1\n"
            "Tarmeld,702,S702,1,NPC,1\n",
            encoding="utf-8",
        )
        blank = [""] * (len(npc_relations.ARMY_COLUMNS) - 2)

        def army_row(name: str) -> str:
            return ",".join([name, "NPC", *blank])

        (self.ledger / "starting_armies.csv").write_text(
            ",".join(npc_relations.ARMY_COLUMNS)
            + "\n"
            + "\n".join(army_row(name) for name in ("Pelmora", "Host of Tarmeld", "Orphan Host", "Pelmora Host"))
            + "\n",
            encoding="utf-8",
        )
        bare = npc_relations.build_alias_check(self.ledger, ROOT / "data", ROOT, self.ledger)
        self.assertEqual([row["name"] for row in bare["missing"]], ["Tarmeld"])
        self.assertEqual(bare["orphans"], ["Host of Tarmeld", "Orphan Host", "Pelmora Host"])
        (self.ledger / "name_aliases.csv").write_text(
            "alias,nation_name\nThe Host of Tarmeld (Ada),Tarmeld\n",
            encoding="utf-8",
        )
        filled = npc_relations.build_alias_check(self.ledger, ROOT / "data", ROOT, self.ledger)
        self.assertEqual(filled["missing"], [])
        self.assertEqual(filled["orphans"], ["Orphan Host", "Pelmora Host"])
        self.assertTrue(filled["alias_files"])

    def test_a_growth_note_can_name_the_cycle_when_the_column_is_absent(self) -> None:
        path = self.ledger / "note_growth.csv"
        path.write_text(
            "nation,type,provinces,levels_before,levels_after,note\n"
            "Yarveth,expansionist,2,1,2,cycle 6 no backfill\n",
            encoding="utf-8",
        )
        report = npc_relations.build_specials_report(
            self.ledger,
            ROOT / "data",
            ROOT,
            6,
            None,
            personalities=self.ledger / "npc_personality.csv",
            growth=path,
            armies=self.ledger / "starting_armies.csv",
            tech=self.ledger / "npc_tech.csv",
            traits=self.ledger / "special-npc-traits-GM-ONLY.md",
        )
        yarveth = next(row for row in report["specials"] if row["name"] == "Yarveth")
        self.assertFalse(yarveth["growth_due"])
        self.assertIn("no backfill", yarveth["growth_lines"][0])
        tarmeld = next(row for row in report["specials"] if row["name"] == "Tarmeld")
        self.assertTrue(tarmeld["growth_due"])

    def test_history_changes_the_province_count(self) -> None:
        world = self.ledger / "map"
        history = world / "history"
        history.mkdir(parents=True)
        (world / "world.json").write_text(
            json.dumps(
                {
                    "nations": [
                        {"id": 701, "name": "Pelmora", "short_name": "Pelmora", "provinces": [1]},
                        {"id": 702, "name": "Tarmeld", "short_name": "Tarmeld", "provinces": [2]},
                    ],
                    "provinces": {"1": {"nation_id": 701}, "2": {"nation_id": 702}},
                }
            ),
            encoding="utf-8",
        )
        (history / "index.json").write_text(json.dumps({"snapshots": ["cycle-1.json"]}), encoding="utf-8")
        (history / "cycle-1.json").write_text(
            json.dumps({"cycle": 1, "transfers": [{"province": 2, "owner": 701}]}),
            encoding="utf-8",
        )
        report = self.subjects(world=str(world))
        pairs = {(rel["overlord"]["name"], rel["subject"]["name"]): rel for rel in report["relationships"]}
        self.assertEqual(pairs[("Pelmora", "Tarmeld")]["overlord"]["provinces"], "2 (history through cycle 6)")
        self.assertEqual(pairs[("Pelmora", "Tarmeld")]["subject"]["provinces"], "0 (history through cycle 6)")
        self.assertEqual(report["world"]["nations"], 2)
        self.assertEqual(report["history"]["snapshots"], 1)
        self.assertEqual(report["history"]["latest_cycle"], 1)
        text = npc_relations.format_subjects(report)
        self.assertIn("Latest history snapshot is cycle 1.", text)
        self.assertIn("(2 nations).", text)

    def test_a_missing_sheet_is_reported_and_not_created(self) -> None:
        empty = Path(tempfile.mkdtemp())
        try:
            for name in ("nation_id_map.csv", "claims.csv", "aliases.csv"):
                shutil.copy(FIXTURES / name, empty / name)
            report = npc_relations.build_subjects_report(
                empty,
                ROOT / "data",
                ROOT,
                6,
                None,
                missing_files=["vassal_loyalty.csv", "coalitions.csv", "unions.csv"],
            )
        finally:
            shutil.rmtree(empty)
        self.assertEqual(report["relationships"], [])
        self.assertEqual(report["missing_files"], ["vassal_loyalty.csv", "coalitions.csv", "unions.csv"])
        self.assertIn("Missing files:", npc_relations.format_subjects(report))
        self.assertFalse((empty / "vassal_loyalty.csv").exists())


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.ledger = self.tmp / "ledger"
        self.ledger.mkdir()
        seed(self.ledger)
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

    def test_cli_subjects_and_specials_use_the_ledger_names(self) -> None:
        text = self.run_nb(["npc", "subjects", "--cycle", "6", "--nation", "Pelmora"])
        self.assertIn("Nation: Pelmora", text)
        self.assertIn("Flag: finishes this cycle", text)
        self.assertIn("Dunmere (Pat)", text)
        raw = self.run_nb(["npc", "subjects", "--cycle", "6", "--json"])
        payload = json.loads(raw)
        self.assertEqual(payload["command"], "npc subjects")
        self.assertGreaterEqual(len(payload["relationships"]), 4)
        specials = self.run_nb(["npc", "specials-due", "--cycle", "6", "--season", "Autumn"])
        self.assertTrue(specials.startswith("GM ONLY\n"))
        self.assertIn("Class: expansionist", specials)
        self.assertIn(f"Personality: {self.ledger / 'npc_personality.csv'}", specials)
        dest = self.tmp / "specials-due.md"
        self.run_nb(["npc", "specials-due", "--cycle", "6", "--out", str(dest)])
        self.assertTrue(dest.read_text(encoding="utf-8").startswith("GM ONLY\n"))
        state = self.run_nb(["npc", "state", "--nation", "Pelmora", "--cycle", "6", "--season", "Autumn"])
        self.assertIn("see npc subjects", state)
        iskel = self.run_nb(["npc", "state", "--nation", "Iskel", "--cycle", "6", "--season", "Autumn"])
        self.assertNotIn("see npc subjects", iskel)
        (self.ledger / "vassal_loyalty.csv").unlink()
        (self.ledger / "unions.csv").unlink()
        quiet = self.run_nb(["npc", "state", "--nation", "Pelmora", "--cycle", "6", "--season", "Autumn"])
        self.assertNotIn("see npc subjects", quiet)

    def test_traits_path_is_flag_then_env_then_config_then_ledgers(self) -> None:
        traits = self.ledger / "special-npc-traits-GM-ONLY.md"
        specials = self.tmp / "specials"
        specials.mkdir()
        for name in (
            "specials_growth.csv",
            "starting_armies.csv",
            "npc_tech.csv",
            "npc_personality.csv",
        ):
            (self.ledger / name).rename(specials / name)
        (self.ledger / "npc_runner.json").write_text(
            json.dumps({"specials_ledger_dir": str(specials)}),
            encoding="utf-8",
        )
        main = self.run_nb(["npc", "specials-due", "--cycle", "6"])
        self.assertIn(f"Traits: {traits.resolve()}", main)
        self.assertNotIn("special-npc-traits-GM-ONLY.md", main.split("Missing files:", 1)[-1] if "Missing files:" in main else "")
        configured = self.tmp / "configured-traits.md"
        configured.write_text(traits.read_text(encoding="utf-8"), encoding="utf-8")
        (self.ledger / "npc_runner.json").write_text(
            json.dumps({"specials_ledger_dir": str(specials), "specials_traits_path": str(configured)}),
            encoding="utf-8",
        )
        from_config = self.run_nb(["npc", "specials-due", "--cycle", "6"])
        self.assertIn(f"Traits: {configured.resolve()}", from_config)
        self.assertNotIn(f"Traits: {traits.resolve()}", from_config)
        from_env_path = self.tmp / "env-traits.md"
        from_env_path.write_text(traits.read_text(encoding="utf-8"), encoding="utf-8")
        os.environ["NB_SPECIALS_TRAITS_PATH"] = str(from_env_path)
        try:
            from_env = self.run_nb(["npc", "specials-due", "--cycle", "6"])
            self.assertIn(f"Traits: {from_env_path.resolve()}", from_env)
            flagged = self.tmp / "flag-traits.md"
            flagged.write_text(traits.read_text(encoding="utf-8"), encoding="utf-8")
            from_flag = self.run_nb(["npc", "specials-due", "--cycle", "6", "--traits", str(flagged)])
            self.assertIn(f"Traits: {flagged.resolve()}", from_flag)
            self.assertNotIn(f"Traits: {from_env_path.resolve()}", from_flag)
        finally:
            os.environ.pop("NB_SPECIALS_TRAITS_PATH", None)
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "specials-due", "--cycle", "6", "--traits", str(ROOT / "docs" / "ledger.md")])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("inside the repo", err.getvalue())

    def test_specials_due_reads_growth_traits_armies_and_tech_from_the_second_ledger(self) -> None:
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
        missed = self.run_nb(["npc", "specials-due", "--cycle", "6", "--season", "Autumn"])
        self.assertIn(f"Specials ledger: {self.ledger.resolve()}", missed)
        self.assertIn("Missing files:", missed)
        self.assertIn("specials_growth.csv", missed)
        self.assertIn("Class: expansionist", missed)
        (self.ledger / "npc_runner.json").write_text(
            json.dumps({"specials_ledger_dir": str(specials)}),
            encoding="utf-8",
        )
        configured = self.run_nb(["npc", "specials-due", "--cycle", "6"])
        self.assertIn(f"Specials ledger: {specials.resolve()}", configured)
        self.assertNotIn("Missing files:", configured)
        self.assertIn("Class: expansionist", configured)
        os.environ["NB_SPECIALS_LEDGER_DIR"] = str(self.ledger)
        try:
            from_env = self.run_nb(["npc", "specials-due", "--cycle", "6"])
            self.assertIn(f"Specials ledger: {self.ledger.resolve()}", from_env)
            self.assertIn("Missing files:", from_env)
            flagged = self.run_nb(["npc", "specials-due", "--cycle", "6", "--specials-ledger", str(specials)])
            self.assertIn(f"Specials ledger: {specials.resolve()}", flagged)
            self.assertNotIn("Missing files:", flagged)
        finally:
            os.environ.pop("NB_SPECIALS_LEDGER_DIR", None)
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "specials-due", "--cycle", "6", "--specials-ledger", str(ROOT)])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("inside the repo", err.getvalue())

    def test_aliases_and_specials_read_size_words_and_a_bad_cell_exits_two(self) -> None:
        text = self.run_nb(["npc", "aliases", "--check"])
        self.assertIn("Name alias check.", text)
        missing = text.split("No starting_armies row", 1)[1].split("starting_armies names", 1)[0]
        self.assertIn("Tarmeld", missing)
        self.assertNotIn("Yarveth", missing)
        self.assertNotIn("Vesper Hold", missing)
        specials = self.run_nb(["npc", "specials-due", "--cycle", "6", "--season", "Autumn"])
        self.assertIn("army Small, fleet Large", block(specials, "Yarveth"))
        self.assertIn("army 10, fleet 2", block(specials, "Pelmora"))
        self.assertIn("army 4, fleet 0", block(specials, "Quelmor"))
        header = ",".join(npc_relations.ARMY_COLUMNS)
        (self.ledger / "starting_armies.csv").write_text(
            header + "\nPelmora,NPC,4,yes,2,6,1,0,1,1,9,Giant,2,Capital,3,4\n",
            encoding="utf-8",
        )
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "aliases", "--check"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("starting_armies.csv:2", err.getvalue())
        self.assertIn("army_size", err.getvalue())
        bad = self.tmp / "bad_fleet.csv"
        bad.write_text(
            header + "\nPelmora,NPC,4,yes,2,6,1,0,1,1,9,Small,Colossal,Capital,3,4\n",
            encoding="utf-8",
        )
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "specials-due", "--cycle", "6", "--armies", str(bad)])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("bad_fleet.csv:2", err.getvalue())
        self.assertIn("fleet_size", err.getvalue())

    def test_alias_check_exits_zero_and_a_bad_level_exits_two(self) -> None:
        text = self.run_nb(["npc", "aliases", "--check"])
        self.assertIn("Name alias check.", text)
        self.assertIn("Tarmeld", text)
        bad = self.tmp / "bad_levels.csv"
        bad.write_text(
            "nation,cycle,type,provinces,levels_before,levels_after,note\n"
            "Pelmora,6,expansionist,4,4/nope,5,bad\n",
            encoding="utf-8",
        )
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "specials-due", "--cycle", "6", "--growth", str(bad)])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("bad_levels.csv:2", err.getvalue())
        self.assertIn("levels_before", err.getvalue())

    def test_paths_inside_the_repo_are_refused(self) -> None:
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "subjects", "--cycle", "6", "--vassals", str(FIXTURES / "vassal_loyalty.csv")])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("inside the repo", err.getvalue())
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "specials-due", "--cycle", "6", "--out", str(ROOT / "specials-due.md")])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("inside the repo", err.getvalue())
        self.assertFalse((ROOT / "specials-due.md").exists())
        link_dir = Path(tempfile.mkdtemp())
        link = link_dir / "out.md"
        link.symlink_to(ROOT / "specials-due.md")
        try:
            err = StringIO()
            with redirect_stderr(err):
                with self.assertRaises(SystemExit) as ctx:
                    nb.main(["npc", "specials-due", "--cycle", "6", "--out", str(link)])
            self.assertEqual(ctx.exception.code, 2)
            self.assertIn("inside the repo", err.getvalue())
        finally:
            shutil.rmtree(link_dir)
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "subjects", "--cycle", "6", "--vassals", str(self.ledger / "missing-columns.csv")])
        self.assertEqual(ctx.exception.code, 2)
        bad = self.ledger / "bad-unions.csv"
        bad.write_text("senior,junior\nPelmora,Tarmeld\n", encoding="utf-8")
        err = StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                nb.main(["npc", "subjects", "--cycle", "6", "--unions", str(bad)])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("missing", err.getvalue())

    def test_world_inside_the_repo_is_the_public_map(self) -> None:
        text = self.run_nb(["npc", "subjects", "--cycle", "6", "--world", str(ROOT / "data" / "world.json")])
        self.assertIn("World: data/world.json", text)
        self.assertIn("History: data/history", text)

    def test_subjects_reads_the_specials_ledger_when_the_main_ledger_lacks_the_sheet(self) -> None:
        specials = self.tmp / "specials"
        specials.mkdir()
        for name in ("vassal_loyalty.csv", "unions.csv", "coalitions.csv"):
            (self.ledger / name).rename(specials / name)
        missed = self.run_nb(["npc", "subjects", "--cycle", "6", "--nation", "Pelmora"])
        self.assertIn("Missing files:", missed)
        self.assertIn("vassal_loyalty.csv", missed)
        self.assertNotIn("Flag: finishes this cycle", missed)
        (self.ledger / "npc_runner.json").write_text(
            json.dumps({"specials_ledger_dir": str(specials)}),
            encoding="utf-8",
        )
        found = self.run_nb(["npc", "subjects", "--cycle", "6", "--nation", "Pelmora"])
        self.assertIn("Flag: finishes this cycle", found)
        self.assertNotIn("Missing files:", found)
        flagged = self.run_nb(
            ["npc", "subjects", "--cycle", "6", "--nation", "Pelmora", "--specials-ledger", str(specials)]
        )
        self.assertIn("Flag: finishes this cycle", flagged)
        pinned = self.tmp / "pinned-unions.csv"
        pinned.write_text(
            "senior,junior,type,cycle_formed,cycles_left,status\n"
            "Pelmora,Tarmeld,annex,4,2,integrating\n",
            encoding="utf-8",
        )
        config = json.loads((self.ledger / "npc_runner.json").read_text(encoding="utf-8"))
        config["unions_csv"] = str(pinned)
        (self.ledger / "npc_runner.json").write_text(json.dumps(config), encoding="utf-8")
        from_config = self.run_nb(["npc", "subjects", "--cycle", "6", "--nation", "Pelmora"])
        self.assertIn("Cycles left: 2", from_config)
        self.assertNotIn("Flag: finishes this cycle", from_config)

    def test_state_pointer_follows_a_subject_row(self) -> None:
        report = npc_ledger.build_npc_report(
            self.ledger,
            ROOT / "data",
            6,
            "Autumn",
            world={"nations": []},
        )
        by_name = {row["name"]: row for row in report["nations"]}
        self.assertTrue(by_name["Pelmora"]["see_subjects"])
        self.assertTrue(by_name["Yarveth"]["see_subjects"])
        self.assertFalse(by_name["Iskel"]["see_subjects"])
        text = npc_ledger.format_npc_state(report)
        self.assertIn("see npc subjects", text.split("\nPelmora\n", 1)[1].split("\nQuelmor\n", 1)[0])
        self.assertNotIn("see npc subjects", text.split("\nIskel\n", 1)[1].split("\nPelmora\n", 1)[0])


if __name__ == "__main__":
    unittest.main()
