#!/usr/bin/env python3
"""Split map history into seasons and date the published building counts.

Reads the private ledger only as a source. Writes province ids, nation ids,
building types, cycles, and seasons. Never writes notes, names, traits, or
order text. Refuses a ledger path inside this repository.

Run once, while data/history still has one file per cycle. A second run
stops if those files already carry a season.
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "data" / "history"
PT = ZoneInfo("America/Los_Angeles")
START = datetime(2026, 10, 28, 12, 0, tzinfo=PT)
SEASONS = ["Spring", "Summer", "Autumn", "Winter"]
HEAVY = {"Port", "Fort", "Guildhall", "University", "Warships"}
PUBLIC_TYPES = {
    "Mine",
    "Market",
    "Lumber Camp",
    "Farm",
    "Road",
    "University",
    "Port",
    "Fort",
    "Guildhall",
    "Print Shop",
    "Scriptorium",
}
MONTHS = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "May": 5,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Oct": 10,
    "Nov": 11,
    "Dec": 12,
}
DATE_RE = re.compile(
    r"(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{4})",
    re.I,
)
ORDERED_RE = re.compile(
    r"ordered\s+(Opening|Spring|Summer|Autumn|Winter)\s+C(\d+)",
    re.I,
)
SETTLEMENT_RE = re.compile(r"(?:ordered\s+)?C(\d+)\s+settlement", re.I)
COMPLETION_RE = re.compile(
    r"complet(?:es|ed)\s+end\s+of\s+(Opening|Spring|Summer|Autumn|Winter)(?:\s+(\d{4}))?",
    re.I,
)
PROVINCE_RE = re.compile(r"(?i)province\s*(\d+)")
SECTOR_RE = re.compile(r"\b(\d+)\s*-\s*[A-Ca-c]\b")
BARE_RE = re.compile(r"\b(\d{2,4})\b")
SEASON_WORD = re.compile(r"\b(opening|spring|summer|autumn|winter)\b", re.I)


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(1)


def ledger_dir() -> Path:
    raw = os.environ.get("NB_LEDGER_DIR", "").strip()
    if not raw:
        fail("Set NB_LEDGER_DIR to the private ledger. It must sit outside this repo.")
    path = Path(raw).resolve()
    root = ROOT.resolve()
    if path == root or root in path.parents:
        fail("The ledger path is inside this repo. Nothing was written.")
    if not builds_path(path).is_file():
        fail("NB_LEDGER_DIR has no builds.jsonl. Nothing was written.")
    return path


def builds_path(ledger: Path) -> Path:
    direct = ledger / "builds.jsonl"
    if direct.is_file():
        return direct
    nested = ledger / "private-ledger" / "builds.jsonl"
    return nested


def sheet_path(ledger: Path) -> Path:
    direct = ledger / "buildings-current.csv"
    if direct.is_file():
        return direct
    return ledger / "private-ledger" / "buildings-current.csv"


def territory_path(ledger: Path) -> Path:
    candidates = [
        ledger / "reconciliation" / "state" / "territory_changes.csv",
        ledger.parent / "reconciliation" / "state" / "territory_changes.csv",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


def clock(moment: datetime) -> tuple[int, str]:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=PT)
    if moment < START:
        return 0, "Winter"
    seconds = (moment - START).total_seconds()
    period = 7 * 86400
    cycle = int(seconds // period) + 1
    hours = (seconds % period) / 3600
    if hours < 12:
        return cycle, "Opening"
    if hours < 60:
        return cycle, "Spring"
    if hours < 108:
        return cycle, "Summer"
    if hours < 156:
        return cycle, "Autumn"
    return cycle, "Winter"


def year_cycle(year: int) -> int:
    return year - 1099


def rank(cycle: int, season: str | None) -> int:
    if season in SEASONS:
        return cycle * 4 + SEASONS.index(season)
    return cycle * 4 - 1


def next_season(cycle: int, season: str) -> tuple[int, str]:
    index = SEASONS.index(season) + 1
    if index >= 4:
        return cycle + 1, "Spring"
    return cycle, SEASONS[index]


def finish_of(placed_cycle: int, placed_season: str, heavy: bool) -> tuple[int, str]:
    """When a building is on the map.

    Through cycle 3, work finishes at that cycle's year-end (Winter).
    From cycle 4, standard work finishes at the end of the order season.
    Heavy work finishes at the end of the next season. Opening is timed as
    the Winter that just ended.
    """
    if placed_season == "Opening":
        if placed_cycle <= 1:
            return (1, "Spring") if heavy else (1, "Winter")
        if placed_cycle <= 3:
            return placed_cycle, "Winter"
        timed = (placed_cycle - 1, "Winter")
        return next_season(*timed) if heavy else timed
    if placed_season not in SEASONS:
        return placed_cycle, "Winter"
    if placed_cycle <= 3:
        return placed_cycle, "Winter"
    if not heavy:
        return placed_cycle, placed_season
    return next_season(placed_cycle, placed_season)


def parse_date(text: str) -> datetime | None:
    match = DATE_RE.search(text or "")
    if not match:
        return None
    day = int(match.group(1))
    month = MONTHS[match.group(2).title()]
    year = int(match.group(3))
    return datetime(year, month, day, 0, 0, tzinfo=PT)


def stated_finish(text: str) -> tuple[int, str] | None:
    match = COMPLETION_RE.search(text or "")
    if not match or not match.group(2):
        return None
    season = match.group(1).title()
    if season == "Opening":
        season = "Winter"
    if season not in SEASONS:
        return None
    return year_cycle(int(match.group(2))), season


def order_moment(text: str) -> tuple[int, str] | None:
    ordered = ORDERED_RE.search(text or "")
    if ordered:
        return int(ordered.group(2)), ordered.group(1).title()
    settlement = SETTLEMENT_RE.search(text or "")
    if settlement:
        return int(settlement.group(1)), "Winter"
    moment = parse_date(text or "")
    if moment is not None:
        return clock(moment)
    return None


def province_from_location(location: str) -> int | None:
    if not location:
        return None
    match = PROVINCE_RE.search(location)
    if match:
        return int(match.group(1))
    match = SECTOR_RE.search(location)
    if match:
        return int(match.group(1))
    match = BARE_RE.search(location)
    if match:
        return int(match.group(1))
    return None


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def fold_state(snaps: list[dict]) -> dict:
    owners: dict[int, int | None] = {}
    occupations = None
    alliances = None
    renames: dict[str, str] = {}
    events = None
    markers = None
    revolts = None
    for snap in snaps:
        for row in snap.get("transfers") or []:
            owners[int(row["province"])] = row.get("owner")
        if "occupations" in snap:
            occupations = snap.get("occupations") or []
        if "alliances" in snap:
            alliances = snap.get("alliances") or []
        if "renames" in snap:
            renames = dict(renames)
            ren = snap.get("renames") or {}
            if isinstance(ren, dict):
                renames.update({str(key): value for key, value in ren.items()})
            else:
                for row in ren:
                    key = row.get("nation", row.get("id"))
                    if key is not None and row.get("name"):
                        renames[str(key)] = row["name"]
        if "events" in snap:
            events = snap.get("events") or []
        if "markers" in snap:
            markers = snap.get("markers") or []
        if "revolts" in snap:
            revolts = snap.get("revolts") or []
    return {
        "owners": owners,
        "occupations": occupations,
        "alliances": alliances,
        "renames": renames,
        "events": events,
        "markers": markers,
        "revolts": revolts,
    }


def state_key(state: dict) -> str:
    def occ(rows):
        if not rows:
            return []
        return sorted((int(row["province"]), row.get("occupier")) for row in rows)

    def alli(rows):
        if not rows:
            return []
        return sorted((row.get("bloc"), row.get("nation"), row.get("role")) for row in rows)

    payload = {
        "owners": [[pid, state["owners"][pid]] for pid in sorted(state["owners"])],
        "occupations": occ(state["occupations"]),
        "alliances": alli(state["alliances"]),
        "renames": [[key, state["renames"][key]] for key in sorted(state["renames"])],
        "events": len(state["events"] or []),
        "markers": len(state["markers"] or []),
        "revolts": sorted(state["revolts"] or []),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def check_clock() -> None:
    cases = [
        (datetime(2026, 10, 28, 12, 0, tzinfo=PT), (1, "Opening")),
        (datetime(2026, 10, 29, 0, 0, tzinfo=PT), (1, "Spring")),
        (datetime(2026, 10, 31, 0, 0, tzinfo=PT), (1, "Summer")),
        (datetime(2026, 11, 2, 0, 0, tzinfo=PT), (1, "Autumn")),
        (datetime(2026, 11, 4, 0, 0, tzinfo=PT), (1, "Winter")),
        (datetime(2026, 11, 4, 12, 0, tzinfo=PT), (2, "Opening")),
        (datetime(2026, 12, 7, 0, 0, tzinfo=PT), (6, "Autumn")),
        (datetime(2026, 12, 9, 0, 0, tzinfo=PT), (6, "Winter")),
        (datetime(2026, 12, 9, 12, 0, tzinfo=PT), (7, "Opening")),
        (datetime(2026, 12, 10, 0, 0, tzinfo=PT), (7, "Spring")),
    ]
    for moment, expected in cases:
        got = clock(moment)
        if got != expected:
            fail(f"clock {moment.isoformat()} -> {got}, expected {expected}")
    heavy = finish_of(6, "Autumn", True)
    standard = finish_of(6, "Autumn", False)
    if standard != (6, "Autumn") or heavy != (6, "Winter"):
        fail(f"finish rule drifted: standard {standard}, heavy {heavy}")
    if finish_of(2, "Spring", False) != (2, "Winter"):
        fail("cycle 3 and earlier must finish at year-end")
    if finish_of(5, "Winter", True) != (6, "Spring"):
        fail("heavy winter must finish the next spring")


def load_orders(path: Path) -> list[dict]:
    cancelled = set()
    completed = set()
    orders = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        obj = json.loads(line)
        kind = obj.get("kind")
        if kind == "cancel":
            cancelled.add(obj.get("id"))
        elif kind == "complete":
            completed.add(obj.get("id"))
        elif kind == "order":
            orders.append(obj)
    usable = []
    for obj in orders:
        if obj.get("id") in cancelled:
            continue
        if obj.get("id") not in completed:
            continue
        item = str(obj.get("item") or "")
        if item not in PUBLIC_TYPES:
            continue
        province = province_from_location(str(obj.get("location") or ""))
        if province is None:
            continue
        season = str(obj.get("season") or "")
        try:
            cycle = int(obj.get("cycle"))
        except (TypeError, ValueError):
            continue
        try:
            qty = int(obj.get("qty") or 1)
        except (TypeError, ValueError):
            qty = 1
        qty = max(1, min(qty, 10))
        finish_cycle, finish_season = finish_of(cycle, season, item in HEAVY)
        usable.append(
            {
                "province": province,
                "type": item,
                "order_cycle": cycle,
                "finish_cycle": finish_cycle,
                "finish_season": finish_season,
                "qty": qty,
                "left": qty,
                "rank": rank(finish_cycle, finish_season),
            }
        )
    return usable


def sheet_finish(row: dict, orders_by_key: dict) -> tuple[int, str, str]:
    text = row.get("status") or ""
    item = row["building"]
    heavy = item in HEAVY
    cycle_built = int(row["cycle_built"])
    moment = order_moment(text)
    if moment is not None:
        finish_cycle, finish_season = finish_of(moment[0], moment[1], heavy)
        return finish_cycle, finish_season, "order-season"
    stated = stated_finish(text)
    if stated is not None:
        return stated[0], stated[1], "stated-completion"
    key = (int(row["province"]), item, cycle_built)
    pool = orders_by_key.get(key) or []
    for order in pool:
        if order["left"] <= 0:
            continue
        order["left"] -= 1
        return order["finish_cycle"], order["finish_season"], "matched-order"
    return cycle_built if cycle_built > 0 else 0, "Winter" if cycle_built > 0 else None, "cycle-only"


def spring_cycle6_provinces(ledger: Path, transfers: list[dict]) -> set[int]:
    path = territory_path(ledger)
    if not path.is_file():
        return set()
    by_owner = defaultdict(set)
    for row in transfers:
        by_owner[int(row["province"])].add(row.get("owner"))
    chosen = set()
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                cycle = int(row["cycle"])
                province = int(row["province_id"])
                owner = int(row["to_nation_id"])
            except (TypeError, ValueError, KeyError):
                continue
            if cycle != 6 or province not in by_owner or owner not in by_owner[province]:
                continue
            words = {match.group(1).title() for match in SEASON_WORD.finditer(row.get("source_ref") or "")}
            if words == {"Spring"}:
                chosen.add(province)
    return chosen


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")


def stamp_winter(text: str, cycle: int) -> str:
    text, count = re.subn(
        rf'"label"\s*:\s*"Cycle {cycle} \([^"]*\)"',
        f'"label": "Cycle {cycle}, Winter"',
        text,
        count=1,
    )
    if count != 1:
        fail(f"cycle {cycle} label was not updated")
    text, count = re.subn(
        rf'"cycle"\s*:\s*{cycle}(?!\d)',
        lambda match: match.group(0) + ', "season": "Winter"',
        text,
        count=1,
    )
    if count != 1:
        fail(f"cycle {cycle} season was not added")
    if text.count('"season"') != 1:
        fail(f"cycle {cycle} season field is not unique")
    return text


def main() -> None:
    check_clock()
    if '"season"' in (HISTORY / "cycle-1.json").read_text(encoding="utf-8"):
        fail("Season files are already stamped. Refusing to split them again.")
    ledger = ledger_dir()
    before = []
    for name in load_json(HISTORY / "index.json"):
        before.append(load_json(HISTORY / name))
    before_at = []
    running = []
    for snap in before:
        running.append(snap)
        before_at.append(state_key(fold_state(running)))

    orders = load_orders(builds_path(ledger))
    orders_by_key = defaultdict(list)
    for order in orders:
        orders_by_key[(order["province"], order["type"], order["order_cycle"])].append(order)
    for pool in orders_by_key.values():
        pool.sort(key=lambda item: item["rank"])

    attributed = defaultdict(list)
    methods = Counter()
    with sheet_path(ledger).open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            status = (row.get("status") or "").strip().lower()
            if not (status.startswith("active") or status.startswith("built")):
                continue
            item = row.get("building") or ""
            if item not in PUBLIC_TYPES:
                continue
            finish_cycle, finish_season, method = sheet_finish(row, orders_by_key)
            methods[method] += 1
            attributed[(int(row["province"]), item)].append(
                (rank(finish_cycle, finish_season), finish_cycle, finish_season, method)
            )

    slots = load_json(ROOT / "data" / "province_slots.json")
    public = defaultdict(Counter)
    for province, row in slots["provinces"].items():
        for item in row.get("built") or []:
            public[int(province)][item] += 1

    grouped = defaultdict(lambda: defaultdict(int))
    placed_methods = Counter()
    unknown = 0
    for province, counts in public.items():
        for item, target in counts.items():
            have = sorted(attributed.get((province, item), []))
            chosen = have[:target]
            need = target - len(chosen)
            if need > 0:
                pool = [
                    order
                    for order in orders
                    if order["province"] == province and order["type"] == item and order["left"] > 0
                ]
                pool.sort(key=lambda order: order["rank"])
                for order in pool:
                    while need > 0 and order["left"] > 0:
                        chosen.append(
                            (order["rank"], order["finish_cycle"], order["finish_season"], "queue-gap")
                        )
                        order["left"] -= 1
                        need -= 1
                    if need <= 0:
                        break
            while need > 0:
                # The published map keeps starting mines the ledger never listed.
                # They are on the map from the start, not invented at the last season.
                chosen.append((rank(0, None), 0, None, "starting-unlisted"))
                unknown += 1
                need -= 1
            for _row_rank, finish_cycle, finish_season, method in chosen:
                key = (item, finish_cycle, finish_season)
                grouped[province][key] += 1
                placed_methods[method] += 1

    rows_out = []
    for province in sorted(grouped):
        for (item, finish_cycle, finish_season), count in sorted(
            grouped[province].items(),
            key=lambda item: (item[0][0], item[0][1], SEASONS.index(item[0][2]) if item[0][2] in SEASONS else -1),
        ):
            entry = {
                "province": province,
                "type": item,
                "cycle": finish_cycle,
                "count": count,
            }
            if finish_season:
                entry["season"] = finish_season
            rows_out.append(entry)
    building_doc = {
        "seasons": SEASONS,
        "rows": rows_out,
    }
    (ROOT / "data" / "building_seasons.json").write_text(
        json.dumps(building_doc, indent=1) + "\n",
        encoding="utf-8",
    )

    cycle6 = load_json(HISTORY / "cycle-6.json")
    spring_ids = spring_cycle6_provinces(ledger, cycle6.get("transfers") or [])
    spring_rows = []
    winter_rows = []
    for row in cycle6.get("transfers") or []:
        if int(row["province"]) in spring_ids:
            spring_rows.append(row)
        else:
            winter_rows.append(row)
    cycle6["transfers"] = winter_rows
    cycle6["season"] = "Winter"
    cycle6["label"] = "Cycle 6, Winter"
    write_json(HISTORY / "cycle-6.json", cycle6)
    write_json(
        HISTORY / "cycle-6-spring.json",
        {
            "id": "cycle-6-spring",
            "cycle": 6,
            "season": "Spring",
            "label": "Cycle 6, Spring",
            "transfers": spring_rows,
        },
    )

    for cycle in (1, 2, 3, 4, 5, 7):
        path = HISTORY / f"cycle-{cycle}.json"
        path.write_text(stamp_winter(path.read_text(encoding="utf-8"), cycle), encoding="utf-8")

    for cycle in range(1, 8):
        for season in SEASONS:
            if cycle == 6 and season == "Spring":
                continue
            if season == "Winter":
                continue
            name = f"cycle-{cycle}-{season.lower()}"
            write_json(
                HISTORY / f"{name}.json",
                {
                    "id": name,
                    "cycle": cycle,
                    "season": season,
                    "label": f"Cycle {cycle}, {season}",
                },
            )

    index = ["cycle-0.json"]
    for cycle in range(1, 8):
        for season in ("spring", "summer", "autumn"):
            index.append(f"cycle-{cycle}-{season}.json")
        index.append(f"cycle-{cycle}.json")
    (HISTORY / "index.json").write_text(json.dumps(index, indent=1) + "\n", encoding="utf-8")

    after = [load_json(HISTORY / name) for name in index]
    running = []
    after_at = {}
    for snap in after:
        running.append(snap)
        if snap.get("season") in (None, "Winter"):
            after_at[int(snap.get("cycle") or 0)] = state_key(fold_state(running))
    for cycle, expected in enumerate(before_at):
        if after_at.get(cycle) != expected:
            fail(f"cycle {cycle} end state does not match the previous snapshot")

    total = sum(row["count"] for row in rows_out)
    if total != 1536:
        fail(f"building total is {total}, expected 1536")
    by_season = Counter()
    for row in rows_out:
        by_season[(row["cycle"], row.get("season") or "Start")] += row["count"]
    print(f"buildings {total}")
    print(f"sheet methods {dict(methods)}")
    print(f"placed methods {dict(placed_methods)}")
    print(f"unknown fills {unknown}")
    print(f"cycle 6 spring transfers {len(spring_rows)} winter transfers {len(winter_rows)}")
    print("building finishes by cycle and season")
    for cycle in range(0, 8):
        parts = []
        for season in ["Start"] + SEASONS:
            count = by_season.get((cycle, season), 0)
            if count:
                parts.append(f"{season}={count}")
        if parts:
            print(f"  C{cycle}: {', '.join(parts)}")


if __name__ == "__main__":
    main()
