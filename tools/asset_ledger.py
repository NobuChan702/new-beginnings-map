"""Append-only nation resource ledger and the generated state of play.

Corrections are new adjustment lines. An opening line seeds one nation and
resource from the sheet. A second opening for that pair is refused.

Amounts on spend and loss are magnitudes: 40 gold spent removes 40. Income
and capture add a positive amount. Trade and adjustment use a signed amount.
The balance is the opening plus those deltas. A stored finish or a rewritten
line is never required.

War and annexation lines are written by the seasonal passes. An annexation
line carries the annexed nation's stock passing to the annexer, signed as
written. A war line's goods amounts are signed as written (spoils taken are
positive), while a war line's manpower amount is the count of men lost,
removed from the pool at its magnitude whatever sign the pass wrote it with.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

import season_clock

import build_queue
import name_key
import private_ledger
import province_counts

RESOURCES_NAME = "ledger_resources.json"
KINDS = ("opening", "income", "spend", "loss", "capture", "trade", "adjustment", "war", "annexation")
INFLOWS = {"income", "capture"}
OUTFLOWS = {"spend", "loss"}
SIGNED = {"trade", "adjustment", "annexation"}

NATION_HEADERS = ("nation_id", "nation", "short_name", "name", "player", "id", "short")
RESOURCE_HEADERS = ("resource", "item", "good")
AMOUNT_HEADERS = ("amount", "balance", "qty", "quantity", "value", "stock")
SKIP_HEADERS = {"note", "notes", "source", "cycle", "season", "date", "comment", "reason", "status"}


def load_resources(data_dir: Path) -> dict:
    path = data_dir / RESOURCES_NAME
    if not path.is_file():
        return {"canonical": [], "aliases": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("ledger resource table must be an object")
    return data


def _resource_key(name: str) -> str:
    return " ".join(str(name).strip().casefold().replace("_", " ").split())


def canon_resource(name: str, table: dict) -> str:
    key = _resource_key(name)
    if not key:
        raise ValueError("resource is empty")
    aliases = {}
    for raw, target in (table.get("aliases") or {}).items():
        aliases[_resource_key(raw)] = _resource_key(target).replace(" ", "_")
    if key in aliases:
        return aliases[key]
    underscored = key.replace(" ", "_")
    if underscored in aliases:
        return aliases[underscored]
    return underscored


def parse_amount(value, where: str) -> int:
    if isinstance(value, bool) or value is None or str(value).strip() == "":
        raise ValueError(f"{where} needs an amount")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"{where} amount must be a whole number")
        return int(value)
    text = str(value).strip().replace(",", "").replace("_", "")
    sign = 1
    if text[:1] in "+-":
        sign = -1 if text[0] == "-" else 1
        text = text[1:]
    if not text.isdigit():
        raise ValueError(f"{where} amount must be a whole number, got {value!r}")
    return sign * int(text)


def signed_delta(kind: str, amount: int, where: str, resource: str = "") -> int:
    if kind in INFLOWS:
        if amount <= 0:
            raise ValueError(f"{where} {kind} amount must be positive")
        return amount
    if kind in OUTFLOWS:
        if amount == 0:
            raise ValueError(f"{where} {kind} amount must not be zero")
        return -abs(amount)
    if kind == "opening":
        return amount
    if kind == "war":
        if amount == 0:
            raise ValueError(f"{where} {kind} amount must not be zero")
        if str(resource).strip().casefold() == "manpower":
            return -abs(amount)
        return amount
    if kind in SIGNED:
        if amount == 0:
            raise ValueError(f"{where} {kind} amount must not be zero")
        return amount
    raise ValueError(f"{where} unknown kind {kind!r}")


def _event_key(row: dict, clock: dict, where: str) -> tuple[int, int] | None:
    """Season ordering key. None means an opening seed that applies from the start."""
    has_season = row.get("cycle") not in (None, "") and str(row.get("season") or "").strip()
    raw_date = str(row.get("date") or row.get("at") or "").strip()
    described = None
    if raw_date:
        described = season_clock.describe(season_clock.parse_when(raw_date, clock), clock)
        if described.get("before_cycle_1"):
            raise ValueError(f"{where} date {raw_date} is before cycle 1")
    if has_season:
        cycle = parse_amount(row.get("cycle"), f"{where} cycle")
        season = season_clock.canonical_season(clock, str(row["season"]))
        if cycle < 1:
            raise ValueError(f"{where} cycle {cycle} is before cycle 1")
        if described is not None and (described["cycle"] != cycle or described["season"] != season):
            raise ValueError(
                f"{where} date {raw_date} is Cycle {described['cycle']} {described['season']}, "
                f"not Cycle {cycle} {season}"
            )
        return cycle, season_clock.season_index(clock, season)
    if described is not None:
        return described["cycle"], season_clock.season_index(clock, described["season"])
    if str(row.get("kind") or "").strip().casefold() == "opening":
        return None
    raise ValueError(f"{where} needs a cycle and season, or a date")


def fold_events(rows: list[dict], clock: dict, resources: dict, index: dict | None) -> list[dict]:
    events = []
    seen_ids = set()
    openings: set[tuple[str, str]] = set()
    displays: dict[str, str] = {}
    for number, row in enumerate(rows, start=1):
        where = f"ledger.jsonl:{number}"
        kind = str(row.get("kind") or "").strip().casefold()
        if kind not in KINDS:
            raise ValueError(f"{where} kind {kind!r} is not one of {', '.join(KINDS)}")
        ident = str(row.get("id") or "").strip()
        if not ident:
            raise ValueError(f"{where} needs an id")
        if ident in seen_ids:
            raise ValueError(f"{where} repeats id {ident}")
        seen_ids.add(ident)
        resource = canon_resource(str(row.get("resource") or ""), resources)
        amount = parse_amount(row.get("amount"), where)
        delta = signed_delta(kind, amount, where, resource)
        key, display = build_queue.canon_pair(str(row.get("nation") or ""), index, where)
        displays.setdefault(key, display)
        if kind == "opening":
            pair = (key, resource)
            if pair in openings:
                raise ValueError(
                    f"{where} repeats the opening balance for {displays[key]} {resource}. "
                    "Corrections are adjustment lines."
                )
            openings.add(pair)
        cycle_season = _event_key(row, clock, where)
        events.append(
            {
                "id": ident,
                "kind": kind,
                "nation_key": key,
                "nation": displays[key],
                "resource": resource,
                "amount": amount,
                "delta": delta,
                "key": cycle_season,
                "cycle": None if cycle_season is None else cycle_season[0],
                "season": None if cycle_season is None else season_clock.season_names(clock)[cycle_season[1]],
                "date": str(row.get("date") or ""),
                "reason": str(row.get("reason") or ""),
                "source": str(row.get("source") or ""),
            }
        )
    return events


def _included(event: dict, query: tuple[int, int]) -> bool:
    if event["key"] is None:
        return True
    return event["key"] <= query


def balances(events: list[dict], query: tuple[int, int], nation_key: str | None = None) -> dict[tuple[str, str], int]:
    totals: dict[tuple[str, str], int] = {}
    for event in events:
        if nation_key is not None and event["nation_key"] != nation_key:
            continue
        if not _included(event, query):
            continue
        pair = (event["nation_key"], event["resource"])
        totals[pair] = totals.get(pair, 0) + event["delta"]
    return totals


def resource_order(table: dict) -> list[str]:
    return [_resource_key(name).replace(" ", "_") for name in table.get("canonical") or []]


def _sort_resources(names: list[str], table: dict) -> list[str]:
    order = {name: index for index, name in enumerate(resource_order(table))}
    return sorted(names, key=lambda name: (0, order[name]) if name in order else (1, name))


def format_balance(events: list[dict], query: tuple[int, int], clock: dict, table: dict, nation_key: str | None = None) -> str:
    cycle, index = query
    season = season_clock.season_names(clock)[index]
    year = season_clock.year_of(clock, cycle)
    totals = balances(events, query, nation_key)
    lines = [f"Balances through Cycle {cycle} {season} ({year})."]
    if not totals:
        lines.append("None.")
        return "\n".join(lines)
    names = {}
    for event in events:
        names.setdefault(event["nation_key"], event["nation"])
    lines.append("nation\tresource\tamount")
    rows = []
    by_nation: dict[str, list[str]] = {}
    for (key, resource), amount in totals.items():
        by_nation.setdefault(key, []).append(resource)
    for key in sorted(by_nation, key=lambda item: names.get(item, item).casefold()):
        for resource in _sort_resources(by_nation[key], table):
            rows.append(f"{names.get(key, key)}\t{resource}\t{totals[(key, resource)]}")
    lines.extend(rows)
    nations = len(by_nation)
    lines.append(f"{nations} nation." if nations == 1 else f"{nations} nations.")
    return "\n".join(lines)


def format_history(events: list[dict], nation_key: str) -> str:
    rows = [event for event in events if event["nation_key"] == nation_key]
    if not rows:
        return "None."
    lines = [rows[0]["nation"]]
    for event in rows:
        when = "opening seed" if event["key"] is None else f"Cycle {event['cycle']} {event['season']}"
        sign = f"{event['delta']:+d}"
        lines.append(
            "\t".join(
                [
                    event["id"],
                    event["kind"],
                    event["resource"],
                    sign,
                    when,
                    build_queue._clean(event["reason"]),
                    build_queue._clean(event["source"]),
                ]
            )
        )
    lines.append(f"{len(rows)} lines.")
    return "\n".join(lines)


def _header_key(cell: str) -> str:
    return " ".join(str(cell).strip().casefold().replace("_", " ").split()).replace(" ", "_")


def load_sheet(path: Path, resources: dict) -> list[dict]:
    """Wide or long CSV of per-nation figures. Headers are matched loosely."""
    if not path.is_file():
        raise ValueError(f"sheet export not found: {path}")
    text = path.read_text(encoding="utf-8-sig")
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        kept.append(line)
    if not kept:
        raise ValueError("sheet export has no rows")
    parsed = list(csv.reader(kept))
    header = [_header_key(cell) for cell in parsed[0]]
    if not any(cell in NATION_HEADERS for cell in header):
        raise ValueError(
            "sheet needs a nation column (nation, nation_id, id, name, or short_name) "
            "and resource columns, or nation, resource, and amount"
        )
    nation_col = 0
    for preferred in NATION_HEADERS:
        if preferred in header:
            nation_col = header.index(preferred)
            break
    resource_col = next((index for index, cell in enumerate(header) if cell in RESOURCE_HEADERS), None)
    amount_col = next((index for index, cell in enumerate(header) if cell in AMOUNT_HEADERS), None)
    found = []
    seen = set()
    if resource_col is not None and amount_col is not None:
        for row in parsed[1:]:
            if len(row) <= max(nation_col, resource_col, amount_col):
                raise ValueError(f"sheet row is short: {row!r}")
            nation = row[nation_col].strip()
            if not nation:
                continue
            resource = canon_resource(row[resource_col], resources)
            amount = parse_amount(row[amount_col], f"sheet {nation} {resource}")
            pair = (private_ledger.norm_label(nation), resource)
            if pair in seen:
                raise ValueError(f"sheet lists {nation} {resource} twice")
            seen.add(pair)
            found.append({"nation": nation, "resource": resource, "amount": amount})
        return found
    resource_cols = []
    for index, cell in enumerate(header):
        if index == nation_col or cell in SKIP_HEADERS or cell in NATION_HEADERS:
            continue
        if not cell:
            continue
        resource_cols.append((index, canon_resource(cell, resources)))
    if not resource_cols:
        raise ValueError("sheet has no resource columns")
    nations_seen = set()
    for row in parsed[1:]:
        if len(row) <= nation_col:
            raise ValueError(f"sheet row is short: {row!r}")
        nation = row[nation_col].strip()
        if not nation:
            continue
        marker = private_ledger.norm_label(nation)
        if marker in nations_seen:
            raise ValueError(f"sheet lists {nation} twice")
        nations_seen.add(marker)
        for index, resource in resource_cols:
            if index >= len(row) or not str(row[index]).strip():
                continue
            amount = parse_amount(row[index], f"sheet {nation} {resource}")
            found.append({"nation": nation, "resource": resource, "amount": amount})
    return found


def settle_rows(
    events: list[dict],
    sheet_rows: list[dict],
    query: tuple[int, int],
    index: dict | None,
    table: dict,
) -> list[dict]:
    """Mismatches only. Diff is ledger minus sheet. Resources the sheet omits are skipped."""
    totals = balances(events, query)
    names = {}
    for event in events:
        names.setdefault(event["nation_key"], event["nation"])
    mismatches = []
    for row in sheet_rows:
        key, display = build_queue.canon_pair(row["nation"], index, "settle-check")
        names.setdefault(key, display)
        ledger = totals.get((key, row["resource"]), 0)
        sheet = row["amount"]
        if ledger == sheet:
            continue
        mismatches.append(
            {
                "nation": names.get(key, display),
                "nation_key": key,
                "resource": row["resource"],
                "ledger": ledger,
                "sheet": sheet,
                "diff": ledger - sheet,
            }
        )
    order = {name: pos for pos, name in enumerate(resource_order(table))}
    mismatches.sort(key=lambda row: (row["nation"].casefold(), order.get(row["resource"], 100), row["resource"]))
    return mismatches


def format_settle(rows: list[dict], cycle: int, clock: dict) -> str:
    year = season_clock.year_of(clock, cycle)
    lines = [
        f"Winter settlement for Cycle {cycle} (year {year}). Ledger through Winter.",
        "Differences are ledger minus sheet.",
    ]
    if not rows:
        lines.append("None.")
        return "\n".join(lines)
    lines.append("nation\tresource\tledger\tsheet\tdiff")
    for row in rows:
        diff = row["diff"]
        shown = f"{diff:+d}"
        lines.append(f"{row['nation']}\t{row['resource']}\t{row['ledger']}\t{row['sheet']}\t{shown}")
    count = len(rows)
    lines.append("1 mismatch." if count == 1 else f"{count} mismatches.")
    return "\n".join(lines)


def winter_query(clock: dict, cycle: int) -> tuple[int, int]:
    season = season_clock.canonical_season(clock, "Winter")
    return int(cycle), season_clock.season_index(clock, season)


def default_cycle(clock: dict, on_date: str | None, now: datetime | None = None) -> int:
    fields = build_queue.moment_fields(season_clock.parse_when(on_date, clock, now=now), clock)
    return fields["cycle"]


def load_events(ledger: Path, data_dir: Path, index: dict | None) -> tuple[list[dict], dict, dict]:
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    resources = load_resources(data_dir)
    rows = private_ledger.read_jsonl(ledger / private_ledger.LEDGER_NAME)
    return fold_events(rows, clock, resources, index), clock, resources


def add_event(
    ledger: Path,
    data_dir: Path,
    index: dict | None,
    kind: str,
    nation: str,
    resource: str,
    amount: int,
    reason: str,
    source: str,
    placed: dict,
    dry_run: bool,
) -> str:
    kind_name = str(kind).strip().casefold()
    if kind_name not in KINDS:
        raise ValueError(f"unknown kind {kind!r}")
    resources = load_resources(data_dir)
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    path = ledger / private_ledger.LEDGER_NAME
    existing = fold_events(private_ledger.read_jsonl(path), clock, resources, index)
    canon = canon_resource(resource, resources)
    key, _display = build_queue.canon_pair(nation, index, "ledger add")
    if kind_name == "opening" and any(event["nation_key"] == key and event["resource"] == canon and event["kind"] == "opening" for event in existing):
        raise ValueError(
            f"{nation} already has an opening {canon} balance. Corrections are adjustment lines."
        )
    signed_delta(kind_name, amount, "ledger add", canon)
    ident = private_ledger.next_id(private_ledger.read_jsonl(path), "e")
    record = {
        "id": ident,
        "kind": kind_name,
        "nation": str(nation).strip(),
        "resource": canon,
        "amount": int(amount),
        "reason": reason or "",
        "source": source or "",
        "cycle": placed["cycle"],
        "season": placed["season"],
    }
    if placed.get("date"):
        record["date"] = placed["date"]
    delta = signed_delta(kind_name, int(amount), "ledger add", canon)
    text = (
        f"{ident}\t{kind_name}\t{str(nation).strip()}\t{canon}\t{delta:+d}\t"
        f"Cycle {placed['cycle']} {placed['season']}\t{build_queue._clean(reason)}"
    )
    if dry_run:
        return text + "\n(dry-run: not writing)"
    private_ledger.append_jsonl(path, record)
    return text


def import_opening(ledger: Path, data_dir: Path, index: dict | None, sheet: Path, placed: dict, dry_run: bool) -> str:
    resources = load_resources(data_dir)
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    path = ledger / private_ledger.LEDGER_NAME
    existing = fold_events(private_ledger.read_jsonl(path), clock, resources, index)
    have = {(event["nation_key"], event["resource"]) for event in existing if event["kind"] == "opening"}
    rows = load_sheet(sheet, resources)
    if not rows:
        raise ValueError("sheet export has no amounts")
    planned = []
    seen = set()
    for row in rows:
        key, display = build_queue.canon_pair(row["nation"], index, "import-opening")
        pair = (key, row["resource"])
        if pair in seen or pair in have:
            raise ValueError(
                f"{display} already has an opening {row['resource']} balance, or the sheet repeats it. "
                "Nothing was written. Corrections are adjustment lines."
            )
        seen.add(pair)
        planned.append((row, key, display))
    ident_rows = private_ledger.read_jsonl(path)
    lines = []
    records = []
    for row, _key, display in planned:
        ident = private_ledger.next_id(ident_rows + records, "e")
        record = {
            "id": ident,
            "kind": "opening",
            "nation": row["nation"].strip(),
            "resource": row["resource"],
            "amount": row["amount"],
            "reason": "opening balance imported from sheet",
            "source": sheet.name,
            "cycle": placed["cycle"],
            "season": placed["season"],
        }
        if placed.get("date"):
            record["date"] = placed["date"]
        records.append(record)
        lines.append(f"{ident}\topening\t{display}\t{row['resource']}\t{row['amount']:+d}")
    text = "\n".join(lines + [f"{len(records)} opening lines."])
    if dry_run:
        return text + "\n(dry-run: not writing)"
    for record in records:
        private_ledger.append_jsonl(path, record)
    return text


def _province_line(key: str, index: dict, counts: dict[int, int], cycle: int) -> str:
    if key.isdigit() and (key in index["by_id"] or int(key) in counts):
        return f"Provinces: {counts.get(int(key), 0)} (map history through cycle {cycle})."
    return "Provinces: not on the published map."


def _section_builds(orders: list[dict], cycle: int, season: str, clock: dict) -> list[str]:
    buckets = build_queue.partition(orders, cycle, season, clock)
    lines = ["Due this season:"]
    lines.extend(build_queue._bucket(buckets["due"], "due"))
    lines.append("Pending:")
    lines.extend(build_queue._bucket(buckets["pending"], "pending"))
    lines.append("Still open, finish season already passed:")
    lines.extend(build_queue._bucket(buckets["overdue"], "overdue"))
    return lines


def render_state(
    ledger: Path,
    data_dir: Path,
    moment: datetime,
    nation: str | None = None,
    generated_at: datetime | None = None,
) -> str:
    world = private_ledger.load_world(data_dir)
    index = private_ledger.nation_index(world)
    resolver = name_key.load_resolver(ledger, data_dir, world=world)
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    resources = load_resources(data_dir)
    fields = build_queue.moment_fields(moment, clock)
    query = (fields["cycle"], season_clock.season_index(clock, fields["season"]))
    events = fold_events(private_ledger.read_jsonl(ledger / private_ledger.LEDGER_NAME), clock, resources, index)
    orders, warnings = build_queue.load_orders(ledger, data_dir, index)
    for warning in warnings:
        build_queue.eprint(warning)
    snaps = province_counts.load_snapshots(data_dir / "history")
    latest = province_counts.latest_cycle(snaps)
    counts = province_counts.history_counts(province_counts.owners_at_cycle(world, snaps, fields["cycle"]))
    stamp = generated_at if generated_at is not None else datetime.now(season_clock.zone_of(clock))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=season_clock.zone_of(clock))
    else:
        stamp = stamp.astimezone(season_clock.zone_of(clock))
    start, end = season_clock.season_window(clock, fields["cycle"], fields["season"])
    lines = [
        "State of play",
        f"Generated {stamp.isoformat(timespec='seconds')} by nb.py state.",
        "Computed from the private ledger, the build queue, map history, and the season clock. Do not edit this file by hand.",
        "Answer questions about stocks or build timing only by running these commands and quoting the output, never from memory.",
        "",
        f"As of {moment.astimezone(season_clock.zone_of(clock)).isoformat(timespec='seconds')}.",
        f"Cycle {fields['cycle']}",
        f"Year {fields['year']}",
        f"Season {fields['season']}",
        f"Window {start.isoformat()} – {end.isoformat()} ({clock['timezone']})",
        f"Provinces counted from map history through cycle {fields['cycle']}.",
    ]
    if latest < fields["cycle"]:
        lines.append(f"Latest history snapshot is cycle {latest}.")
    wanted = None
    if nation not in (None, ""):
        wanted, _display = build_queue.canon_pair(str(nation), index, "state")
    names: dict[str, str] = {}
    for event in events:
        names.setdefault(event["nation_key"], event["nation"])
    for order in orders:
        names.setdefault(order["nation_key"], order["nation"])
    if wanted is not None:
        names.setdefault(wanted, build_queue.canon_pair(str(nation), index, "state")[1])
    keys = [wanted] if wanted is not None else sorted(names, key=lambda item: names[item].casefold())
    if not keys:
        lines.append("")
        lines.append("No nations in the ledger or the build queue.")
        return "\n".join(lines)
    totals = balances(events, query)
    for key in keys:
        nation_orders = [order for order in orders if order["nation_key"] == key]
        lines.append("")
        lines.append(names[key])
        lines.append(_province_line(key, index, counts, fields["cycle"]))
        lines.append("Stocks:")
        resources_here = _sort_resources([resource for nkey, resource in totals if nkey == key], resources)
        if not resources_here:
            hit = resolver.resolve(names[key])
            if not name_key.hit_is_npc(hit):
                hit = resolver.resolve(key)
            if name_key.hit_is_npc(hit):
                lines.append("See `npc state`.")
            else:
                lines.append("None.")
        else:
            for resource in resources_here:
                lines.append(f"{resource}\t{totals[(key, resource)]}")
        lines.extend(_section_builds(nation_orders, fields["cycle"], fields["season"], clock))
    return "\n".join(lines)
