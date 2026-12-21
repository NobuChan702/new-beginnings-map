"""NPC state, building import, and experience checks.

Game exports stay outside the repository. The commands read them from the
private ledger directory or from an explicit path that is refused when it
resolves inside the working tree. Fixtures in tests/ are not a campaign.
"""

from __future__ import annotations

import csv
import hashlib
import re
from datetime import datetime
from pathlib import Path

import asset_ledger
import build_queue
import name_key
import private_ledger
import province_counts
import season_clock

STOCKS = ("gold", "food", "timber", "iron", "manpower")
TECH_LEVELS = ("arms", "sail", "crown", "craft", "lore")
ECONOMY_FIELDS = (
    "nation",
    "tier",
    "provinces",
    "inc_gold",
    "inc_food",
    "inc_timber",
    "inc_iron",
    "inc_manpower",
    "upk_gold",
    "upk_food",
    "starting_force_manpower",
    "stock_gold",
    "stock_food",
    "stock_timber",
    "stock_iron",
    "stock_manpower",
    "upk_timber",
    "upk_iron",
    "upk_manpower",
    "net_gold",
    "net_food",
    "net_timber",
    "net_iron",
    "net_manpower",
    "manpower_cap",
    "prelaunch_gold",
    "prelaunch_food",
    "prelaunch_timber",
    "prelaunch_iron",
    "prelaunch_manpower",
)
BUILDING_CANON = {
    "mine": "Mine",
    "market": "Market",
    "lumber camp": "Lumber Camp",
    "farm": "Farm",
    "road": "Road",
    "port": "Port",
    "university": "University",
    "fort": "Fort",
    "guildhall": "Guildhall",
    "print shop": "Print Shop",
    "scriptorium": "Scriptorium",
}
XP_TIERS = {"green": "Green", "seasoned": "Seasoned", "veteran": "Veteran", "elite": "Elite"}
# Used only when cycles.csv cannot be read. High enough that a later cycle
# does not go stale every week while the campaign is still in single digits.
CYCLE_BUILT_FALLBACK_MAX = 99
XP_FORCES = {"standing army": "Standing Army", "home fleet": "Home Fleet"}
XP_NOTE = (
    "Checks that entries exist. Does not compute XP amounts. "
    "The war sheet has no fought, won, or decisive columns."
)
EMPTY_ACTIVITY = "No spend / No research / No builds this cycle"

_SEASON_WORD = r"Spring|Summer|Autumn|Winter|Opening"
_COMPLETION_RE = re.compile(rf"(?i)completes end of\s+({_SEASON_WORD})\s+(\d{{3,4}})\b")
_ORDERED_RE = re.compile(rf"(?i)ordered\s+({_SEASON_WORD})\s+C(\d+)\b")
_ORDERED_REV_RE = re.compile(rf"(?i)ordered\s+C(\d+)\s+({_SEASON_WORD})\b")
_SETTLEMENT_RE = re.compile(r"(?i)ordered\s+C(\d+)\s+settlement\b")
_DATE_RE = re.compile(
    r"(?i)\b(\d{1,2})\s+"
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+(\d{4})\b"
)
_ISO_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_MAKEUP_RE = re.compile(r"(?i)\bC(\d+)\s+makeup step\b")
_PARTY_RE = re.compile(r"\s*(?:,|;|\+|\band\b)\s*", re.IGNORECASE)
_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


def parse_int(value, where: str) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{where} must be an integer")
    if isinstance(value, int):
        return value
    text = str(value).strip().replace(",", "")
    if not text:
        raise ValueError(f"{where} must be an integer")
    sign = 1
    if text[0] in "+-":
        sign = -1 if text[0] == "-" else 1
        text = text[1:]
    if not text.isdigit():
        raise ValueError(f"{where} must be an integer, got {value!r}")
    return sign * int(text)


def parse_float(value, where: str) -> float:
    text = str(value).strip().replace(",", "")
    if not text:
        raise ValueError(f"{where} must be a number")
    try:
        number = float(text)
    except ValueError as err:
        raise ValueError(f"{where} must be a number, got {value!r}") from err
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"{where} must be a number, got {value!r}")
    return number


def format_number(value: float | int) -> str:
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return format(value, "f").rstrip("0").rstrip(".")
    return str(value)


def cycle_from_year(clock: dict, year: int) -> int:
    """Year 1100 is cycle 1. Later years step one cycle each, from season_clock.json."""
    cycle = int(year) - int(clock["cycle_1_year"]) + 1
    if cycle < 1:
        raise ValueError(f"year {year} is before cycle 1 ({clock['cycle_1_year']})")
    return cycle


def _prefix_col(header: list[str], prefix: str) -> int:
    for index, cell in enumerate(header):
        if cell == prefix or cell.startswith(prefix + "_"):
            return index
    raise ValueError(f"missing column {prefix}")


def _column(header: list[str], *names: str) -> int:
    options = set(names)
    for index, cell in enumerate(header):
        if cell in options:
            return index
    raise ValueError(f"missing column {names[0]}")


def _skip_title(rows: list[list[str]], first_key: str, label: str) -> list[list[str]]:
    """Drop one leading title row when its first cell is not the header."""
    if not rows:
        raise ValueError(f"{label} has no rows")
    if name_key.header_key(rows[0][0]) != first_key:
        rows = rows[1:]
    if not rows or name_key.header_key(rows[0][0]) != first_key:
        raise ValueError(f"{label} header must start with {first_key}")
    return rows


def _find_header(rows: list[list[str]], first_key: str, label: str) -> tuple[list[str], list[list[str]]]:
    for index, row in enumerate(rows[:6]):
        if row and name_key.header_key(row[0]) == first_key:
            header = [name_key.header_key(cell) for cell in row]
            return header, rows[index + 1 :]
    raise ValueError(f"{label} header was not found")


def activity_flag(cell: str) -> bool:
    """True for 1, yes, or true. Blank, 0, and no are false."""
    return str(cell).strip().casefold() in {"1", "y", "yes", "true", "t"}


def _optional_cell(header: list[str], row: list[str], name: str) -> str:
    if name not in header:
        return ""
    index = header.index(name)
    if index >= len(row):
        return ""
    return row[index].strip()


def parse_economy(path: Path) -> list[dict]:
    rows = name_key.read_table(path)
    header = [name_key.header_key(cell) for cell in rows[0]]
    missing = [name for name in ECONOMY_FIELDS if name not in header]
    if missing:
        raise ValueError(f"{path.name} is missing {', '.join(missing)}")
    at = {name: header.index(name) for name in ECONOMY_FIELDS}
    found = []
    seen: set[str] = set()
    for number, row in enumerate(rows[1:], start=2):
        if len(row) <= max(at.values()):
            raise ValueError(f"{path.name}:{number} is short")
        nation = row[at["nation"]].strip()
        if not nation:
            continue
        marker = name_key.normalize_name(nation)
        if marker in seen:
            raise ValueError(f"{path.name}:{number} lists {nation} twice")
        seen.add(marker)
        tier = name_key._canon_tier(row[at["tier"]], f"{path.name}:{number}")
        record = {"nation": nation, "tier": tier, "line": number}
        for name in ECONOMY_FIELDS:
            if name in {"nation", "tier"}:
                continue
            record[name] = parse_int(row[at[name]], f"{path.name}:{number} {name}")
        cycle_cell = _optional_cell(header, row, "cycle")
        record["cycle"] = None if cycle_cell == "" else parse_int(cycle_cell, f"{path.name}:{number} cycle")
        record["status"] = _optional_cell(header, row, "status")
        record["activity"] = {
            "spend": activity_flag(_optional_cell(header, row, "spend")),
            "research": activity_flag(_optional_cell(header, row, "research")),
            "builds": activity_flag(_optional_cell(header, row, "builds")),
        }
        found.append(record)
    return found


def _resource_row(header: list[str], row: list[str], number: int, label: str) -> dict:
    nation_at = _column(header, "nation")
    nation = row[nation_at].strip() if len(row) > nation_at else ""
    if not nation:
        raise ValueError(f"{label}:{number} needs a nation")
    stocks = {}
    for name in STOCKS:
        stocks[name] = parse_int(row[_column(header, name)], f"{label}:{number} {name}")
    return {"nation": nation, "stocks": stocks, "line": number}


def parse_resources(path: Path) -> list[dict]:
    """Resources tab: optional title row, then Nation,Gold,Food,Timber,Iron,Manpower."""
    rows = _skip_title(name_key.read_table(path), "nation", path.name)
    header = [name_key.header_key(cell) for cell in rows[0]]
    for name in ("nation", *STOCKS):
        if name not in header:
            raise ValueError(f"{path.name} is missing {name}")
    found = []
    seen: set[str] = set()
    for number, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        record = _resource_row(header, row, number, path.name)
        marker = name_key.normalize_name(record["nation"])
        if marker in seen:
            raise ValueError(f"{path.name} lists {record['nation']} twice")
        seen.add(marker)
        found.append(record)
    return found


def parse_tech(path: Path) -> list[dict]:
    """Muse npc_tech.csv, or a Tech tab export with a title row and Focus Track."""
    rows = _skip_title(name_key.read_table(path), "nation", path.name)
    header = [name_key.header_key(cell) for cell in rows[0]]
    if "nation" not in header:
        raise ValueError(f"{path.name} needs a nation column")
    for name in TECH_LEVELS:
        if name not in header:
            raise ValueError(f"{path.name} is missing {name}")
    focus_at = next((index for index, cell in enumerate(header) if cell == "focus" or cell.startswith("focus_track")), None)
    if focus_at is None:
        raise ValueError(f"{path.name} needs a focus column")
    bank_at = {name: header.index(f"bank_{name}") for name in TECH_LEVELS if f"bank_{name}" in header}
    personality_at = header.index("personality") if "personality" in header else None
    start_at = header.index("start_lore") if "start_lore" in header else None
    found = []
    seen: set[str] = set()
    for number, row in enumerate(rows[1:], start=2):
        if len(row) <= header.index("nation") or not row[header.index("nation")].strip():
            continue
        nation = row[header.index("nation")].strip()
        marker = name_key.normalize_name(nation)
        if marker in seen:
            raise ValueError(f"{path.name} lists {nation} twice")
        seen.add(marker)
        levels = {}
        for name in TECH_LEVELS:
            levels[name] = parse_int(row[header.index(name)], f"{path.name}:{number} {name}")
        banks = None
        if bank_at:
            banks = {}
            for name, index in bank_at.items():
                cell = row[index] if index < len(row) else ""
                banks[name] = 0.0 if not str(cell).strip() else parse_float(cell, f"{path.name}:{number} bank_{name}")
        focus = row[focus_at].strip().casefold() if focus_at < len(row) else ""
        personality = None
        if personality_at is not None and personality_at < len(row):
            personality = row[personality_at].strip()
        start_lore = None
        if start_at is not None and start_at < len(row) and str(row[start_at]).strip():
            start_lore = parse_int(row[start_at], f"{path.name}:{number} start_lore")
        found.append(
            {
                "nation": nation,
                "levels": levels,
                "banks": banks,
                "focus": focus,
                "personality": personality,
                "start_lore": start_lore,
                "line": number,
            }
        )
    return found


def _month_number(token: str) -> int:
    return _MONTHS[token.casefold()[:3]]


def _order_from_date(status: str, clock: dict, where: str) -> tuple[tuple[int, str], str] | None:
    iso = _ISO_RE.search(status)
    if iso:
        stamp = iso.group(1)
    else:
        found = _DATE_RE.search(status)
        if not found:
            return None
        day = int(found.group(1))
        month = _month_number(found.group(2))
        year = int(found.group(3))
        try:
            stamp = datetime(year, month, day).date().isoformat()
        except ValueError as err:
            raise ValueError(f"{where} has a bad date") from err
    fields = build_queue.moment_fields(season_clock.parse_when(stamp, clock), clock)
    return (int(fields["cycle"]), str(fields["season"])), stamp


def parse_status_timing(status: str, clock: dict, where: str) -> dict:
    """Order and stated completion live only in the status text.

    A calendar date is the order moment. 'C5 makeup step' is not, because that
    label can name an earlier cycle than the date. 'ordered C5 settlement'
    is Winter of that cycle, the winter settlement.
    """
    order = None
    order_source = ""
    date = ""
    dated = _order_from_date(status, clock, where)
    if dated is not None:
        order, date = dated
        order_source = "date"
    else:
        match = _ORDERED_RE.search(status) or None
        rev = _ORDERED_REV_RE.search(status)
        settlement = _SETTLEMENT_RE.search(status)
        if match:
            season = season_clock.canonical_season(clock, match.group(1))
            order = (int(match.group(2)), season)
            order_source = "ordered"
        elif rev:
            season = season_clock.canonical_season(clock, rev.group(2))
            order = (int(rev.group(1)), season)
            order_source = "ordered"
        elif settlement:
            order = (int(settlement.group(1)), season_clock.canonical_season(clock, "Winter"))
            order_source = "settlement"
    stated = None
    completion = _COMPLETION_RE.search(status)
    if completion:
        season = season_clock.canonical_season(clock, completion.group(1))
        year = int(completion.group(2))
        stated = {"cycle": cycle_from_year(clock, year), "season": season, "year": year}
    makeup = _MAKEUP_RE.search(status)
    return {
        "order": order,
        "order_source": order_source,
        "date": date,
        "stated": stated,
        "makeup_cycle": int(makeup.group(1)) if makeup else None,
    }


def status_kind(status: str) -> str:
    text = status.strip().casefold()
    if text.startswith("void"):
        return "void"
    if text.startswith("active"):
        return "active"
    if text.startswith("building"):
        return "building"
    if text.startswith("built"):
        return "built"
    raise ValueError(f"status {status!r} must start with active, building, built, or VOID")


def building_location(province: str, sector: str) -> str:
    parts = []
    if sector.strip():
        parts.append(f"sector {sector.strip()}")
    if province.strip():
        parts.append(f"province {province.strip()}")
    return ", ".join(parts) if parts else "unspecified"


def building_source_key(nation: str, province: str, sector: str, building: str, cycle_built: int, status: str) -> str:
    """Stable id for one sheet row. A later import of the same row is skipped."""
    payload = "\n".join(
        [
            " ".join(nation.split()),
            province.strip(),
            sector.strip(),
            building.strip(),
            str(int(cycle_built)),
            " ".join(status.split()),
        ]
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return f"buildings:{digest}"


def max_cycle_built(buildings_path: Path) -> int:
    """Highest cycle_built the buildings sheet may carry.

    Prefer the latest cycle recorded in cycles.csv so the cap advances with
    the campaign. When that file is missing or unreadable, use a high bound.
    """
    path = Path(buildings_path).expanduser()
    try:
        path = path.resolve()
    except OSError:
        path = path.absolute()
    seen: set[Path] = set()
    for folder in (path.parent, *path.parents):
        for candidate in (
            folder / "cycles.csv",
            folder / "state" / "cycles.csv",
            folder / "reconciliation" / "state" / "cycles.csv",
        ):
            if candidate in seen or not candidate.is_file():
                continue
            seen.add(candidate)
            cycles: list[int] = []
            try:
                with candidate.open(encoding="utf-8-sig", newline="") as handle:
                    for row in csv.DictReader(handle):
                        raw = str(row.get("cycle") or "").strip()
                        try:
                            cycles.append(int(raw))
                        except ValueError:
                            continue
            except OSError:
                continue
            if cycles:
                return max(cycles)
    return CYCLE_BUILT_FALLBACK_MAX


def parse_buildings(path: Path, clock: dict) -> list[dict]:
    """buildings-current.csv. Extra unquoted commas in status are joined back."""
    rows = name_key.read_table(path)
    header = [name_key.header_key(cell) for cell in rows[0]]
    expected = ["nation", "province", "sector_id", "building", "cycle_built", "status"]
    if header[:6] != expected:
        raise ValueError(f"{path.name} header must be {','.join(expected)}")
    cycle_max = max_cycle_built(path)
    found = []
    for number, row in enumerate(rows[1:], start=2):
        if len(row) < 6:
            raise ValueError(f"{path.name}:{number} is short: {row!r}")
        if len(row) > 6:
            row = row[:5] + [",".join(row[5:])]
        nation = row[0].strip()
        province = row[1].strip()
        sector = row[2].strip()
        raw_building = row[3].strip()
        status = row[5].strip()
        if not nation:
            raise ValueError(f"{path.name}:{number} needs a nation")
        canon = BUILDING_CANON.get(raw_building.casefold())
        if canon is None:
            known = ", ".join(BUILDING_CANON.values())
            raise ValueError(f"{path.name}:{number} building {raw_building!r} is not one of {known}")
        cycle_built = parse_int(row[4], f"{path.name}:{number} cycle_built")
        if cycle_built < 0 or cycle_built > cycle_max:
            raise ValueError(
                f"{path.name}:{number} cycle_built {cycle_built} is outside 0 to {cycle_max}"
            )
        kind = status_kind(status)
        timing = parse_status_timing(status, clock, f"{path.name}:{number}")
        found.append(
            {
                "line": number,
                "nation": nation,
                "province": province,
                "sector_id": sector,
                "building": canon,
                "cycle_built": cycle_built,
                "status": status,
                "status_kind": kind,
                "order": timing["order"],
                "order_source": timing["order_source"],
                "date": timing["date"],
                "stated": timing["stated"],
                "makeup_cycle": timing["makeup_cycle"],
                "location": building_location(province, sector),
                "source_key": building_source_key(nation, province, sector, canon, cycle_built, status),
            }
        )
    return found


def completion_flags(row: dict, table: dict, clock: dict) -> list[str]:
    """Sheet completions that break the class table. The text is not rewritten."""
    reasons = []
    order = row["order"]
    stated = row["stated"]
    if order and stated:
        order_key = build_queue.season_key(order[0], order[1], clock)
        stated_key = build_queue.season_key(stated["cycle"], stated["season"], clock)
        if stated_key < order_key:
            reasons.append(
                f"stated completion end of {stated['season']} {stated['year']} is earlier than the order "
                f"Cycle {order[0]} {order[1]}"
            )
        try:
            expected = build_queue.finish_for(order[0], order[1], row["building"], table, clock)
        except ValueError as err:
            reasons.append(str(err))
            expected = None
        if expected is not None:
            expected_key = build_queue.season_key(expected["cycle"], expected["season"], clock)
            if stated_key != expected_key:
                reasons.append(
                    f"stated completion end of {stated['season']} {stated['year']} does not match the "
                    f"{expected['timing']} rule (end of {expected['season']} {expected['year']})"
                )
    if order and row["cycle_built"] != order[0]:
        reasons.append(
            f"cycle_built is {row['cycle_built']} but the status places the order in Cycle {order[0]} {order[1]}"
        )
    if row["makeup_cycle"] is not None and order and row["makeup_cycle"] != order[0]:
        reasons.append(
            f"status says C{row['makeup_cycle']} makeup step but the order is Cycle {order[0]} {order[1]}"
        )
    return reasons


def split_parties(cell: str) -> list[str]:
    parts = _PARTY_RE.split(str(cell).strip())
    return [part.strip() for part in parts if part.strip()]


def parse_started(text: str, clock: dict) -> tuple[int | None, int | None, str | None]:
    match = re.search(r"(?i)\bcycle\s+(\d+)(?:\s*\((\d{4})\))?", text)
    if not match:
        return None, None, f"could not read a cycle from {text!r}"
    cycle = int(match.group(1))
    year = int(match.group(2)) if match.group(2) else None
    warning = None
    if year is not None:
        expected = season_clock.year_of(clock, cycle)
        if year != expected:
            warning = (
                f"{text.strip()!r} says Cycle {cycle} ({year}); "
                f"year {year} is cycle {cycle_from_year(clock, year)} on the season clock"
            )
    return cycle, year, warning


def parse_ended_cycle(status: str, clock: dict) -> int | None:
    text = " ".join(status.split())
    match = re.search(r"(?i)\bended\b\s+(spring|summer|autumn|winter)\s+(\d{4})\b", text)
    if match:
        return cycle_from_year(clock, int(match.group(2)))
    match = re.search(r"(?i)\bended\b(?:\s+cycle)?\s+c(\d+)\b", text)
    if match:
        return int(match.group(1))
    match = re.search(r"(?i)\bended\b\s+cycle\s+(\d+)\b", text)
    if match:
        return int(match.group(1))
    return None


def _repair_war_header(row: list[str]) -> list[str]:
    """Join an unquoted comma inside 'War Score (0–100%, attacker's view)'."""
    repaired = []
    index = 0
    while index < len(row):
        cell = row[index]
        nxt = row[index + 1] if index + 1 < len(row) else ""
        if "score" in cell.casefold() and "attacker" in nxt.casefold():
            repaired.append(f"{cell},{nxt}")
            index += 2
            continue
        repaired.append(cell)
        index += 1
    return repaired


def parse_wars(path: Path, clock: dict) -> tuple[list[dict], list[str]]:
    """Wars tab: a note row, then the header. Score stays a fraction from 0 to 1.

    The score header contains a comma. A quoted export is one cell. An unquoted
    comma is joined back so the Status column stays aligned with the data.
    """
    table = name_key.read_table(path)
    for index, row in enumerate(table[:6]):
        if row and name_key.header_key(row[0]) == "war_name":
            table[index] = _repair_war_header(row)
            break
    header, body = _find_header(table, "war_name", path.name)
    name_at = _column(header, "war_name")
    attack_at = _prefix_col(header, "attackers")
    defend_at = _prefix_col(header, "defenders")
    started_at = _prefix_col(header, "started")
    score_at = _prefix_col(header, "war_score")
    status_at = _column(header, "status")
    warnings = []
    found = []
    for number, row in enumerate(body, start=2):
        if not any(cell.strip() for cell in row):
            continue
        if len(row) <= max(name_at, attack_at, defend_at, started_at, score_at, status_at):
            raise ValueError(f"{path.name}:{number} is short")
        if not row[name_at].strip():
            continue
        status = row[status_at].strip()
        kind = status.split()[0].casefold() if status else ""
        if kind not in {"ongoing", "ended", "declared"}:
            raise ValueError(f"{path.name}:{number} status {status!r} must start with Ongoing, Ended, or Declared")
        started_text = row[started_at].strip() if len(row) > started_at else ""
        started_cycle, started_year, warning = parse_started(started_text, clock)
        if warning:
            warnings.append(f"{row[name_at].strip()}: {warning}")
        score_cell = row[score_at].strip() if len(row) > score_at else ""
        score = parse_float(score_cell, f"{path.name}:{number} score") if score_cell else None
        if score is not None and (score < 0 or score > 1):
            warnings.append(f"{row[name_at].strip()}: score {score} is outside 0 to 1 and was left as written")
        found.append(
            {
                "name": row[name_at].strip(),
                "attackers": split_parties(row[attack_at] if len(row) > attack_at else ""),
                "defenders": split_parties(row[defend_at] if len(row) > defend_at else ""),
                "started_cycle": started_cycle,
                "started_year": started_year,
                "started_text": started_text,
                "score": score,
                "status": status,
                "status_kind": kind,
                "ended_cycle": parse_ended_cycle(status, clock),
                "line": number,
            }
        )
    return found, warnings


def war_in_cycle(war: dict, cycle: int) -> bool:
    """Ongoing wars, wars that ended in the cycle, and wars that started in the cycle."""
    if war["status_kind"] == "ongoing":
        return True
    if war["started_cycle"] == cycle:
        return True
    if war["status_kind"] == "ended" and war["ended_cycle"] == cycle:
        return True
    return False


def _banner_row(row: list[str]) -> bool:
    filled = [index for index, cell in enumerate(row) if str(cell).strip()]
    return filled == [] or filled == [0]


def parse_experience(path: Path) -> list[dict]:
    """Experience Ledger export. Row 2 is a rules banner when only column A is filled."""
    rows = name_key.read_table(path)
    header = [name_key.header_key(cell) for cell in rows[0]]
    if not header or header[0] != "nation":
        raise ValueError(f"{path.name} header must start with Nation")
    for name in ("nation", "force", "xp", "tier", "updated"):
        if name not in header:
            raise ValueError(f"{path.name} is missing {name}")
    notes_at = next((index for index, cell in enumerate(header) if "note" in cell or cell.startswith("gains")), None)
    if notes_at is None:
        raise ValueError(f"{path.name} is missing a notes column")
    general_xp_at = header.index("general_xp") if "general_xp" in header else None
    general_tier_at = header.index("general_tier") if "general_tier" in header else None
    found = []
    for number, row in enumerate(rows[1:], start=2):
        if _banner_row(row):
            continue
        if len(row) <= max(header.index("force"), header.index("xp"), header.index("tier")):
            raise ValueError(f"{path.name}:{number} is short")
        nation = row[header.index("nation")].strip()
        force_raw = row[header.index("force")].strip()
        if not nation or not force_raw:
            raise ValueError(f"{path.name}:{number} needs a nation and a force")
        force = XP_FORCES.get(force_raw.casefold())
        if force is None:
            raise ValueError(f"{path.name}:{number} force {force_raw!r} must be Standing Army or Home Fleet")
        tier_raw = row[header.index("tier")].strip() if len(row) > header.index("tier") else ""
        tier = XP_TIERS.get(tier_raw.casefold())
        if tier is None:
            raise ValueError(f"{path.name}:{number} tier {tier_raw!r} must be Green, Seasoned, Veteran, or Elite")
        general_tier = ""
        if general_tier_at is not None and general_tier_at < len(row) and row[general_tier_at].strip():
            general_tier = XP_TIERS.get(row[general_tier_at].strip().casefold())
            if general_tier is None:
                raise ValueError(f"{path.name}:{number} general tier {row[general_tier_at]!r} is not a known tier")
        general_xp = None
        if general_xp_at is not None and general_xp_at < len(row) and str(row[general_xp_at]).strip():
            general_xp = parse_float(row[general_xp_at], f"{path.name}:{number} general xp")
        found.append(
            {
                "nation": nation,
                "force": force,
                "xp": parse_float(row[header.index("xp")], f"{path.name}:{number} xp"),
                "tier": tier,
                "general_xp": general_xp,
                "general_tier": general_tier,
                "updated": row[header.index("updated")].strip() if len(row) > header.index("updated") else "",
                "notes": row[notes_at].strip() if notes_at < len(row) else "",
                "line": number,
            }
        )
    return found


def _training_re(cycle: int) -> re.Pattern[str]:
    number = int(cycle)
    return re.compile(rf"(?i)(?:training\s+c{number}(?!\d)|c{number}(?!\d)\s+training)")


def _references_cycle(text: str, cycle: int, year: int) -> bool:
    if re.search(rf"(?i)\bC{int(cycle)}(?!\d)", text):
        return True
    return re.search(rf"\b{int(year)}\b", text) is not None


def _note_chunks(notes: str) -> list[str]:
    if not str(notes).strip():
        return []
    return [chunk.strip() for chunk in re.split(r"\s*·\s*", notes) if chunk.strip()]


def _chunk_is_battle(chunk: str, cycle: int, year: int) -> bool:
    """A training entry mentions the cycle and is not a battle-XP entry."""
    if not _references_cycle(chunk, cycle, year):
        return False
    pattern = _training_re(cycle)
    if not pattern.search(chunk):
        return True
    leftover = pattern.sub(" ", chunk)
    return _references_cycle(leftover, cycle, year)


def row_has_battle(row: dict, cycle: int, year: int) -> bool:
    for chunk in _note_chunks(row.get("notes") or ""):
        if _chunk_is_battle(chunk, cycle, year):
            return True
    updated = str(row.get("updated") or "")
    return bool(updated and _chunk_is_battle(updated, cycle, year))


def row_has_training(row: dict, cycle: int) -> bool:
    blob = f"{row.get('notes') or ''}\n{row.get('updated') or ''}"
    return _training_re(cycle).search(blob) is not None


def _lump_match(order: dict, token: str) -> bool:
    if str(order.get("id") or "").startswith(token):
        return True
    source = str(order.get("source") or "")
    return bool(source) and (source == token or source.startswith(token))


def import_buildings(
    ledger: Path,
    data_dir: Path,
    buildings: Path,
    *,
    dry_run: bool = False,
    only_status: str | None = None,
    nation: str | None = None,
    supersede_lump: str | None = None,
    world: dict | None = None,
    strict: bool = False,
) -> str:
    """Append sheet rows to the private queue. Old lines are not rewritten."""
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    table = build_queue.load_classes(data_dir)
    resolver = name_key.load_resolver(ledger, data_dir, world=world)
    rows = parse_buildings(buildings, clock)
    only = only_status.strip().casefold() if only_status else ""
    if only and only not in {"building", "active", "built"}:
        raise ValueError("--only-status must be building, active, or built")
    want = None
    if nation not in (None, ""):
        want = resolver.resolve(nation)
        if want.via == "ambiguous":
            raise ValueError(f"{nation} matches {' and '.join(want.ambiguous)}; not guessing")
        if not want.key:
            raise ValueError("--nation is empty")
    path = ledger / private_ledger.BUILDS_NAME
    existing = private_ledger.read_jsonl(path)
    known_sources = {
        str(row.get("source") or "")
        for row in existing
        if str(row.get("kind") or "").casefold() == "order" and str(row.get("source") or "").startswith("buildings:")
    }
    imported: list[dict] = []
    skipped_existing = []
    skipped_void = []
    flagged = []
    assumed = []
    not_imported = []
    unresolved = []
    for row in rows:
        hit = resolver.resolve(row["nation"])
        if want is not None and hit.key != want.key:
            continue
        if hit.via in {"unresolved", "ambiguous"}:
            unresolved.append({"name": row["nation"], "via": hit.via, "where": "buildings"})
        if row["status_kind"] == "void":
            skipped_void.append(row | {"display": hit.label})
            continue
        if only and row["status_kind"] != only:
            continue
        order = row["order"]
        assumed_reason = ""
        if order is None:
            if row["status_kind"] in {"active", "built"}:
                cycle = row["cycle_built"] if row["cycle_built"] >= 1 else 1
                order = (cycle, "Winter")
                assumed_reason = (
                    f"status has no order season; placed at Winter of cycle {cycle} from cycle_built {row['cycle_built']}"
                )
            else:
                why = "makeup step has no date" if row["makeup_cycle"] is not None else "status has no order season"
                not_imported.append({**row, "display": hit.label, "reason": why})
                continue
        try:
            build_queue.finish_for(order[0], order[1], row["building"], table, clock)
        except ValueError as err:
            not_imported.append({**row, "display": hit.label, "reason": str(err)})
            continue
        reasons = completion_flags({**row, "order": order if row["order"] else None}, table, clock)
        # completion_flags uses the parsed order, not the assumed Winter.
        if reasons:
            flagged.append({"display": hit.label, "building": row["building"], "location": row["location"], "status": row["status"], "reasons": reasons})
        if row["source_key"] in known_sources:
            skipped_existing.append(row | {"display": hit.label})
            continue
        known_sources.add(row["source_key"])
        if assumed_reason:
            assumed.append({"display": hit.label, "building": row["building"], "reason": assumed_reason})
        imported.append(
            {
                "hit": hit,
                "row": row,
                "order": order,
                "assumed": assumed_reason,
                "complete": row["status_kind"] in {"active", "built"},
            }
        )
    cancels = []
    lump = (supersede_lump or "").strip()
    if lump:
        if not imported:
            pass
        else:
            orders, warnings = build_queue.load_orders(ledger, data_dir, None)
            for warning in warnings:
                build_queue.eprint(warning)
            for order in orders:
                if order["status"] == "open" and _lump_match(order, lump):
                    cancels.append(order)
    memory = list(existing)
    planned = []
    for order in cancels:
        record = {
            "id": order["id"],
            "kind": "cancel",
            "note": "superseded by buildings-current import",
        }
        planned.append(record)
        memory.append(record)
    for item in imported:
        ident = private_ledger.next_id(memory, "b")
        row = item["row"]
        hit = item["hit"]
        cycle, season = item["order"]
        record = {
            "id": ident,
            "kind": "order",
            "nation": hit.label,
            "item": row["building"],
            "qty": 1,
            "location": row["location"],
            "cycle": cycle,
            "season": season,
            "note": row["status"],
            "source": row["source_key"],
            "sheet_cycle": row["cycle_built"],
        }
        if row["date"]:
            record["date"] = row["date"]
        planned.append(record)
        memory.append(record)
        item["id"] = ident
        item["record"] = record
        if item["complete"]:
            mark = {"id": ident, "kind": "complete", "note": f"imported as {row['status_kind']}"}
            planned.append(mark)
            memory.append(mark)
    import ledger_checks

    overlap_report = ledger_checks.check_buildings(ledger, data_dir, buildings, world=world)
    for line in ledger_checks.overlap_warnings(overlap_report["overlaps"]):
        build_queue.eprint(line)
    refused = bool(strict and overlap_report["failed"])
    if not dry_run and not refused:
        for record in planned:
            private_ledger.append_jsonl(path, record)
    text = _format_import(
        imported,
        skipped_existing,
        skipped_void,
        flagged,
        assumed,
        not_imported,
        cancels,
        unresolved,
        lump,
        dry_run or refused,
        table,
        clock,
    )
    if overlap_report["failed"]:
        text += "\n" + ledger_checks.format_overlaps(overlap_report["overlaps"])
    if refused:
        text += "\nRefused: overlaps. Nothing was written."
    return text


def _format_import(
    imported,
    skipped_existing,
    skipped_void,
    flagged,
    assumed,
    not_imported,
    cancels,
    unresolved,
    lump,
    dry_run,
    table,
    clock,
) -> str:
    lines = []
    for item in imported:
        record = item["record"]
        done = build_queue.finish_for(record["cycle"], record["season"], record["item"], table, clock)
        lines.append(
            build_queue.order_line(
                {
                    "id": record["id"],
                    "nation": record["nation"],
                    "item": record["item"],
                    "qty": 1,
                    "location": record["location"],
                    "cycle": record["cycle"],
                    "season": record["season"],
                    "note": record["note"],
                    "finish_cycle": done["cycle"],
                    "finish_season": done["season"],
                    "finish_year": done["year"],
                    "finish_end": done["end"],
                }
            )
        )
        lines.append(f"class {done['timing']}")
        if item["complete"]:
            lines.append(f"{record['id']}\tcompleted\timported as {item['row']['status_kind']}")
    lines.append(f"Imported {len(imported)}.")
    lines.append(f"Skipped {len(skipped_existing)} already imported.")
    lines.append(f"Skipped VOID {len(skipped_void)}.")
    if skipped_void:
        lines.append("Skipped VOID:")
        for row in skipped_void:
            lines.append(f"{row['display']}\t{row['building']}\t{row['status']}")
    lines.append(f"Flagged {len(flagged)}.")
    if flagged:
        lines.append("Flagged (sheet completion left as written):")
        for row in flagged:
            lines.append(f"{row['display']}\t{row['building']}\t{row['location']}\t{'; '.join(row['reasons'])}")
    if assumed:
        lines.append("Assumed season:")
        for row in assumed:
            lines.append(f"{row['display']}\t{row['building']}\t{row['reason']}")
    if not_imported:
        lines.append("Not imported:")
        for row in not_imported:
            lines.append(f"{row['display']}\t{row['building']}\t{row['reason']}")
    if lump and not imported:
        lines.append("No rows imported, so lump orders were left open.")
    if cancels:
        lines.append("Cancelled lump:")
        for order in cancels:
            lines.append(f"{order['id']}\tcancel\t{order.get('source') or ''}")
    if unresolved:
        lines.append("Unresolved names:")
        for row in unresolved:
            lines.append(f"{row['name']}\t{row['via']}")
    if dry_run:
        lines.append("(dry-run: not writing)")
    return "\n".join(lines)


def _new_bundle(hit: name_key.NameHit) -> dict:
    return {
        "key": hit.key,
        "name": hit.label,
        "tier": hit.tier,
        "resolved": hit.resolved and hit.via != "ambiguous",
        "via": hit.via,
        "nation_id": hit.nation_id,
        "provinces_hint": hit.provinces,
        "economy": None,
        "stocks": None,
        "stocks_source": "none",
        "tech": None,
        "buildings": [],
        "wars": [],
        "spend": False,
        "research": False,
        "builds": False,
    }


def _touch(bundles: dict[str, dict], unresolved: list[dict], resolver: name_key.NameResolver, raw: str, where: str) -> name_key.NameHit:
    hit = resolver.resolve(raw)
    if hit.via in {"unresolved", "ambiguous"}:
        unresolved.append({"name": str(raw).strip(), "where": where, "via": hit.via, "matches": list(hit.ambiguous)})
    if not hit.key or hit.via == "ambiguous":
        return hit
    bundle = bundles.get(hit.key)
    if bundle is None:
        bundles[hit.key] = _new_bundle(hit)
    else:
        if hit.resolved and hit.display:
            bundle["name"] = hit.display
        if hit.tier and not bundle["tier"]:
            bundle["tier"] = hit.tier
        if hit.resolved:
            bundle["resolved"] = True
            bundle["nation_id"] = hit.nation_id or bundle["nation_id"]
    return hit


def _income_map(row: dict | None, prefix: str) -> dict | None:
    if row is None:
        return None
    return {name: row[f"{prefix}_{name}"] for name in STOCKS}


def _sheet_due(row: dict, cycle: int, season: str, table: dict, clock: dict) -> bool:
    """Due when the class table's finish is this season. A sheet date that breaks the rule does not move it."""
    if row["status_kind"] != "building" or not row["order"]:
        return False
    try:
        done = build_queue.finish_for(row["order"][0], row["order"][1], row["building"], table, clock)
    except ValueError:
        return False
    query = build_queue.season_key(cycle, season, clock)
    return build_queue.season_key(done["cycle"], done["season"], clock) == query


def _activity_cycle(row: dict) -> int | None:
    """The cycle the row was actually ordered in. A stale C label does not win over a date."""
    if row["status_kind"] == "void":
        return None
    if row["order"] is not None:
        return int(row["order"][0])
    return int(row["cycle_built"])


PLAYER_TIERS = {"minor", "regional", "major"}


def nation_class(tier: str) -> str:
    """NPC, player, or unclassified.

    A player tier is minor, regional, or major. A blank or any other tier is
    unclassified. ``control`` and ``player_nations`` are applied before this.
    """
    key = str(tier or "").strip().casefold()
    if key == "npc":
        return "npc"
    if key in PLAYER_TIERS:
        return "player"
    return "unclassified"


def classify_parts(ident: str, tier: str, control: str, player_keys: set[str]) -> tuple[str, str]:
    """Governance class and why.

    ``player_nations`` wins, then a non-blank control, then the tier rule.
    The basis is ``player_nations``, ``control``, or ``tier``.
    """
    if ident and ident in player_keys:
        return "player", "player_nations"
    folded = str(control or "").strip().casefold()
    if folded in {"player", "npc"}:
        return folded, "control"
    return nation_class(tier), "tier"


def resolve_player_nations(resolver: name_key.NameResolver, names: list[str]) -> tuple[set[str], list[str]]:
    """Exact keys after alias resolution. A near spelling matches nothing."""
    keys: set[str] = set()
    missed: list[str] = []
    for raw in names:
        text = str(raw).strip()
        if not text:
            continue
        hit = resolver.resolve(text)
        if hit.resolved and hit.key and hit.via != "ambiguous":
            keys.add(hit.key)
            continue
        missed.append(text)
    return keys, missed


def _classify_nations(
    resolver: name_key.NameResolver,
    economy_rows: list[dict],
    player_keys: set[str],
) -> dict:
    """Every nation_id_map row, plus economy rows that are not already in that map."""
    classes: dict[str, list[str]] = {"npc": [], "player": [], "unclassified": []}
    seen: set[str] = set()
    basis = {"control_npc": 0, "control_player": 0, "tier_fallback": 0, "player_nations_named": 0}

    def add(name: str, ident: str, tier: str, control: str) -> None:
        marker = ident or name_key.normalize_name(name)
        if not marker or marker in seen:
            return
        seen.add(marker)
        label = str(name).strip() or marker
        klass, why = classify_parts(marker, tier, control, player_keys)
        classes[klass].append(label)
        if why == "player_nations":
            basis["player_nations_named"] += 1
        elif why == "control" and klass == "npc":
            basis["control_npc"] += 1
        elif why == "control" and klass == "player":
            basis["control_player"] += 1
        elif why == "tier":
            basis["tier_fallback"] += 1

    for record in resolver.by_id.values():
        if record.get("source") != "nation_id_map":
            continue
        add(
            str(record.get("display") or record["id"]),
            str(record["id"]),
            str(record.get("tier") or ""),
            str(record.get("control") or ""),
        )
    for row in economy_rows:
        hit = resolver.resolve(row["nation"])
        if hit.via == "ambiguous":
            add(row["nation"], "ambiguous:" + name_key.normalize_name(row["nation"]), row.get("tier") or "", "")
            continue
        ident = hit.key or name_key.normalize_name(row["nation"])
        if (hit.nation_id and hit.nation_id in seen) or ident in seen:
            continue
        record = resolver.by_id.get(hit.key) if hit.key else None
        control = "" if record is None else str(record.get("control") or "")
        tier = ""
        if record is not None and record.get("tier"):
            tier = str(record.get("tier") or "")
        else:
            tier = str(hit.tier or row.get("tier") or "")
        add(hit.display or row["nation"], ident, tier, control)
    for names in classes.values():
        names.sort(key=str.casefold)
    return {
        "lists": classes,
        "control_npc": basis["control_npc"],
        "control_player": basis["control_player"],
        "tier_fallback": basis["tier_fallback"],
        "player_nations_named": basis["player_nations_named"],
    }


def build_npc_report(
    ledger: Path,
    data_dir: Path,
    cycle: int,
    season: str,
    *,
    resources: Path | None = None,
    tech: Path | None = None,
    economy: Path | None = None,
    buildings: Path | None = None,
    wars: Path | None = None,
    nation: str | None = None,
    all_nations: bool = False,
    generated_at: datetime | None = None,
    world: dict | None = None,
    root: Path | None = None,
    specials: Path | None = None,
    config: Path | None = None,
) -> dict:
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    season_name = season_clock.canonical_season(clock, season)
    if int(cycle) < 1:
        raise ValueError(f"cycle {cycle} is before cycle 1")
    table = build_queue.load_classes(data_dir)
    if world is None:
        world = private_ledger.load_world(data_dir)
    resolver = name_key.load_resolver(ledger, data_dir, world=world, economy=economy)
    _attach_name_aliases(resolver, ledger, root, specials, config)
    player_keys, player_missed = player_exclusion(resolver, ledger, config)
    import npc_relations

    subject_keys = npc_relations.subject_nation_keys(ledger, resolver, specials)
    index = private_ledger.nation_index(world)
    economy_rows = parse_economy(economy) if economy is not None else []
    resource_rows = parse_resources(resources) if resources is not None else []
    tech_rows = parse_tech(tech) if tech is not None else []
    building_rows = parse_buildings(buildings, clock) if buildings is not None else []
    war_rows, war_warnings = parse_wars(wars, clock) if wars is not None else ([], [])
    resource_table = asset_ledger.load_resources(data_dir)
    events = asset_ledger.fold_events(
        private_ledger.read_jsonl(ledger / private_ledger.LEDGER_NAME),
        clock,
        resource_table,
        index,
    )
    orders, order_warnings = build_queue.load_orders(ledger, data_dir, index)
    for warning in order_warnings:
        build_queue.eprint(warning)
    bundles: dict[str, dict] = {}
    unresolved: list[dict] = []
    for record in resolver.npc_records():
        _touch(bundles, unresolved, resolver, record.get("display") or record["id"], "nation_id_map")
    for row in economy_rows:
        hit = _touch(bundles, unresolved, resolver, row["nation"], "economy")
        if hit.key in bundles:
            bundles[hit.key]["economy"] = row
            if row["tier"] and not bundles[hit.key]["tier"]:
                bundles[hit.key]["tier"] = row["tier"]
    for row in resource_rows:
        hit = _touch(bundles, unresolved, resolver, row["nation"], "resources")
        if hit.key in bundles:
            bundles[hit.key]["stocks"] = dict(row["stocks"])
            bundles[hit.key]["stocks_source"] = "resources"
    for row in tech_rows:
        hit = _touch(bundles, unresolved, resolver, row["nation"], "tech")
        if hit.key in bundles:
            bundles[hit.key]["tech"] = row
    for row in building_rows:
        hit = _touch(bundles, unresolved, resolver, row["nation"], "buildings")
        if hit.key in bundles:
            bundles[hit.key]["buildings"].append(row)
    for war in war_rows:
        if war["status_kind"] != "ongoing":
            continue
        for side, names in (("attacker", war["attackers"]), ("defender", war["defenders"])):
            for raw in names:
                hit = _touch(bundles, unresolved, resolver, raw, "wars")
                if hit.key in bundles:
                    opponents = war["defenders"] if side == "attacker" else war["attackers"]
                    bundles[hit.key]["wars"].append(
                        {
                            "name": war["name"],
                            "status": war["status"],
                            "side": side,
                            "opponents": opponents,
                            "started_cycle": war["started_cycle"],
                            "started_text": war["started_text"],
                            "score": war["score"],
                        }
                    )
    for event in events:
        _touch(bundles, unresolved, resolver, event["nation"], "ledger")
    for order in orders:
        _touch(bundles, unresolved, resolver, order["nation"], "queue")

    cycle_n = int(cycle)
    for event in events:
        if event["cycle"] != cycle_n:
            continue
        hit = resolver.resolve(event["nation"])
        bundle = bundles.get(hit.key)
        if bundle is None:
            continue
        if event["kind"] == "spend":
            bundle["spend"] = True
        if event["resource"] == "research" and event["kind"] != "opening":
            bundle["research"] = True
    for order in orders:
        if order["status"] == "cancelled" or order["cycle"] != cycle_n:
            continue
        hit = resolver.resolve(order["nation"])
        bundle = bundles.get(hit.key)
        if bundle is not None:
            bundle["builds"] = True
    for row in building_rows:
        built_cycle = _activity_cycle(row)
        if built_cycle != cycle_n:
            continue
        hit = resolver.resolve(row["nation"])
        bundle = bundles.get(hit.key)
        if bundle is not None:
            bundle["builds"] = True

    want = None
    if nation not in (None, ""):
        want_hit = resolver.resolve(nation)
        if want_hit.via == "ambiguous":
            raise ValueError(f"{nation} matches {' and '.join(want_hit.ambiguous)}; not guessing")
        want = want_hit.key
        if want and want not in bundles:
            bundles[want] = _new_bundle(want_hit)
    selected = []
    for bundle in bundles.values():
        if want is not None:
            if bundle["key"] != want:
                continue
        elif not all_nations and str(bundle["tier"] or "").casefold() != "npc":
            continue
        selected.append(bundle)
    selected.sort(key=lambda bundle: bundle["name"].casefold())

    snaps = province_counts.load_snapshots(data_dir / "history")
    latest = province_counts.latest_cycle(snaps) if snaps else 0
    counts = province_counts.history_counts(province_counts.owners_at_cycle(world, snaps, cycle_n)) if snaps else {}
    start, end = season_clock.season_window(clock, cycle_n, season_name)
    zone = season_clock.zone_of(clock)
    stamp = generated_at if generated_at is not None else datetime.now(zone)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=zone)
    else:
        stamp = stamp.astimezone(zone)
    nations = []
    for bundle in selected:
        economy_row = bundle["economy"]
        stocks = bundle["stocks"]
        source = bundle["stocks_source"]
        if stocks is None and economy_row is not None:
            stocks = {name: economy_row[f"stock_{name}"] for name in STOCKS}
            source = "economy_state"
        nation_orders = []
        for order in orders:
            hit = resolver.resolve(order["nation"])
            if hit.key == bundle["key"]:
                nation_orders.append(order)
        buckets = build_queue.partition(nation_orders, cycle_n, season_name, clock)
        queue_sources = {str(order.get("source") or "") for order in nation_orders}
        due = [_slim_order(order) for order in buckets["due"]]
        for row in bundle["buildings"]:
            if row["source_key"] in queue_sources:
                continue
            if _sheet_due(row, cycle_n, season_name, table, clock):
                due.append(_slim_sheet(row, table, clock))
        active = []
        building = []
        for row in bundle["buildings"]:
            item = _slim_building(row)
            if row["status_kind"] in {"active", "built"}:
                active.append(item)
            elif row["status_kind"] == "building":
                building.append(item)
        ident = bundle["nation_id"]
        if ident.isdigit() and (ident in index["by_id"] or int(ident) in counts):
            provinces = f"Provinces: {counts.get(int(ident), 0)} (map history through cycle {cycle_n})."
        elif economy_row is not None:
            provinces = f"Provinces: {economy_row['provinces']} (economy export)."
        elif bundle["provinces_hint"] is not None:
            provinces = f"Provinces: {bundle['provinces_hint']} (nation_id_map)."
        else:
            provinces = "Provinces: not on the published map."
        empty = not (bundle["spend"] or bundle["research"] or bundle["builds"])
        income = _income_map(economy_row, "inc")
        income_positive = bool(income and sum(income.values()) > 0)
        diverges = ""
        if source == "resources" and economy_row is not None and stocks is not None:
            import ledger_checks

            diverges = ledger_checks.divergence_phrase(
                stocks,
                {name: economy_row[f"stock_{name}"] for name in ledger_checks.COMPARE_RESOURCES},
            )
        nations.append(
            {
                "name": bundle["name"],
                "key": bundle["key"],
                "tier": bundle["tier"] or "unknown",
                "resolved": bundle["resolved"],
                "provinces": provinces,
                "stocks": stocks,
                "stocks_source": source if stocks is not None else "none",
                "stale": source == "economy_state",
                "diverges": diverges,
                "income": income,
                "upkeep": _income_map(economy_row, "upk"),
                "net": _income_map(economy_row, "net"),
                "manpower_cap": None if economy_row is None else economy_row["manpower_cap"],
                "starting_force_manpower": None if economy_row is None else economy_row["starting_force_manpower"],
                "prelaunch": None if economy_row is None else {name: economy_row[f"prelaunch_{name}"] for name in STOCKS},
                "tech": _slim_tech(bundle["tech"]),
                "active": active,
                "building": building,
                "due": due,
                "pending": [_slim_order(order) for order in buckets["pending"]],
                "overdue": [_slim_order(order) for order in buckets["overdue"]],
                "wars": bundle["wars"],
                "spend": bundle["spend"],
                "research": bundle["research"],
                "builds": bundle["builds"],
                "empty": empty,
                "income_positive": income_positive,
                "see_subjects": bundle["key"] in subject_keys,
            }
        )
    seen_unresolved = []
    seen_keys = set()
    for row in unresolved:
        marker = (row["name"], row["where"], row["via"])
        if marker in seen_keys:
            continue
        seen_keys.add(marker)
        seen_unresolved.append(row)
    income_only = []
    with_activity = 0
    for bundle in bundles.values():
        if _bundle_class(resolver, bundle, player_keys) != "npc":
            continue
        income = _income_map(bundle["economy"], "inc")
        income_positive = bool(income and sum(income.values()) > 0)
        empty = not (bundle["spend"] or bundle["research"] or bundle["builds"])
        if not empty:
            with_activity += 1
        if income_positive and empty:
            income_only.append(bundle["name"])
    income_only.sort(key=str.casefold)
    classes = _classify_nations(resolver, economy_rows, player_keys)
    lists = classes["lists"]
    return {
        "command": "npc state",
        "cycle": cycle_n,
        "season": season_name,
        "year": season_clock.year_of(clock, cycle_n),
        "generated": stamp.isoformat(timespec="seconds"),
        "window": {"start": start.isoformat(), "end": end.isoformat(), "timezone": clock["timezone"]},
        "latest_history": latest,
        "warnings": war_warnings,
        "unresolved": seen_unresolved,
        "nations": nations,
        "summary": {
            "npc_nations": len(lists["npc"]),
            "player_nations": len(lists["player"]),
            "unclassified": len(lists["unclassified"]),
            "unclassified_nations": list(lists["unclassified"]),
            "by_class": {name: list(labels) for name, labels in lists.items()},
            "classes": {name: len(labels) for name, labels in lists.items()},
            "control_npc": classes["control_npc"],
            "control_player": classes["control_player"],
            "tier_fallback": classes["tier_fallback"],
            "player_nations_named": classes["player_nations_named"],
            "player_nations_unresolved": list(player_missed),
            "with_activity": with_activity,
            "income_only_count": len(income_only),
            "income_only": income_only,
        },
    }


def _bundle_class(resolver: name_key.NameResolver, bundle: dict, player_keys: set[str]) -> str:
    record = resolver.by_id.get(bundle["key"])
    tier = str(bundle.get("tier") or "")
    control = ""
    if record is not None:
        if record.get("tier"):
            tier = str(record.get("tier") or "")
        control = str(record.get("control") or "")
    klass, _why = classify_parts(str(bundle["key"]), tier, control, player_keys)
    return klass


def player_exclusion(
    resolver: name_key.NameResolver,
    ledger: Path,
    config: Path | None = None,
) -> tuple[set[str], list[str]]:
    import npc_runner

    return resolve_player_nations(resolver, npc_runner.read_player_nations(ledger, config))


def _attach_name_aliases(
    resolver: name_key.NameResolver,
    ledger: Path,
    root: Path | None,
    specials: Path | None,
    config: Path | None = None,
) -> list[Path]:
    import npc_runner

    paths = npc_runner.name_alias_paths(ledger, specials, root, config)
    taken: set[str] = set()
    for path in paths:
        taken = name_key.load_name_aliases(resolver, path, taken)
    return paths


def _slim_order(order: dict) -> dict:
    return {
        "id": order["id"],
        "source": "queue",
        "nation": order["nation"],
        "item": order["item"],
        "qty": order["qty"],
        "location": order["location"],
        "cycle": order["cycle"],
        "season": order["season"],
        "finish_cycle": order["finish_cycle"],
        "finish_season": order["finish_season"],
        "finish_year": order["finish_year"],
        "finish_end": order["finish_end"],
        "note": order.get("note") or "",
        "queue_source": order.get("source") or "",
    }


def _slim_sheet(row: dict, table: dict, clock: dict) -> dict:
    done = build_queue.finish_for(row["order"][0], row["order"][1], row["building"], table, clock)
    return {
        "id": "",
        "source": "sheet",
        "nation": row["nation"],
        "item": row["building"],
        "qty": 1,
        "location": row["location"],
        "cycle": row["order"][0],
        "season": row["order"][1],
        "finish_cycle": done["cycle"],
        "finish_season": done["season"],
        "finish_year": done["year"],
        "finish_end": done["end"],
        "note": row["status"],
        "queue_source": row["source_key"],
    }


def _slim_building(row: dict) -> dict:
    return {
        "building": row["building"],
        "location": row["location"],
        "status": row["status"],
        "status_kind": row["status_kind"],
        "cycle_built": row["cycle_built"],
        "order_cycle": None if row["order"] is None else row["order"][0],
        "order_season": None if row["order"] is None else row["order"][1],
    }


def _slim_tech(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {
        "levels": dict(row["levels"]),
        "banks": None if row["banks"] is None else dict(row["banks"]),
        "focus": row["focus"],
        "personality": row["personality"],
        "start_lore": row["start_lore"],
    }


def _bucket_lines(rows: list[dict], label: str) -> list[str]:
    if not rows:
        return ["None."]
    body = []
    for row in rows:
        body.append(
            "\t".join(
                [
                    row["id"] or "sheet",
                    row["nation"],
                    f"{row['item']} x{row['qty']}",
                    row["location"],
                    f"ordered Cycle {row['cycle']} {row['season']}",
                    (
                        f"finishes Cycle {row['finish_cycle']} {row['finish_season']} "
                        f"{row['finish_year']} at {row['finish_end']}"
                    ),
                    build_queue._clean(row.get("note") or ""),
                ]
            )
        )
    body.append(f"{len(rows)} {label}.")
    return body


def _stock_block(title: str, values: dict | None) -> list[str]:
    lines = [title]
    if not values:
        lines.append("None.")
        return lines
    for name in STOCKS:
        lines.append(f"{name}\t{values[name]}")
    return lines


def format_npc_summary(report: dict, *, include_unresolved: bool = True) -> str:
    summary = report["summary"]
    lines = [
        f"NPC summary for Cycle {report['cycle']} (year {report['year']}) {report['season']}.",
        "Counts nations with income only and no spend, research, or build activity this cycle.",
        f"NPC nations: {summary['npc_nations']}",
        f"Player nations: {summary.get('player_nations', 0)}",
        f"Unclassified: {summary.get('unclassified', 0)}",
        f"Control npc: {summary.get('control_npc', 0)}",
        f"Control player: {summary.get('control_player', 0)}",
        f"Fell back to tier: {summary.get('tier_fallback', 0)}",
        f"Named in player_nations: {summary.get('player_nations_named', 0)}",
        f"With activity this cycle: {summary['with_activity']}",
        f"Income only, no spend / no research / no builds this cycle: {summary['income_only_count']}",
    ]
    if summary["income_only"]:
        lines.extend(summary["income_only"])
    else:
        lines.append("None.")
    unclassified = summary.get("unclassified_nations") or []
    if unclassified:
        lines.append("Unclassified:")
        lines.extend(unclassified)
    missed = summary.get("player_nations_unresolved") or []
    if missed:
        lines.append("player_nations not resolved:")
        lines.extend(missed)
    if include_unresolved and report["unresolved"]:
        lines.append("Unresolved names:")
        for row in report["unresolved"]:
            extra = ""
            if row["via"] == "ambiguous" and row["matches"]:
                extra = " matches " + ", ".join(row["matches"])
            lines.append(f"{row['name']}\t{row['where']}\t{row['via']}{extra}")
    return "\n".join(lines)


def format_npc_state(report: dict) -> str:
    lines = [
        "State of play",
        f"Generated {report['generated']} by nb.py npc state.",
        "Computed from the private ledger, the build queue, map history, and the season clock. Do not edit this file by hand.",
        "Answer questions about stocks or build timing only by running these commands and quoting the output, never from memory.",
        "NPC stocks prefer the Resources export. An economy_state stock is marked STALE source.",
        "",
        f"As of {report['window']['start']}.",
        f"Cycle {report['cycle']}",
        f"Year {report['year']}",
        f"Season {report['season']}",
        f"Window {report['window']['start']} – {report['window']['end']} ({report['window']['timezone']})",
        f"Provinces counted from map history through cycle {report['cycle']}.",
    ]
    if report["latest_history"] and report["latest_history"] < report["cycle"]:
        lines.append(f"Latest history snapshot is cycle {report['latest_history']}.")
    if report["warnings"]:
        lines.append("Warnings:")
        for warning in report["warnings"]:
            lines.append(warning)
    lines.append("Unresolved names:")
    if not report["unresolved"]:
        lines.append("None.")
    else:
        for row in report["unresolved"]:
            lines.append(f"{row['name']}\t{row['where']}\t{row['via']}")
    if not report["nations"]:
        lines.append("")
        lines.append("No NPC nations in the exports or the nation map.")
        lines.append("")
        lines.append(format_npc_summary(report, include_unresolved=False))
        return "\n".join(lines)
    for row in report["nations"]:
        lines.append("")
        lines.append(row["name"])
        if not row["resolved"]:
            lines.append("Unresolved name.")
        lines.append(f"Tier: {row['tier']}")
        lines.append(row["provinces"])
        lines.extend(_stock_block("Stocks:", row["stocks"]))
        if row["stale"]:
            lines.append("STALE source")
        elif row["stocks_source"] == "resources":
            lines.append("source: Resources export")
        if row.get("diverges"):
            lines.append(row["diverges"])
        lines.extend(_stock_block("Income:", row["income"]))
        lines.extend(_stock_block("Upkeep:", row["upkeep"]))
        lines.extend(_stock_block("Net:", row["net"]))
        if row["manpower_cap"] is not None:
            lines.append(f"Manpower cap: {row['manpower_cap']}")
            lines.append(f"Starting force: {row['starting_force_manpower']}")
            lines.extend(_stock_block("Prelaunch:", row["prelaunch"]))
        lines.append("Tech:")
        tech = row["tech"]
        if not tech:
            lines.append("None.")
        else:
            for name in TECH_LEVELS:
                lines.append(f"{name}\t{tech['levels'][name]}")
            lines.append(f"focus\t{tech['focus'] or '(blank)'}")
            if tech["banks"] is None:
                lines.append("banks: not in this export")
            else:
                for name in TECH_LEVELS:
                    lines.append(f"bank_{name}\t{format_number(tech['banks'][name])}")
            if tech["personality"]:
                lines.append(f"personality\t{tech['personality']}")
            if tech["start_lore"] is not None:
                lines.append(f"start_lore\t{tech['start_lore']}")
        lines.append("Due this season:")
        lines.extend(_bucket_lines(row["due"], "due"))
        lines.append("Pending:")
        lines.extend(_bucket_lines(row["pending"], "pending"))
        lines.append("Still open, finish season already passed:")
        lines.extend(_bucket_lines(row["overdue"], "overdue"))
        lines.append("Active:")
        if not row["active"]:
            lines.append("None.")
        else:
            for item in row["active"]:
                lines.append(f"{item['building']}\t{item['location']}\t{item['status_kind']}\t{item['status']}")
            lines.append(f"{len(row['active'])} active.")
        lines.append("Building:")
        if not row["building"]:
            lines.append("None.")
        else:
            for item in row["building"]:
                ordered = "order season not in the status"
                if item["order_cycle"] is not None:
                    ordered = f"ordered Cycle {item['order_cycle']} {item['order_season']}"
                lines.append(f"{item['building']}\t{item['location']}\t{ordered}\t{item['status']}")
            lines.append(f"{len(row['building'])} building.")
        lines.append("Wars:")
        ongoing = row["wars"]
        if not ongoing:
            lines.append("None.")
        else:
            for war in ongoing:
                score = "" if war["score"] is None else format_number(war["score"])
                opponents = ", ".join(war["opponents"])
                lines.append(
                    f"{war['name']}\t{war['status']}\t{war['side']}\t{opponents}\t{war['started_text']}\t{score}"
                )
        if row["empty"]:
            lines.append(EMPTY_ACTIVITY)
        else:
            bits = []
            if row["spend"]:
                bits.append("spend")
            if row["research"]:
                bits.append("research")
            if row["builds"]:
                bits.append("builds")
            lines.append("This cycle: " + ", ".join(bits) + ".")
        if row.get("see_subjects"):
            lines.append("see npc subjects")
    lines.append("")
    lines.append(format_npc_summary(report, include_unresolved=False))
    return "\n".join(lines)


def check_experience(
    ledger: Path,
    data_dir: Path,
    experience: Path,
    wars: Path,
    cycle: int,
    season: str | None = None,
    world: dict | None = None,
) -> dict:
    """Entry check only. The war sheet has no fought, won, or decisive column, so no XP is granted here."""
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    if int(cycle) < 1:
        raise ValueError(f"cycle {cycle} is before cycle 1")
    season_name = None
    if season not in (None, ""):
        season_name = season_clock.canonical_season(clock, season)
    year = season_clock.year_of(clock, int(cycle))
    resolver = name_key.load_resolver(ledger, data_dir, world=world)
    war_rows, warnings = parse_wars(wars, clock)
    xp_rows = parse_experience(experience)
    relevant = [war for war in war_rows if war_in_cycle(war, int(cycle))]
    parties: dict[str, dict] = {}
    unresolved = []

    def party_hit(raw: str, war_name: str) -> name_key.NameHit:
        hit = resolver.resolve(raw)
        if hit.via in {"unresolved", "ambiguous"}:
            unresolved.append({"name": str(raw).strip(), "where": war_name, "via": hit.via, "matches": list(hit.ambiguous)})
        return hit

    for war in relevant:
        for raw in war["attackers"] + war["defenders"]:
            hit = party_hit(raw, war["name"])
            if not hit.key or hit.via == "ambiguous":
                continue
            slot = parties.setdefault(hit.key, {"name": hit.label, "wars": [], "resolved": hit.resolved})
            if war["name"] not in slot["wars"]:
                slot["wars"].append(war["name"])
            if hit.resolved:
                slot["name"] = hit.label
    grouped: dict[tuple[str, str], list[dict]] = {}
    displays: dict[str, str] = {}
    resolved_keys: dict[str, bool] = {}
    for row in xp_rows:
        hit = resolver.resolve(row["nation"])
        if hit.via in {"unresolved", "ambiguous"}:
            unresolved.append({"name": row["nation"], "where": "experience", "via": hit.via, "matches": list(hit.ambiguous)})
        if not hit.key or hit.via == "ambiguous":
            continue
        displays[hit.key] = hit.label if hit.resolved else (displays.get(hit.key) or hit.label)
        resolved_keys[hit.key] = hit.resolved or resolved_keys.get(hit.key, False)
        grouped.setdefault((hit.key, row["force"]), []).append(row)
    duplicates = []
    kept: dict[str, dict[str, dict]] = {}
    for (key, force), rows in grouped.items():
        kept.setdefault(key, {})[force] = rows[-1]
        if len(rows) > 1:
            duplicates.append(
                {
                    "nation": displays.get(key, key),
                    "force": force,
                    "rows": len(rows),
                    "kept_xp": rows[-1]["xp"],
                }
            )
    owed = []
    no_ledger = []
    for key, party in sorted(parties.items(), key=lambda item: item[1]["name"].casefold()):
        forces = kept.get(key, {})
        if not forces:
            no_ledger.append({"nation": party["name"], "wars": party["wars"]})
            owed.append(
                {
                    "nation": party["name"],
                    "wars": party["wars"],
                    "reason": "no ledger row",
                }
            )
            continue
        missing = []
        for force in ("Standing Army", "Home Fleet"):
            row = forces.get(force)
            if row is None:
                continue
            if not row_has_battle(row, int(cycle), year):
                missing.append(force)
        if missing:
            owed.append(
                {
                    "nation": party["name"],
                    "wars": party["wars"],
                    "reason": ", ".join(missing) + " has no entry for this cycle",
                }
            )
    training_missing = []
    missing_fleet = []
    for key in sorted(kept, key=lambda item: displays.get(item, item).casefold()):
        forces = kept[key]
        if not any(row_has_training(row, int(cycle)) for row in forces.values()):
            training_missing.append(displays.get(key, key))
        if "Home Fleet" not in forces:
            missing_fleet.append(displays.get(key, key))
    deduped_unresolved = []
    seen = set()
    for row in unresolved:
        marker = (row["name"], row["where"], row["via"])
        if marker in seen:
            continue
        seen.add(marker)
        deduped_unresolved.append(row)
    duplicates.sort(key=lambda row: (row["nation"].casefold(), row["force"]))
    return {
        "command": "xp check",
        "cycle": int(cycle),
        "year": year,
        "season": season_name,
        "checks_entries_only": True,
        "computes_xp": False,
        "note": XP_NOTE,
        "owed_battle_xp": owed,
        "training_missing": training_missing,
        "no_ledger_row": no_ledger,
        "missing_fleet": missing_fleet,
        "duplicates": duplicates,
        "unresolved": deduped_unresolved,
        "warnings": warnings,
        "wars_checked": [war["name"] for war in relevant],
    }


def format_xp(report: dict) -> str:
    season = f" {report['season']}" if report.get("season") else ""
    lines = [
        f"Experience check for Cycle {report['cycle']} (year {report['year']}){season}.",
        "Checks that entries exist. Does not compute XP amounts.",
        "The war sheet has no fought, won, or decisive columns.",
        "",
        "Owed a battle-XP entry:",
    ]
    if not report["owed_battle_xp"]:
        lines.append("None.")
    else:
        for row in report["owed_battle_xp"]:
            wars = ", ".join(row["wars"])
            lines.append(f"{row['nation']}\t{row['reason']}\t{wars}")
    lines.append("Training accrual missing:")
    if not report["training_missing"]:
        lines.append("None.")
    else:
        lines.extend(report["training_missing"])
    lines.append("War parties with no ledger row:")
    if not report["no_ledger_row"]:
        lines.append("None.")
    else:
        for row in report["no_ledger_row"]:
            lines.append(f"{row['nation']}\t{', '.join(row['wars'])}")
    lines.append("Ledger nations missing a fleet row:")
    if not report["missing_fleet"]:
        lines.append("None.")
    else:
        lines.extend(report["missing_fleet"])
    lines.append("Duplicate pairs (later row kept):")
    if not report["duplicates"]:
        lines.append("None.")
    else:
        for row in report["duplicates"]:
            lines.append(f"{row['nation']}\t{row['force']}\t{row['rows']} rows\tkept sheet XP {format_number(row['kept_xp'])}")
    if report["warnings"]:
        lines.append("Warnings:")
        lines.extend(report["warnings"])
    lines.append("Unresolved names:")
    if not report["unresolved"]:
        lines.append("None.")
    else:
        for row in report["unresolved"]:
            lines.append(f"{row['name']}\t{row['where']}\t{row['via']}")
    return "\n".join(lines)
