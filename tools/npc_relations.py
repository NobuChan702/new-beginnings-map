"""Vassal subjects and the special-NPC checklist.

Game sheets stay in the private ledger. These commands read world.json and
history from this repository (or from --world). They do not run the external
specials_growth.py script, and they do not invent a growth pass from the map.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import name_key
import npc_ledger
import private_ledger
import province_counts
import season_clock

VASSAL_NAME = "vassal_loyalty.csv"
COALITION_NAME = "coalitions.csv"
UNION_NAME = "unions.csv"
PERSONALITY_NAME = "npc_personality.csv"
ARMIES_NAME = "starting_armies.csv"
GROWTH_NAME = "specials_growth.csv"
TRAITS_NAME = "special-npc-traits-GM-ONLY.md"
TECH_NAME = "npc_tech.csv"
GM_ONLY = "GM ONLY"
TRAIT_COUNT = 7
SUBJECTS_POINTER = "see npc subjects"

VASSAL_COLUMNS = (
    "subject",
    "overlord",
    "tier",
    "origin_class",
    "since_cycle",
    "cycles_served",
    "support_pts",
    "leniency_pts",
    "overlord_threat",
    "discontent",
    "basis",
    "last_roll",
    "last_outcome",
    "last_cycle_rolled",
    "notes",
)
COALITION_COLUMNS = (
    "row_type",
    "target",
    "target_threat",
    "candidate",
    "ring",
    "links",
    "candidate_provinces",
    "target_provinces",
    "grievance_pts",
    "relations_pts",
    "war_pts",
    "basis",
    "last_roll",
    "last_outcome",
    "last_cycle_rolled",
    "status",
    "members",
    "feasibility",
    "notes",
    "lockout_until_cycle",
    "diplomacy_penalty",
)
UNION_COLUMNS = ("senior", "junior", "type", "cycle_formed", "cycles_left", "status")
PERSONALITY_COLUMNS = ("nation", "personality", "cycle_rolled", "seed")
ARMY_COLUMNS = (
    "nation",
    "tier",
    "provinces",
    "coastal",
    "levy",
    "infantry",
    "cavalry",
    "siege",
    "warship",
    "transport",
    "land_units",
    "army_size",
    "fleet_size",
    "location",
    "upkeep_gold",
    "upkeep_food",
)
GROWTH_COLUMNS = ("nation", "type", "provinces", "levels_before", "levels_after", "note")
VASSAL_INTS = (
    "since_cycle",
    "cycles_served",
    "support_pts",
    "leniency_pts",
    "overlord_threat",
    "discontent",
    "last_roll",
    "last_cycle_rolled",
)
COALITION_INTS = (
    "target_threat",
    "links",
    "candidate_provinces",
    "target_provinces",
    "grievance_pts",
    "relations_pts",
    "war_pts",
    "last_roll",
    "last_cycle_rolled",
    "lockout_until_cycle",
    "diplomacy_penalty",
)
ARMY_INTS = (
    "provinces",
    "levy",
    "infantry",
    "cavalry",
    "siege",
    "warship",
    "transport",
    "land_units",
    "upkeep_gold",
    "upkeep_food",
)
ARMY_SIZES = ("army_size", "fleet_size")
# none is no force. The rank is what a count uses when the cell is not an integer.
SIZE_RANKS = {
    "none": 0,
    "tiny": 1,
    "small": 2,
    "medium": 3,
    "large": 4,
    "huge": 5,
}
COMPLETE_STATUS = {"complete", "completed"}
# A subject row with one of these statuses is independent. Blank stays a subject.
INDEPENDENT_STATUS = {"complete", "completed", "independent"}
# Closing-gate class. ``annex`` is the same mark as ``annexed``.
INTEGRATING_STATUS = {"integrating", "annexed", "annex"}
CLASS_WORDS = {
    "expansionist": "expansionist",
    "expansionists": "expansionist",
    "colonizer": "colonizer",
    "colonizers": "colonizer",
    "underdog": "underdog",
    "underdogs": "underdog",
}

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_BOLD_RE = re.compile(r"^\s*\*\*(.+?)\*\*\s*$")
_BULLET_RE = re.compile(r"^\s*[-*+•]\s+(.*?)\s*$")
_WEAKNESS_WORD_RE = re.compile(r"(?i)weakness")
_WEAKNESS_START_RE = re.compile(r"(?i)^weakness\b")
_WEAKNESS_DASH_RE = re.compile(r"(?i)^weakness\s*[—–-]\s*(.*)$")
_WEAKNESS_COLON_RE = re.compile(r"(?i)^weakness\s*:\s*(.*)$")
_BARE_WEAKNESS_RE = re.compile(r"(?i)^weakness$")
_SKIP_MARK_RE = re.compile(r"(?i)^(signature|notes)\s*[:—–-]")
_BARE_SKIP_RE = re.compile(r"(?i)^(signature|notes)$")
_CYCLE_NOTE_RE = re.compile(r"(?i)\b(?:cycle[\s:_-]*(\d+)|c(\d+))\b")


def shown(value) -> str:
    if value is None or value == "":
        return "(blank)"
    return str(value)


def canon_class(value: str) -> str | None:
    return CLASS_WORDS.get(name_key.normalize_name(value))


def note_names_cycle(note: str, cycle: int) -> bool:
    """True when the note names this cycle, as C6 or cycle 6, and not C16."""
    for match in _CYCLE_NOTE_RE.finditer(note or ""):
        number = int(match.group(1) or match.group(2))
        if number == cycle:
            return True
    return False


def loyalty_due(last_cycle_rolled: int | None, cycle: int) -> bool:
    """A roll is due when the last rolled cycle is missing or earlier than this one."""
    if last_cycle_rolled is None:
        return True
    return last_cycle_rolled < cycle


def union_flag(cycles_left: int | None, status: str) -> str | None:
    """Finishing this cycle is 0. Overdue is negative. A complete status is neither."""
    if cycles_left is None:
        return None
    if str(status or "").strip().casefold() in COMPLETE_STATUS:
        return None
    if cycles_left < 0:
        return "overdue"
    if cycles_left == 0:
        return "finishes this cycle"
    return None


def lockout_label(until: int | None, cycle: int) -> str:
    """In force while the report cycle is still before lockout_until_cycle."""
    if until is None:
        return "no lockout"
    if until > cycle:
        return f"lockout until cycle {until} (in force)"
    return f"lockout until cycle {until} (ended)"


def world_paths(spec: str | None, data_dir: Path) -> tuple[Path, Path]:
    """world.json and the history directory beside it.

    The default is this repo's data/. ``spec`` may be a world.json file or a
    directory that contains world.json and history/.
    """
    if spec in (None, ""):
        root = Path(data_dir)
        return root / "world.json", root / "history"
    path = Path(spec).expanduser().resolve()
    if path.is_dir():
        world = path / "world.json"
        history = path / "history"
    else:
        world = path
        history = path.parent / "history"
    if not world.is_file():
        raise ValueError(f"world.json not found at {world}")
    return world, history


def display_path(path: Path, root: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(resolved)


def load_world_file(path: Path) -> dict:
    if not path.is_file():
        return {"nations": [], "provinces": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise ValueError(f"{path.name} is not JSON") from err
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must be an object")
    return data


def _table(path: Path, required: tuple[str, ...]) -> tuple[list[str], list[tuple[int, list[str]]]]:
    rows = name_key.read_table(path)
    header = [name_key.header_key(cell) for cell in rows[0]]
    missing = [name for name in required if name not in header]
    if missing:
        raise ValueError(f"{path.name} is missing {', '.join(missing)}")
    body = []
    for number, row in enumerate(rows[1:], start=2):
        if not any(str(cell).strip() for cell in row):
            continue
        body.append((number, row))
    return header, body


def _cell(header: list[str], row: list[str], name: str) -> str:
    index = header.index(name)
    if index >= len(row):
        return ""
    return row[index].strip()


def _optional_int(cell: str, where: str) -> int | None:
    if str(cell).strip() == "":
        return None
    return npc_ledger.parse_int(cell, where)


def _level_token(part: str) -> bool:
    token = part.strip().replace(",", "")
    if token[:1] in "+-":
        token = token[1:]
    return bool(token) and token.isdigit()


def parse_force_size(cell: str, where: str) -> dict:
    """One army or fleet size cell.

    An integer is kept. A size word stores that word, as written aside from
    surrounding spaces, and its rank: none 0, tiny 1, small 2, medium 3,
    large 4, huge 5. Blank and the word none are no force. ``text`` is what
    a report prints. ``force_number`` is the integer when the cell gave one,
    and the rank otherwise.
    """
    text = str(cell).strip()
    if text == "":
        return {"text": "", "class": None, "rank": 0, "integer": None}
    folded = text.casefold()
    if folded in SIZE_RANKS:
        return {"text": text, "class": text, "rank": SIZE_RANKS[folded], "integer": None}
    if _level_token(text):
        return {"text": text, "class": None, "rank": None, "integer": npc_ledger.parse_int(text, where)}
    names = "tiny, small, medium, large, huge, none"
    raise ValueError(f"{where} must be an integer or a size class ({names}), got {text!r}")


def force_number(size: dict) -> int:
    """The integer when the cell gave one, otherwise the size-class rank."""
    if size.get("integer") is not None:
        return int(size["integer"])
    return int(size["rank"])


def force_text(size: dict) -> str:
    """The cell as written. A blank cell is (blank)."""
    return shown(size.get("text"))


def parse_level_list(cell: str, where: str) -> tuple[list[int] | None, str]:
    """One integer, or integers separated by '/'. Stored as a list. Blank is absent.

    The returned text is the cell as written, for the report. A bad token still
    names ``where``, which includes the file and line.
    """
    text = str(cell).strip()
    if text == "":
        return None, ""
    parts = [part.strip() for part in text.split("/")]
    if any(part == "" for part in parts) or any(not _level_token(part) for part in parts):
        raise ValueError(f"{where} must be an integer or integers separated by '/', got {cell!r}")
    return [npc_ledger.parse_int(part, where) for part in parts], text


def level_scalar(values: list[int] | None) -> int | None:
    """The number used when a single level is required: the highest track."""
    if not values:
        return None
    return max(values)


def compare_levels(left: list[int] | None, right: list[int] | None) -> int:
    """left minus right.

    Equal lengths compare track by track and return the first difference.
    A missing side, or two different lengths, compares the max track.
    """
    if left is None and right is None:
        return 0
    if left is None or right is None or len(left) != len(right):
        return (level_scalar(left) or 0) - (level_scalar(right) or 0)
    for before, after in zip(left, right):
        if before != after:
            return before - after
    return 0


def _text_row(header: list[str], row: list[str], columns: tuple[str, ...]) -> dict:
    return {name: _cell(header, row, name) for name in columns if name in header}


def _require_name(value: str, where: str) -> str:
    text = str(value).strip()
    if not text:
        raise ValueError(f"{where} is empty")
    return text


def parse_vassals(path: Path) -> list[dict]:
    header, body = _table(path, VASSAL_COLUMNS)
    found = []
    for number, row in body:
        where = f"{path.name}:{number}"
        item = _text_row(header, row, VASSAL_COLUMNS)
        item["subject"] = _require_name(item["subject"], f"{where} subject")
        item["overlord"] = _require_name(item["overlord"], f"{where} overlord")
        for name in VASSAL_INTS:
            item[name] = _optional_int(item[name], f"{where} {name}")
        item["status"] = _cell(header, row, "status") if "status" in header else ""
        item["line"] = number
        item["where"] = where
        found.append(item)
    return found


def parse_coalitions(path: Path) -> list[dict]:
    header, body = _table(path, COALITION_COLUMNS)
    found = []
    for number, row in body:
        where = f"{path.name}:{number}"
        item = _text_row(header, row, COALITION_COLUMNS)
        item["target"] = _require_name(item["target"], f"{where} target")
        for name in COALITION_INTS:
            item[name] = _optional_int(item[name], f"{where} {name}")
        item["line"] = number
        item["where"] = where
        found.append(item)
    return found


def parse_unions(path: Path) -> list[dict]:
    header, body = _table(path, UNION_COLUMNS)
    found = []
    for number, row in body:
        where = f"{path.name}:{number}"
        item = _text_row(header, row, UNION_COLUMNS)
        item["senior"] = _require_name(item["senior"], f"{where} senior")
        item["junior"] = _require_name(item["junior"], f"{where} junior")
        item["cycle_formed"] = _optional_int(item["cycle_formed"], f"{where} cycle_formed")
        item["cycles_left"] = _optional_int(item["cycles_left"], f"{where} cycles_left")
        item["line"] = number
        item["where"] = where
        found.append(item)
    return found


def parse_personalities(path: Path) -> list[dict]:
    header, body = _table(path, PERSONALITY_COLUMNS)
    found = []
    seen: set[str] = set()
    for number, row in body:
        where = f"{path.name}:{number}"
        item = _text_row(header, row, PERSONALITY_COLUMNS)
        item["nation"] = _require_name(item["nation"], f"{where} nation")
        marker = name_key.normalize_name(item["nation"])
        if marker in seen:
            raise ValueError(f"{path.name} lists {item['nation']} twice")
        seen.add(marker)
        item["cycle_rolled"] = _optional_int(item["cycle_rolled"], f"{where} cycle_rolled")
        item["class"] = canon_class(item["personality"])
        item["line"] = number
        item["where"] = where
        found.append(item)
    return found


def parse_armies(path: Path) -> list[dict]:
    header, body = _table(path, ARMY_COLUMNS)
    found = []
    seen: set[str] = set()
    for number, row in body:
        where = f"{path.name}:{number}"
        item = _text_row(header, row, ARMY_COLUMNS)
        item["nation"] = _require_name(item["nation"], f"{where} nation")
        marker = name_key.normalize_name(item["nation"])
        if marker in seen:
            raise ValueError(f"{path.name} lists {item['nation']} twice")
        seen.add(marker)
        for name in ARMY_INTS:
            item[name] = _optional_int(item[name], f"{where} {name}")
        for name in ARMY_SIZES:
            item[name] = parse_force_size(item[name], f"{where} {name}")
        item["line"] = number
        item["where"] = where
        found.append(item)
    return found


def parse_growth(path: Path) -> dict:
    """A log of growth passes. ``cycle`` is optional when the note names the cycle."""
    header, body = _table(path, GROWTH_COLUMNS)
    has_cycle = "cycle" in header
    found = []
    for number, row in body:
        where = f"{path.name}:{number}"
        item = _text_row(header, row, GROWTH_COLUMNS)
        item["nation"] = _require_name(item["nation"], f"{where} nation")
        item["cycle"] = _optional_int(_cell(header, row, "cycle"), f"{where} cycle") if has_cycle else None
        if "provinces" in item:
            item["provinces"] = _optional_int(item["provinces"], f"{where} provinces")
        for name in header:
            if "level" not in name:
                continue
            values, text = parse_level_list(_cell(header, row, name), f"{where} {name}")
            item[name] = values
            item[f"{name}_text"] = text
        item["line"] = number
        item["where"] = where
        found.append(item)
    return {"rows": found, "has_cycle": has_cycle}


def growth_matches(row: dict, cycle: int, has_cycle: bool) -> bool:
    """The cycle column wins. A blank cycle cell, or a file without one, uses the note."""
    if has_cycle and row["cycle"] is not None:
        return row["cycle"] == cycle
    return note_names_cycle(row["note"], cycle)


def _plain_md(text: str) -> str:
    """Drop emphasis marks so a label can be read as text."""
    return text.replace("**", "").replace("*", "").replace("`", "").strip()


def _is_skip_line(plain: str) -> bool:
    """A signature or notes line. The label is that word, then : or a dash."""
    return _SKIP_MARK_RE.match(plain.strip()) is not None


def _is_skip_heading(plain: str) -> bool:
    text = plain.strip()
    return _BARE_SKIP_RE.match(text) is not None or _is_skip_line(text)


def _is_weakness_line(plain: str) -> bool:
    """A weakness line starts with Weakness, or its label contains that word."""
    text = plain.strip()
    if _WEAKNESS_START_RE.match(text):
        return True
    name, sep, _desc = text.partition(":")
    return bool(sep and _WEAKNESS_WORD_RE.search(name))


def _weakness_text(plain: str) -> str:
    """The weakness body. A bare 'Weakness' label has no body of its own."""
    text = plain.strip()
    dashed = _WEAKNESS_DASH_RE.match(text)
    if dashed:
        return dashed.group(1).strip()
    prefixed = _WEAKNESS_COLON_RE.match(text)
    if prefixed:
        return prefixed.group(1).strip()
    name, sep, desc = text.partition(":")
    if sep and _WEAKNESS_WORD_RE.search(name):
        return desc.strip()
    if _BARE_WEAKNESS_RE.match(text):
        return ""
    return text


def parse_traits(path: Path) -> list[dict]:
    """Class headings, then one nation heading each, then trait bullets and one weakness.

    A weakness is a heading or label containing 'weakness', a line prefixed
    ``Weakness:``, or the older ``Weakness — `` bullet. Signature and notes
    lines are neither traits nor weaknesses. The expected sheet is 7 traits
    and 1 weakness.
    """
    text = path.read_text(encoding="utf-8-sig")
    sections: list[dict] = []
    current_class = ""
    current: dict | None = None
    mode = "traits"
    for number, line in enumerate(text.splitlines(), start=1):
        heading = _HEADING_RE.match(line)
        bold = _BOLD_RE.match(line)
        if heading or (bold and current_class):
            title = (heading.group(2) if heading else bold.group(1)).strip()
            klass = canon_class(title)
            if klass and heading:
                current_class = klass
                current = None
                mode = "traits"
                continue
            if not current_class:
                continue
            plain = _plain_md(title)
            if _is_skip_heading(plain):
                mode = "skip"
                continue
            if _WEAKNESS_WORD_RE.search(plain):
                mode = "weakness"
                if current is not None and not _BARE_WEAKNESS_RE.match(plain):
                    current["weaknesses"].append(_weakness_text(plain))
                continue
            current = {
                "class": current_class,
                "name": title,
                "traits": [],
                "weaknesses": [],
                "line": number,
            }
            sections.append(current)
            mode = "traits"
            continue
        if current is None:
            continue
        bullet = _BULLET_RE.match(line)
        body = _plain_md(bullet.group(1).strip() if bullet else line.strip())
        if not body:
            continue
        if _is_skip_line(body):
            continue
        if mode == "skip":
            continue
        if not bullet and not _is_weakness_line(body):
            continue
        if mode == "weakness" or _is_weakness_line(body):
            current["weaknesses"].append(_weakness_text(body))
            continue
        name, sep, description = body.partition(":")
        current["traits"].append(
            {
                "name": name.strip() if sep else "",
                "description": description.strip() if sep else body,
                "named": bool(sep and name.strip()),
                "line": number,
            }
        )
    return sections


def _open_map(data_dir: Path, root: Path, world_spec: str | None, cycle: int) -> dict:
    world_file, history_dir = world_paths(world_spec, data_dir)
    world = load_world_file(world_file)
    snaps = province_counts.load_snapshots(history_dir)
    counts = province_counts.history_counts(province_counts.owners_at_cycle(world, snaps, cycle))
    index = private_ledger.nation_index(world)
    return {
        "world": world,
        "world_ids": set(index["by_id"]),
        "counts": counts,
        "world_label": display_path(world_file, root),
        "history_label": display_path(history_dir, root),
        "nations": len(index["by_id"]),
        "snapshots": len(snaps),
        "latest_cycle": province_counts.latest_cycle(snaps) if snaps else 0,
    }


def _clock(data_dir: Path, cycle: int, season: str | None) -> tuple[int, str | None, int]:
    if int(cycle) < 1:
        raise ValueError(f"cycle {cycle} is before cycle 1")
    clock = season_clock.load_clock(Path(data_dir) / "season_clock.json")
    season_name = season_clock.canonical_season(clock, season) if season not in (None, "") else None
    return int(cycle), season_name, season_clock.year_of(clock, int(cycle))


def _remember(unknown: list[dict], seen: set[tuple], hit: name_key.NameHit, raw: str, where: str, role: str) -> None:
    if hit.resolved:
        return
    marker = (raw.strip(), where, role, hit.via)
    if marker in seen:
        return
    seen.add(marker)
    unknown.append(
        {
            "name": raw.strip(),
            "where": where,
            "role": role,
            "via": hit.via,
            "matches": list(hit.ambiguous),
        }
    )


def _party(
    resolver: name_key.NameResolver,
    raw: str,
    where: str,
    role: str,
    ctx: dict,
    cycle: int,
    unknown: list[dict],
    seen: set[tuple],
) -> dict:
    hit = resolver.resolve(raw)
    _remember(unknown, seen, hit, raw, where, role)
    if hit.resolved and hit.nation_id and hit.nation_id in ctx["world_ids"]:
        count = ctx["counts"].get(int(hit.nation_id), 0)
        provinces = f"{count} (history through cycle {cycle})"
    else:
        provinces = "not on the published map"
    return {
        "raw": raw.strip(),
        "name": hit.label or raw.strip(),
        "key": hit.key,
        "resolved": bool(hit.resolved),
        "via": hit.via,
        "nation_id": hit.nation_id,
        "provinces": provinces,
    }


def _same_nation(resolver: name_key.NameResolver, left: str, right: str) -> bool:
    if name_key.normalize_name(left) == name_key.normalize_name(right):
        return True
    a = resolver.resolve(left)
    b = resolver.resolve(right)
    return bool(a.resolved and b.resolved and a.key and a.key == b.key)


def _membership_key(resolver: name_key.NameResolver, raw: str) -> tuple[str, str]:
    """Nation key and display. Aliases first, then the shared normaliser."""
    text = str(raw).strip()
    canon = name_key.canonical_nation_name(text, resolver.aliases)
    hit = resolver.resolve(canon)
    if hit.via == "ambiguous" or not hit.resolved or not hit.key:
        hit = resolver.resolve(text)
    if hit.via != "ambiguous" and hit.resolved and hit.key:
        return hit.key, hit.label or name_key.cleaned_display(canon) or text
    key = name_key.normalize_name(canon) or name_key.normalize_name(text)
    label = name_key.cleaned_display(canon) or text
    return key, label


def locate_ledger_csv(filename: str, ledger: Path, specials: Path | None = None) -> Path | None:
    """A static read of one CSV: the main ledger, then the specials ledger.

    This is the lookup `npc subjects` uses when no explicit path is passed.
    Stage output does not choose the file, and dry-run versus live does not.
    """
    main = Path(ledger) / filename
    if main.is_file():
        return main.resolve()
    if specials is None:
        return None
    other = Path(specials) / filename
    if not other.is_file():
        return None
    try:
        if other.resolve() == main.resolve():
            return None
    except OSError:
        return None
    return other.resolve()


def _searched_dirs(ledger: Path, specials: Path | None) -> str:
    places = [str(Path(ledger).resolve())]
    if specials is not None:
        other = str(Path(specials).resolve())
        if other not in places:
            places.append(other)
    if len(places) == 1:
        return places[0]
    return " or ".join(places)


def _sheet_header(path: Path) -> list[str]:
    rows = name_key.read_table(path)
    return [name_key.header_key(cell) for cell in rows[0]]


def _named_status_rows(path: Path, kind: str) -> tuple[bool, list[dict]]:
    """Rows of ``name`` and ``status``. The status column may be absent.

    Vassal rows name the subject. Union rows name the junior. A missing
    status column is reported by the caller; it is not a parse error here.
    """
    if kind == "vassal":
        header, body = _table(path, VASSAL_COLUMNS)
        name_column = "subject"
    else:
        required = tuple(name for name in UNION_COLUMNS if name != "status")
        header, body = _table(path, required)
        name_column = "junior"
    has_status = "status" in header
    found = []
    for _number, row in body:
        found.append(
            {
                "name": _cell(header, row, name_column),
                "status": _cell(header, row, "status") if has_status else "",
            }
        )
    return has_status, found


def _status_fold(value: str) -> str:
    return str(value or "").strip().casefold()


def waiver_membership(
    ledger: Path,
    resolver: name_key.NameResolver,
    specials: Path | None = None,
    economy_path: Path | None = None,
    economy_rows: list[dict] | None = None,
    explicit: dict[str, Path] | None = None,
) -> dict:
    """Subject and integrating classes for the closing gate.

    Membership is a static read. ``explicit`` paths, when set, replace the
    directory search for that file and do not fall through. Otherwise the
    file is the main ledger, then the specials ledger. A vassal subject and
    a union junior are subjects when the status is not independent. A blank
    status stays a subject. ``integrating`` and ``annexed`` (and ``annex``)
    on a subject, a junior, or an economy_state row are the integrating class.
    Names match through ``name_aliases.csv`` and the shared normaliser.
    """
    subject: dict[str, str] = {}
    integrating: dict[str, str] = {}
    sources: list[dict] = []
    warnings: list[str] = []
    pinned = explicit or {}

    def add(bucket: dict[str, str], raw: str) -> None:
        key, label = _membership_key(resolver, raw)
        if key:
            bucket.setdefault(key, label)

    def missing_warning(filename: str) -> None:
        warnings.append(
            f"WARNING: {filename} was not found in {_searched_dirs(ledger, specials)}. "
            "The class waiver is inactive for this file."
        )

    def take_sheet(filename: str, kind: str) -> None:
        pinned_path = pinned.get(kind)
        if pinned_path is not None:
            path = Path(pinned_path)
            found = path.is_file()
            if not found:
                warnings.append(
                    f"WARNING: {filename} was not found at {path}. "
                    "The class waiver is inactive for this file."
                )
        else:
            path = locate_ledger_csv(filename, ledger, specials)
            found = path is not None
            if not found:
                missing_warning(filename)
        source = {
            "file": filename,
            "kind": kind,
            "path": "" if not found else str(Path(path).resolve()),
            "found": found,
            "status_column": None,
            "subject_rows": 0,
            "integrating_rows": 0,
        }
        if found:
            has_status, rows = _named_status_rows(Path(path), kind)
            source["status_column"] = has_status
            for row in rows:
                status = _status_fold(row["status"])
                if status not in INDEPENDENT_STATUS:
                    source["subject_rows"] += 1
                    add(subject, row["name"])
                if has_status and status in INTEGRATING_STATUS:
                    source["integrating_rows"] += 1
                    add(integrating, row["name"])
        sources.append(source)

    take_sheet(VASSAL_NAME, "vassal")
    take_sheet(UNION_NAME, "union")

    economy_source = {
        "file": "economy_state.csv",
        "kind": "economy",
        "path": "",
        "found": False,
        "status_column": None,
        "subject_rows": 0,
        "integrating_rows": 0,
    }
    if economy_path is not None and Path(economy_path).is_file():
        economy_source["found"] = True
        economy_source["path"] = str(Path(economy_path).resolve())
        has_status = "status" in _sheet_header(Path(economy_path))
        economy_source["status_column"] = has_status
        if has_status:
            for row in economy_rows or []:
                status = _status_fold(row.get("status") or "")
                if status in INTEGRATING_STATUS:
                    economy_source["integrating_rows"] += 1
                    add(integrating, row["nation"])
    sources.append(economy_source)

    def labels(bucket: dict[str, str]) -> list[str]:
        found = list(bucket.values())
        found.sort(key=str.casefold)
        return found

    sheet_found = any(source["found"] for source in sources if source["kind"] in {"vassal", "union"})
    status_read = any(source["status_column"] for source in sources)
    return {
        "names": {"subject": labels(subject), "integrating": labels(integrating)},
        "keys": {"subject": set(subject), "integrating": set(integrating)},
        "inactive": {"subject": not sheet_found, "integrating": not status_read},
        "sources": sources,
        "warnings": warnings,
    }


def membership_contains(report: dict, klass: str, raw: str, resolver: name_key.NameResolver) -> bool:
    """True when ``raw`` is in that class, via aliases and the shared normaliser."""
    if report["inactive"].get(klass):
        return False
    key, _label = _membership_key(resolver, raw)
    return bool(key) and key in report["keys"].get(klass, set())


def subject_nation_keys(ledger: Path, resolver: name_key.NameResolver, specials: Path | None = None) -> set[str]:
    """Nation keys that appear on a vassal row or a union row.

    The file is the main ledger, then the specials ledger. The same static
    read as the closing-gate class waiver.
    """
    keys: set[str] = set()
    vassals = locate_ledger_csv(VASSAL_NAME, ledger, specials)
    unions = locate_ledger_csv(UNION_NAME, ledger, specials)
    if vassals is not None:
        for row in parse_vassals(vassals):
            for raw in (row["overlord"], row["subject"]):
                hit = resolver.resolve(raw)
                if hit.resolved and hit.key:
                    keys.add(hit.key)
    if unions is not None:
        for row in parse_unions(unions):
            for raw in (row["senior"], row["junior"]):
                hit = resolver.resolve(raw)
                if hit.resolved and hit.key:
                    keys.add(hit.key)
    return keys


def build_subjects_report(
    ledger: Path,
    data_dir: Path,
    root: Path,
    cycle: int,
    season: str | None,
    *,
    world: str | None = None,
    vassals: Path | None = None,
    coalitions: Path | None = None,
    unions: Path | None = None,
    nation: str | None = None,
    missing_files: list[str] | None = None,
    specials: Path | None = None,
) -> dict:
    cycle_n, season_name, year = _clock(data_dir, cycle, season)
    ctx = _open_map(data_dir, root, world, cycle_n)
    resolver = name_key.load_resolver(ledger, data_dir, world=ctx["world"])
    npc_ledger._attach_name_aliases(resolver, ledger, root, specials)
    unknown: list[dict] = []
    seen: set[tuple] = set()
    groups: dict[tuple, dict] = {}

    def group_for(over: dict, subj: dict) -> dict:
        ident = (over["key"] or name_key.normalize_name(over["raw"]), subj["key"] or name_key.normalize_name(subj["raw"]))
        bucket = groups.get(ident)
        if bucket is None:
            bucket = {"overlord": over, "subject": subj, "loyalty": [], "unions": []}
            groups[ident] = bucket
            return bucket
        if over["resolved"]:
            bucket["overlord"] = over
        if subj["resolved"]:
            bucket["subject"] = subj
        return bucket

    for row in parse_vassals(vassals) if vassals is not None else []:
        over = _party(resolver, row["overlord"], row["where"], "overlord", ctx, cycle_n, unknown, seen)
        subj = _party(resolver, row["subject"], row["where"], "subject", ctx, cycle_n, unknown, seen)
        group_for(over, subj)["loyalty"].append(
            {
                "tier": row["tier"],
                "origin_class": row["origin_class"],
                "since_cycle": row["since_cycle"],
                "cycles_served": row["cycles_served"],
                "support_pts": row["support_pts"],
                "leniency_pts": row["leniency_pts"],
                "overlord_threat": row["overlord_threat"],
                "discontent": row["discontent"],
                "basis": row["basis"],
                "last_roll": row["last_roll"],
                "last_outcome": row["last_outcome"],
                "last_cycle_rolled": row["last_cycle_rolled"],
                "roll_due": loyalty_due(row["last_cycle_rolled"], cycle_n),
                "notes": row["notes"],
                "line": row["line"],
                "where": row["where"],
            }
        )
    for row in parse_unions(unions) if unions is not None else []:
        senior = _party(resolver, row["senior"], row["where"], "senior", ctx, cycle_n, unknown, seen)
        junior = _party(resolver, row["junior"], row["where"], "junior", ctx, cycle_n, unknown, seen)
        group_for(senior, junior)["unions"].append(
            {
                "type": row["type"],
                "cycle_formed": row["cycle_formed"],
                "cycles_left": row["cycles_left"],
                "status": row["status"],
                "flag": union_flag(row["cycles_left"], row["status"]),
                "line": row["line"],
                "where": row["where"],
            }
        )
    relationships = sorted(groups.values(), key=lambda rel: (rel["overlord"]["name"].casefold(), rel["subject"]["name"].casefold()))
    coalition_rows = []
    for row in parse_coalitions(coalitions) if coalitions is not None else []:
        target = _party(resolver, row["target"], row["where"], "target", ctx, cycle_n, unknown, seen)
        candidate_raw = row["candidate"]
        if candidate_raw:
            candidate = _party(resolver, candidate_raw, row["where"], "candidate", ctx, cycle_n, unknown, seen)
        else:
            candidate = {
                "raw": "",
                "name": "(blank)",
                "key": "",
                "resolved": False,
                "via": "empty",
                "nation_id": "",
                "provinces": "not on the published map",
            }
        coalition_rows.append(
            {
                "target": target,
                "candidate": candidate,
                "row_type": row["row_type"],
                "ring": row["ring"],
                "status": row["status"],
                "members": row["members"],
                "lockout_until_cycle": row["lockout_until_cycle"],
                "lockout": lockout_label(row["lockout_until_cycle"], cycle_n),
                "diplomacy_penalty": row["diplomacy_penalty"],
                "basis": row["basis"],
                "notes": row["notes"],
                "line": row["line"],
                "where": row["where"],
            }
        )
    coalition_rows.sort(key=lambda row: (row["target"]["name"].casefold(), row["candidate"]["name"].casefold(), row["line"]))
    filter_key = ""
    nation_label = ""
    filtered = nation not in (None, "")
    if filtered:
        hit = resolver.resolve(nation)
        if hit.via == "ambiguous":
            raise ValueError(f"{nation} matches {' and '.join(hit.ambiguous)}; not guessing")
        if not hit.resolved:
            raise ValueError(f"{nation} is not a known nation")
        filter_key = hit.key
        nation_label = hit.label
        relationships = [
            rel
            for rel in relationships
            if rel["overlord"]["key"] == filter_key or rel["subject"]["key"] == filter_key
        ]
        coalition_rows = [row for row in coalition_rows if row["target"]["key"] == filter_key]
    as_overlord = [rel for rel in relationships if rel["overlord"]["key"] == filter_key] if filtered else []
    as_subject = [rel for rel in relationships if rel["subject"]["key"] == filter_key] if filtered else []
    if filtered:
        kept = set()
        for rel in relationships:
            for row in rel["loyalty"]:
                kept.add(row["where"])
            for row in rel["unions"]:
                kept.add(row["where"])
        for row in coalition_rows:
            kept.add(row["where"])
        unknown = [row for row in unknown if row["where"] in kept]
    return {
        "command": "npc subjects",
        "cycle": cycle_n,
        "season": season_name,
        "year": year,
        "world": {"label": ctx["world_label"], "nations": ctx["nations"]},
        "history": {
            "label": ctx["history_label"],
            "snapshots": ctx["snapshots"],
            "latest_cycle": ctx["latest_cycle"],
        },
        "nation": nation_label if filtered else None,
        "filtered": filtered,
        "missing_files": list(missing_files or []),
        "relationships": relationships,
        "as_overlord": as_overlord,
        "as_subject": as_subject,
        "coalitions": coalition_rows,
        "unknown": unknown,
    }


def _loyalty_lines(rows: list[dict]) -> list[str]:
    if not rows:
        return ["Loyalty: none"]
    lines = []
    for index, row in enumerate(rows, start=1):
        prefix = "Loyalty" if len(rows) == 1 else f"Loyalty {index}"
        lines.append(f"{prefix} tier: {shown(row['tier'])}")
        lines.append(f"Cycles served: {shown(row['cycles_served'])}")
        lines.append(f"Discontent: {shown(row['discontent'])}")
        lines.append(f"Last roll: {shown(row['last_roll'])}")
        lines.append(f"Last outcome: {shown(row['last_outcome'])}")
        lines.append(f"Last cycle rolled: {shown(row['last_cycle_rolled'])}")
        lines.append(f"Loyalty roll due: {'yes' if row['roll_due'] else 'no'}")
        if row["origin_class"]:
            lines.append(f"Origin: {row['origin_class']}")
        if row["since_cycle"] is not None:
            lines.append(f"Since cycle: {row['since_cycle']}")
        if row["basis"]:
            lines.append(f"Basis: {row['basis']}")
        if row["notes"]:
            lines.append(f"Notes: {row['notes']}")
    return lines


def _union_lines(rows: list[dict]) -> list[str]:
    if not rows:
        return ["Union: none"]
    lines = []
    for index, row in enumerate(rows, start=1):
        prefix = "Union" if len(rows) == 1 else f"Union {index}"
        lines.append(f"{prefix}: {shown(row['type'])}")
        lines.append(f"Cycles left: {shown(row['cycles_left'])}")
        lines.append(f"Union status: {shown(row['status'])}")
        lines.append(f"Flag: {row['flag'] or 'none'}")
        if row["cycle_formed"] is not None:
            lines.append(f"Formed cycle: {row['cycle_formed']}")
    return lines


def _relationship_lines(rows: list[dict]) -> list[str]:
    if not rows:
        return ["None."]
    lines = []
    for index, rel in enumerate(rows):
        if index:
            lines.append("")
        lines.append(f"{rel['overlord']['name']} -> {rel['subject']['name']}")
        lines.append(f"Overlord provinces: {rel['overlord']['provinces']}")
        lines.append(f"Subject provinces: {rel['subject']['provinces']}")
        lines.extend(_loyalty_lines(rel["loyalty"]))
        lines.extend(_union_lines(rel["unions"]))
    return lines


def _unknown_lines(rows: list[dict]) -> list[str]:
    lines = ["Unknown nations:"]
    if not rows:
        lines.append("None.")
        return lines
    for row in rows:
        extra = ""
        if row["via"] == "ambiguous" and row["matches"]:
            extra = " matches " + ", ".join(row["matches"])
        lines.append(f"{row['name']}\t{row['where']}\t{row['role']}\t{row['via']}{extra}")
    return lines


def format_subjects(report: dict) -> str:
    season = f" {report['season']}" if report.get("season") else ""
    lines = [
        f"Subjects for cycle {report['cycle']} (year {report['year']}){season}.",
        f"World: {report['world']['label']} ({report['world']['nations']} nations).",
        (
            f"History: {report['history']['label']} "
            f"({report['history']['snapshots']} snapshots, latest cycle {report['history']['latest_cycle']})."
        ),
    ]
    if report["history"]["latest_cycle"] and report["history"]["latest_cycle"] < report["cycle"]:
        lines.append(f"Latest history snapshot is cycle {report['history']['latest_cycle']}.")
    if report.get("nation"):
        lines.append(f"Nation: {report['nation']}")
    if report["missing_files"]:
        lines.append("Missing files:")
        lines.extend(report["missing_files"])
    if report["filtered"]:
        lines.append("As overlord:")
        lines.extend(_relationship_lines(report["as_overlord"]))
        lines.append("As subject:")
        lines.extend(_relationship_lines(report["as_subject"]))
    else:
        lines.append("Relationships:")
        lines.extend(_relationship_lines(report["relationships"]))
    lines.append("Coalitions:")
    if not report["coalitions"]:
        lines.append("None.")
    else:
        for row in report["coalitions"]:
            penalty = ""
            if row["diplomacy_penalty"] is not None:
                penalty = f"\tpenalty {row['diplomacy_penalty']}"
            lines.append(
                f"{row['target']['name']}\t{row['candidate']['name']}\t{row['row_type'] or '(blank)'}\t"
                f"{row['lockout']}\tstatus {shown(row['status'])}{penalty}"
            )
    lines.extend(_unknown_lines(report["unknown"]))
    return "\n".join(lines)


def _index_named(rows: list[dict], resolver: name_key.NameResolver, field: str, role: str, unknown: list[dict], seen: set[tuple]) -> dict[str, list]:
    buckets: dict[str, list] = {}
    for row in rows:
        hit = resolver.resolve(row[field])
        _remember(unknown, seen, hit, row[field], row["where"], role)
        if hit.via == "ambiguous" or not hit.key:
            continue
        buckets.setdefault(hit.key, []).append(row)
    return buckets


def _assess_traits(sections: list[dict], raw_name: str, personality: str, resolver: name_key.NameResolver, sheet_missing: bool) -> dict:
    info = {
        "sheet_missing": sheet_missing,
        "sections": 0,
        "wrong_class": None,
        "expected_class": personality,
        "trait_count": None,
        "weaknesses": 0,
        "duplicate": False,
        "unnamed": False,
    }
    if sheet_missing:
        return info
    matched = [section for section in sections if _same_nation(resolver, section["name"], raw_name)]
    info["sections"] = len(matched)
    if not matched:
        return info
    right = [section for section in matched if section["class"] == personality]
    if right:
        chosen = right[0]
    else:
        chosen = matched[0]
        info["wrong_class"] = chosen["class"]
    info["duplicate"] = len(matched) > 1
    info["trait_count"] = len(chosen["traits"])
    info["weaknesses"] = len(chosen["weaknesses"])
    info["unnamed"] = any(not trait["named"] for trait in chosen["traits"])
    return info


def trait_lines(info: dict) -> list[str]:
    if info["sheet_missing"]:
        return ["Trait sheet missing."]
    if info["sections"] == 0:
        return ["Missing nation section."]
    lines = []
    if info["wrong_class"]:
        lines.append(f"Trait section is under {info['wrong_class']}, expected {info['expected_class']}.")
    if info["duplicate"]:
        lines.append("Trait section appears twice.")
    count = info["trait_count"] if info["trait_count"] is not None else 0
    lines.append(f"traits {count}/{TRAIT_COUNT}, weakness {info['weaknesses']}/1")
    if info["unnamed"]:
        lines.append("A trait line has no name.")
    return lines


def _level_shown(row: dict, name: str) -> str:
    """The cell text. A list with no saved text is joined with '/'."""
    text = row.get(f"{name}_text")
    if isinstance(text, str) and text != "":
        return text
    values = row.get(name)
    if isinstance(values, list):
        if not values:
            return "(blank)"
        return "/".join(str(item) for item in values)
    return shown(values)


def _growth_lines(matching: list[dict], file_missing: bool, due: bool, last_cycle: int | None) -> list[str]:
    if file_missing:
        return ["growth pass due", "specials_growth.csv missing."]
    lines = []
    if due:
        lines.append("growth pass due")
        if last_cycle is not None:
            lines.append(f"Last logged cycle: {last_cycle}")
    for row in matching:
        lines.append(
            f"growth logged: {shown(row['type'])}, provinces {shown(row['provinces'])}, "
            f"levels {_level_shown(row, 'levels_before')} -> {_level_shown(row, 'levels_after')}, "
            f"note: {shown(row['note'])}"
        )
    return lines


def _armies_line(row: dict | None, file_missing: bool) -> str:
    if file_missing:
        return "starting_armies.csv missing."
    if row is None:
        return "Missing starting armies baseline."
    return (
        f"Starting armies: present (tier {shown(row['tier'])}, provinces {shown(row['provinces'])}, "
        f"army {force_text(row['army_size'])}, fleet {force_text(row['fleet_size'])})."
    )


def _tech_line(present: bool, file_missing: bool) -> str:
    if file_missing:
        return "npc_tech.csv missing."
    if not present:
        return "Missing tech row."
    return "Tech row: present."


def build_specials_report(
    ledger: Path,
    data_dir: Path,
    root: Path,
    cycle: int,
    season: str | None,
    *,
    world: str | None = None,
    personalities: Path | None = None,
    growth: Path | None = None,
    armies: Path | None = None,
    tech: Path | None = None,
    traits: Path | None = None,
    missing_files: list[str] | None = None,
    specials_ledger: str | None = None,
    personality_note: str = "",
) -> dict:
    cycle_n, season_name, year = _clock(data_dir, cycle, season)
    ctx = _open_map(data_dir, root, world, cycle_n)
    resolver = name_key.load_resolver(ledger, data_dir, world=ctx["world"])
    specials_path = Path(specials_ledger) if specials_ledger else None
    npc_ledger._attach_name_aliases(resolver, ledger, root, specials_path)
    unknown: list[dict] = []
    seen: set[tuple] = set()
    personality_rows = parse_personalities(personalities) if personalities is not None else []
    growth_parsed = parse_growth(growth) if growth is not None else {"rows": [], "has_cycle": False}
    army_rows = parse_armies(armies) if armies is not None else []
    tech_rows = npc_ledger.parse_tech(tech) if tech is not None else []
    for row in tech_rows:
        row["where"] = f"{tech.name}:{row['line']}"
    trait_sections = parse_traits(traits) if traits is not None else []
    if traits is not None:
        for section in trait_sections:
            hit = resolver.resolve(section["name"])
            _remember(unknown, seen, hit, section["name"], f"{traits.name}:{section['line']}", "traits")
    growth_buckets = _index_named(growth_parsed["rows"], resolver, "nation", "growth", unknown, seen)
    army_buckets = _index_named(army_rows, resolver, "nation", "armies", unknown, seen)
    tech_buckets = _index_named(tech_rows, resolver, "nation", "tech", unknown, seen)
    specials = []
    others = []
    for row in personality_rows:
        hit = resolver.resolve(row["nation"])
        _remember(unknown, seen, hit, row["nation"], row["where"], "personality")
        if row["class"] is None:
            others.append({"name": hit.label or row["nation"], "personality": row["personality"], "key": hit.key})
            continue
        key = hit.key
        nation_growth = growth_buckets.get(key, [])
        matching = [item for item in nation_growth if growth_matches(item, cycle_n, growth_parsed["has_cycle"])]
        logged_cycles = [item["cycle"] for item in nation_growth if item["cycle"] is not None]
        last_cycle = max(logged_cycles) if logged_cycles else None
        growth_missing = growth is None
        due = growth_missing or not matching
        army = None
        if key in army_buckets:
            army = army_buckets[key][0]
        traits_info = _assess_traits(trait_sections, row["nation"], row["class"], resolver, traits is None)
        if hit.resolved and hit.nation_id and hit.nation_id in ctx["world_ids"]:
            count = ctx["counts"].get(int(hit.nation_id), 0)
            provinces = f"{count} (history through cycle {cycle_n})"
        else:
            provinces = "not on the published map"
        specials.append(
            {
                "name": hit.label or row["nation"],
                "key": key,
                "resolved": bool(hit.resolved),
                "personality": row["class"],
                "personality_raw": row["personality"],
                "cycle_rolled": row["cycle_rolled"],
                "seed": row["seed"],
                "provinces": provinces,
                "growth_due": due,
                "last_growth_cycle": last_cycle,
                "growth": [
                    {
                        "cycle": item["cycle"],
                        "type": item["type"],
                        "provinces": item["provinces"],
                        "levels_before": item["levels_before"],
                        "levels_after": item["levels_after"],
                        "levels_before_text": item.get("levels_before_text") or "",
                        "levels_after_text": item.get("levels_after_text") or "",
                        "note": item["note"],
                    }
                    for item in matching
                ],
                "growth_lines": _growth_lines(matching, growth_missing, due, last_cycle),
                "traits": traits_info,
                "trait_lines": trait_lines(traits_info),
                "armies_missing": armies is not None and army is None,
                "armies_line": _armies_line(army, armies is None),
                "tech_missing": tech is not None and key not in tech_buckets,
                "tech_line": _tech_line(key in tech_buckets, tech is None),
            }
        )
    specials.sort(key=lambda row: row["name"].casefold())
    others.sort(key=lambda row: row["name"].casefold())
    return {
        "command": "npc specials-due",
        "header": GM_ONLY,
        "gm_only": True,
        "cycle": cycle_n,
        "season": season_name,
        "year": year,
        "world": {"label": ctx["world_label"], "nations": ctx["nations"]},
        "history": {
            "label": ctx["history_label"],
            "snapshots": ctx["snapshots"],
            "latest_cycle": ctx["latest_cycle"],
        },
        "missing_files": list(missing_files or []),
        "specials_ledger": specials_ledger or "",
        "personality_path": "" if personalities is None else str(personalities),
        "personality_note": personality_note or "",
        "traits_path": "" if traits is None else str(traits),
        "specials": specials,
        "others": others,
        "unknown": unknown,
        "note": (
            "specials_growth.py is not in this repo. Point it at data/ in a current clone, "
            "not map-push-autumn/data/."
        ),
    }


def format_specials(report: dict) -> str:
    season = f" {report['season']}" if report.get("season") else ""
    lines = [
        GM_ONLY,
        f"Specials due for cycle {report['cycle']} (year {report['year']}){season}.",
    ]
    if report.get("specials_ledger"):
        lines.append(f"Specials ledger: {report['specials_ledger']}")
    if report.get("personality_path"):
        lines.append(f"Personality: {report['personality_path']}")
    elif PERSONALITY_NAME in (report.get("missing_files") or []):
        lines.append("Personality: missing")
    if report.get("traits_path"):
        lines.append(f"Traits: {report['traits_path']}")
    elif TRAITS_NAME in (report.get("missing_files") or []):
        lines.append("Traits: missing")
    if report.get("personality_note"):
        lines.append(report["personality_note"])
    lines.extend([
        f"World: {report['world']['label']} ({report['world']['nations']} nations).",
        (
            f"History: {report['history']['label']} "
            f"({report['history']['snapshots']} snapshots, latest cycle {report['history']['latest_cycle']})."
        ),
        report["note"],
    ])
    if report["history"]["latest_cycle"] and report["history"]["latest_cycle"] < report["cycle"]:
        lines.append(f"Latest history snapshot is cycle {report['history']['latest_cycle']}.")
    if report["missing_files"]:
        lines.append("Missing files:")
        lines.extend(report["missing_files"])
    if not report["specials"]:
        lines.append("No expansionist, colonizer, or underdog rows.")
    for row in report["specials"]:
        lines.append("")
        lines.append(row["name"])
        if not row["resolved"]:
            lines.append("Unresolved name.")
        lines.append(f"Class: {row['personality']}")
        lines.append(f"Map provinces: {row['provinces']}")
        if row["cycle_rolled"] is not None:
            lines.append(f"Rolled cycle: {row['cycle_rolled']}")
        lines.extend(row["growth_lines"])
        lines.extend(row["trait_lines"])
        lines.append(row["armies_line"])
        lines.append(row["tech_line"])
    if report["others"]:
        lines.append("")
        lines.append("Other personalities:")
        for row in report["others"]:
            lines.append(f"{row['name']}\t{row['personality']}")
    lines.append("")
    lines.extend(_unknown_lines(report["unknown"]))
    return "\n".join(lines)


def personality_file(explicit: Path | None, specials: Path, ledger: Path) -> tuple[Path | None, str]:
    """npc_personality.csv from the specials ledger, then the main ledger.

    The file should live in exactly one of those folders. When both have a
    copy, the specials ledger is the one that is read.
    """
    if explicit is not None:
        return explicit, ""
    specials_path = Path(specials) / PERSONALITY_NAME
    main_path = Path(ledger) / PERSONALITY_NAME
    if specials_path.resolve() == main_path.resolve():
        return (main_path if main_path.is_file() else None), ""
    specials_has = specials_path.is_file()
    main_has = main_path.is_file()
    if specials_has and main_has:
        note = (
            "npc_personality.csv is in both the specials ledger and the main ledger. "
            f"Using {specials_path}. Keep this file in exactly one folder."
        )
        return specials_path, note
    if specials_has:
        return specials_path, ""
    if main_has:
        return main_path, ""
    return None, ""


def _name_labels(value: str) -> set[str]:
    text = str(value).strip()
    if not text:
        return set()
    return {text.casefold(), name_key.normalize_name(text)}


def _map_records(resolver: name_key.NameResolver) -> list[dict]:
    rows = [record for record in resolver.by_id.values() if record.get("source") == "nation_id_map"]
    rows.sort(key=lambda record: str(record.get("display") or "").casefold())
    return rows


def _army_hits_record(army: str, record: dict, resolver: name_key.NameResolver) -> bool:
    labels = _name_labels(army)
    wanted: set[str] = set()
    if record.get("display"):
        wanted |= _name_labels(str(record["display"]))
    if record.get("sheet_id"):
        wanted |= _name_labels(str(record["sheet_id"]))
    if labels & wanted:
        return True
    hit = resolver.resolve(army)
    return bool(hit.resolved and hit.key == str(record["id"]))


def build_alias_check(ledger: Path, data_dir: Path, root: Path, specials: Path | None = None) -> dict:
    """Gaps a GM fills in name_aliases.csv. Reads only. Does not fail the process."""
    import npc_runner

    specials_dir = specials
    if specials_dir is None:
        setting = npc_runner.configured_specials_ledger(ledger)
        specials_dir = npc_runner.resolve_specials_ledger(None, ledger, root, setting)
    world = private_ledger.load_world(data_dir)
    resolver = name_key.load_resolver(ledger, data_dir, world=world)
    alias_paths = npc_ledger._attach_name_aliases(resolver, ledger, root, specials_dir)
    records = _map_records(resolver)
    armies_path = Path(specials_dir) / ARMIES_NAME
    armies_missing = not armies_path.is_file()
    map_path = Path(ledger) / name_key.NATION_ID_MAP
    map_missing = not map_path.is_file()
    army_names: list[str] = []
    if not armies_missing:
        for row in parse_armies(armies_path):
            army_names.append(row["nation"])
    missing = []
    if not map_missing and not armies_missing:
        for record in records:
            if any(_army_hits_record(army, record, resolver) for army in army_names):
                continue
            missing.append(
                {
                    "name": str(record.get("display") or record["id"]),
                    "nation_id": str(record["id"]),
                    "sheet_id": str(record.get("sheet_id") or ""),
                }
            )
    orphans = []
    if not armies_missing and not map_missing:
        seen: set[str] = set()
        for army in army_names:
            marker = name_key.normalize_name(army)
            if marker in seen:
                continue
            seen.add(marker)
            if any(_army_hits_record(army, record, resolver) for record in records):
                continue
            orphans.append(army)
    missing.sort(key=lambda row: row["name"].casefold())
    orphans.sort(key=str.casefold)
    return {
        "command": "npc aliases --check",
        "alias_files": [str(path) for path in alias_paths],
        "armies": "" if armies_missing else str(armies_path),
        "armies_missing": armies_missing,
        "map_missing": map_missing,
        "missing": missing,
        "orphans": orphans,
    }


def format_alias_check(report: dict) -> str:
    lines = ["Name alias check."]
    if report["alias_files"]:
        lines.append("Alias file: " + ", ".join(report["alias_files"]))
    else:
        lines.append("Alias file: none")
    if report["map_missing"]:
        lines.append("nation_id_map.csv: missing")
    if report["armies_missing"]:
        lines.append("starting_armies.csv: missing")
    elif report["armies"]:
        lines.append(f"starting_armies.csv: {report['armies']}")
    lines.append("No starting_armies row under the nation name, sheet id, or an alias:")
    if report["map_missing"] or report["armies_missing"]:
        lines.append("Not checked.")
    elif not report["missing"]:
        lines.append("None.")
    else:
        for row in report["missing"]:
            lines.append(f"{row['name']}\t{row['nation_id']}\t{row['sheet_id']}")
    lines.append("starting_armies names that resolve to no nation:")
    if report["armies_missing"] or report["map_missing"]:
        lines.append("Not checked.")
    elif not report["orphans"]:
        lines.append("None.")
    else:
        lines.extend(report["orphans"])
    return "\n".join(lines)
