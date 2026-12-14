"""Build and recruit queue.

Finish seasons are computed from data/build_classes.json and the season clock.
The queue file is JSONL in the private ledger directory. An order line does
not store a finish. ``builds list``, ``builds due``, and ``state`` recompute it.

Standard work finishes at the end of the resolution season it was ordered in
(zero seasons forward). Heavy work finishes at the end of the next resolution
season (one season forward).

Opening is not a resolution season. An order placed during Opening is timed as
an order placed in the Winter that ended when that Opening began. Standard
Opening work finishes at the end of that Winter. Heavy Opening work finishes
at the end of the next Spring, which is Spring of the Opening's own cycle.
Opening of cycle 1 has no preceding Winter, so a standard order there is refused.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import season_clock

import private_ledger

CLASSES_NAME = "build_classes.json"


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def load_classes(data_dir: Path) -> dict:
    path = data_dir / CLASSES_NAME
    if not path.is_file():
        raise ValueError(f"missing {path}")
    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("build class table must be an object")
    for key in ("resolution_seasons", "heavy", "standard_steps", "heavy_steps", "opening_timed_as"):
        if key not in data:
            raise ValueError(f"build class table missing {key}")
    if int(data["standard_steps"]) < 0 or int(data["heavy_steps"]) < 0:
        raise ValueError("build steps must be at least 0")
    if str(data["opening_timed_as"]) != "preceding_winter":
        raise ValueError("opening_timed_as must be preceding_winter")
    if not data["resolution_seasons"] or not data["heavy"]:
        raise ValueError("build class table needs resolution seasons and a heavy list")
    return data


def normalize_item(item: str) -> str:
    text = str(item or "").strip().casefold().replace("_", " ").replace("-", " ")
    return " ".join(text.split())


def _heavy_keys(table: dict) -> set[str]:
    keys = set()
    for name in table["heavy"]:
        norm = normalize_item(name)
        keys.add(norm)
        if norm.endswith("s") and not norm.endswith("ss"):
            keys.add(norm[:-1])
    return keys


def classify(item: str, table: dict) -> dict:
    """Return timing class, the heavy name it matched, and how many seasons it takes.

    There is one Fort class. Fortress and castle aliases use Fort's heavy timing.
    A word inside the item counts, so ``coastal fort`` is heavy. Anything else,
    including recruits, roads, farms, and print shops, is standard.
    """
    aliases = {}
    for raw, target in (table.get("aliases") or {}).items():
        aliases[normalize_item(raw)] = normalize_item(target)
    heavy = _heavy_keys(table)
    display = {normalize_item(name): str(name) for name in table["heavy"]}

    def resolve(key: str) -> str | None:
        mapped = aliases.get(key, key)
        if mapped in heavy:
            return display.get(mapped) or display.get(mapped.rstrip("s")) or mapped
        if mapped.endswith("s") and mapped[:-1] in heavy:
            return display.get(mapped[:-1]) or mapped[:-1]
        return None

    key = normalize_item(item)
    if not key:
        raise ValueError("item is empty")
    matched = resolve(key)
    if matched is None:
        for word in key.split():
            matched = resolve(word)
            if matched is not None:
                break
    if matched is not None:
        return {"timing": "heavy", "matched": matched, "steps": int(table["heavy_steps"])}
    return {"timing": "standard", "matched": None, "steps": int(table["standard_steps"])}


def advance(cycle: int, season: str, steps: int, table: dict, clock: dict) -> tuple[int, str]:
    """Move ``steps`` resolution seasons forward from the order season.

    Zero steps finishes in that resolution season. Opening is not one.
    ``opening_timed_as`` is ``preceding_winter``: Opening sits just before
    Spring, on the Winter of the previous cycle. Zero steps from Opening of
    cycle N is Winter of cycle N-1. One step is Spring of cycle N. Opening
    of cycle 1 has no preceding Winter, so zero steps is before the clock.
    """
    count = int(steps)
    if count < 0:
        raise ValueError("steps must be at least 0")
    resolution = [season_clock.canonical_season(clock, name) for name in table["resolution_seasons"]]
    opening = season_clock.canonical_season(clock, table.get("opening_season", "Opening"))
    season_c = season_clock.canonical_season(clock, season)
    if season_c == opening:
        if str(table.get("opening_timed_as") or "") != "preceding_winter":
            raise ValueError("opening_timed_as must be preceding_winter")
        index = -1
    elif season_c in resolution:
        index = resolution.index(season_c)
    else:
        raise ValueError(f"{season} is not Opening or a resolution season")
    index += count
    cycle_n = int(cycle)
    span = len(resolution)
    while index >= span:
        index -= span
        cycle_n += 1
    while index < 0:
        index += span
        cycle_n -= 1
    if cycle_n < 1:
        raise ValueError(
            f"Opening of cycle {int(cycle)} has no preceding Winter, so this finish is before cycle 1"
        )
    return cycle_n, resolution[index]


def finish_for(cycle: int, season: str, item: str, table: dict, clock: dict) -> dict:
    kind = classify(item, table)
    finish_cycle, finish_season = advance(cycle, season, kind["steps"], table, clock)
    _start, end = season_clock.season_window(clock, finish_cycle, finish_season)
    return {
        "timing": kind["timing"],
        "matched": kind["matched"],
        "steps": kind["steps"],
        "cycle": int(finish_cycle),
        "season": finish_season,
        "year": season_clock.year_of(clock, finish_cycle),
        "end": end.isoformat(),
    }


def moment_fields(moment: datetime, clock: dict) -> dict:
    row = season_clock.describe(moment, clock)
    if row.get("before_cycle_1"):
        raise ValueError(f"{row['at']} is before cycle 1")
    local = datetime.fromisoformat(row["at"])
    return {
        "cycle": int(row["cycle"]),
        "season": str(row["season"]),
        "date": local.date().isoformat(),
        "year": int(row["year"]),
    }


def parse_cycle_season(text: str, clock: dict) -> tuple[int, str]:
    raw = str(text).strip()
    if "/" in raw:
        left, _, right = raw.partition("/")
    else:
        parts = raw.split()
        if len(parts) != 2:
            raise ValueError(f"{text!r} needs a cycle and a season, such as 6/Autumn")
        left, right = parts
    if not str(left).strip().isdigit():
        raise ValueError(f"{text!r} needs a cycle number")
    cycle = int(str(left).strip())
    if cycle < 1:
        raise ValueError(f"cycle {cycle} is before cycle 1")
    return cycle, season_clock.canonical_season(clock, right)


def _whole(value, where: str) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{where} must be a whole number")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"{where} must be a whole number")
        return int(value)
    text = str(value).strip().replace(",", "")
    sign = 1
    if text[:1] in "+-":
        sign = -1 if text[0] == "-" else 1
        text = text[1:]
    if not text.isdigit():
        raise ValueError(f"{where} must be a whole number, got {value!r}")
    return sign * int(text)


def fold_orders(rows: list[dict], table: dict, clock: dict, index: dict | None) -> tuple[list[dict], list[str]]:
    """Collapse order lines and later complete/cancel/disband lines. Finish is recomputed."""
    warnings: list[str] = []
    orders: dict[str, dict] = {}
    sequence: list[str] = []
    for number, row in enumerate(rows, start=1):
        where = f"builds.jsonl:{number}"
        kind = str(row.get("kind") or "").strip().casefold()
        ident = str(row.get("id") or "").strip()
        if not ident:
            raise ValueError(f"{where} needs an id")
        if kind == "order":
            if ident in orders:
                raise ValueError(f"{where} repeats order {ident}")
            for banned in ("finish", "finish_cycle", "finish_season"):
                if banned in row:
                    warnings.append(f"{ident}: ignoring {banned}; the finish season is computed")
            if "status" in row:
                warnings.append(f"{ident}: ignoring status; complete and cancel are separate lines")
            item = str(row.get("item") or "").strip()
            if not item:
                raise ValueError(f"{where} needs an item")
            qty = _whole(row.get("qty", 1), f"{where} qty")
            if qty < 1:
                raise ValueError(f"{where} qty must be at least 1")
            location = str(row.get("location") or "").strip()
            if not location:
                raise ValueError(f"{where} needs a location")
            if row.get("cycle") in (None, "") or not str(row.get("season") or "").strip():
                raise ValueError(f"{where} needs cycle and season")
            cycle = _whole(row.get("cycle"), f"{where} cycle")
            season = season_clock.canonical_season(clock, str(row["season"]))
            key, display = canon_pair(str(row.get("nation") or ""), index, where)
            done = finish_for(cycle, season, item, table, clock)
            orders[ident] = {
                "id": ident,
                "nation_key": key,
                "nation": display,
                "item": item,
                "timing": done["timing"],
                "matched": done["matched"],
                "steps": done["steps"],
                "qty": qty,
                "location": location,
                "cycle": cycle,
                "season": season,
                "date": str(row.get("date") or ""),
                "note": str(row.get("note") or ""),
                "source": str(row.get("source") or ""),
                "status": "open",
                "finish_cycle": done["cycle"],
                "finish_season": done["season"],
                "finish_year": done["year"],
                "finish_end": done["end"],
            }
            sequence.append(ident)
            continue
        if kind in {"complete", "cancel", "disband"}:
            if ident not in orders:
                raise ValueError(f"{where} {kind} has no order {ident}")
            orders[ident]["status"] = {"complete": "completed", "cancel": "cancelled", "disband": "disbanded"}[kind]
            note = str(row.get("note") or "").strip()
            if note:
                orders[ident]["status_note"] = note
            continue
        raise ValueError(f"{where} kind {kind!r} is not order, complete, cancel, or disband")
    return [orders[ident] for ident in sequence], warnings


def canon_pair(token: str, index: dict | None, where: str) -> tuple[str, str]:
    try:
        return private_ledger.canon_nation(token, index)
    except ValueError as err:
        raise ValueError(f"{where} {err}") from err


def season_key(cycle: int, season: str, clock: dict) -> tuple[int, int]:
    return int(cycle), season_clock.season_index(clock, season)


def partition(orders: list[dict], cycle: int, season: str, clock: dict) -> dict[str, list[dict]]:
    query = season_key(cycle, season, clock)
    buckets = {"due": [], "pending": [], "overdue": []}
    for order in orders:
        if order["status"] != "open":
            continue
        key = season_key(order["finish_cycle"], order["finish_season"], clock)
        if key == query:
            buckets["due"].append(order)
        elif key < query:
            buckets["overdue"].append(order)
        else:
            buckets["pending"].append(order)
    return buckets


def _clean(text: str) -> str:
    return " ".join(str(text or "").split())


def order_line(order: dict) -> str:
    note = _clean(order.get("note") or "")
    return "\t".join(
        [
            order["id"],
            order["nation"],
            f"{order['item']} x{order['qty']}",
            order["location"],
            f"ordered Cycle {order['cycle']} {order['season']}",
            (
                f"finishes Cycle {order['finish_cycle']} {order['finish_season']} "
                f"{order['finish_year']} at {order['finish_end']}"
            ),
            note,
        ]
    )


def format_due(orders: list[dict], cycle: int, season: str, clock: dict) -> str:
    year = season_clock.year_of(clock, cycle)
    start, end = season_clock.season_window(clock, cycle, season)
    buckets = partition(orders, cycle, season, clock)
    lines = [
        f"Cycle {cycle}",
        f"Year {year}",
        f"Season {season}",
        f"Window {start.isoformat()} – {end.isoformat()} ({clock['timezone']})",
        "",
        "Due this season:",
    ]
    lines.extend(_bucket(buckets["due"], "due"))
    lines.append("")
    lines.append("Pending:")
    lines.extend(_bucket(buckets["pending"], "pending"))
    lines.append("")
    lines.append("Still open, finish season already passed:")
    lines.extend(_bucket(buckets["overdue"], "overdue"))
    return "\n".join(lines)


def _bucket(rows: list[dict], label: str) -> list[str]:
    if not rows:
        return ["None."]
    body = [order_line(row) for row in rows]
    body.append(f"{len(rows)} {label}.")
    return body


def format_list(orders: list[dict]) -> str:
    if not orders:
        return "None."
    lines = ["id\tstatus\tnation\titem\tclass\tqty\tlocation\tordered\tfinishes\tnote"]
    for order in orders:
        lines.append(
            "\t".join(
                [
                    order["id"],
                    order["status"],
                    order["nation"],
                    order["item"],
                    order["timing"],
                    str(order["qty"]),
                    order["location"],
                    f"Cycle {order['cycle']} {order['season']}",
                    f"Cycle {order['finish_cycle']} {order['finish_season']} {order['finish_year']}",
                    _clean(order.get("note") or ""),
                ]
            )
        )
    lines.append(f"{len(orders)} orders.")
    return "\n".join(lines)


def load_orders(ledger: Path, data_dir: Path, index: dict | None) -> tuple[list[dict], list[str]]:
    table = load_classes(data_dir)
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    rows = private_ledger.read_jsonl(ledger / private_ledger.BUILDS_NAME)
    return fold_orders(rows, table, clock, index)


def placement(clock: dict, on_date: str | None, cycle: int | None, season: str | None, now: datetime | None = None) -> dict:
    """Season an order was placed in. The finish is not accepted from the caller."""
    if on_date not in (None, "") and (cycle is not None or season not in (None, "")):
        raise ValueError("pass --date or --cycle and --season, not both")
    if on_date not in (None, ""):
        return moment_fields(season_clock.parse_when(on_date, clock, now=now), clock)
    if cycle is None and season in (None, ""):
        moment = now if now is not None else season_clock.parse_when(None, clock)
        return moment_fields(moment, clock)
    if cycle is None or season in (None, ""):
        raise ValueError("pass both --cycle and --season")
    if int(cycle) < 1:
        raise ValueError(f"cycle {cycle} is before cycle 1")
    name = season_clock.canonical_season(clock, season)
    return {"cycle": int(cycle), "season": name, "date": "", "year": season_clock.year_of(clock, int(cycle))}


def query_season(clock: dict, on_date: str | None, season: str | None, now: datetime | None = None) -> tuple[int, str, datetime]:
    """The season ``builds due`` reports. ``--date`` and ``--season`` together are refused."""
    if on_date not in (None, "") and season not in (None, ""):
        raise ValueError("pass --date or --season, not both")
    if season not in (None, ""):
        text = str(season).strip()
        if "/" not in text and len(text.split()) == 1:
            moment = season_clock.parse_when(on_date, clock, now=now) if on_date else (
                now if now is not None else season_clock.parse_when(None, clock)
            )
            fields = moment_fields(moment, clock)
            name = season_clock.canonical_season(clock, text)
            when = season_clock.season_window(clock, fields["cycle"], name)[0]
            return fields["cycle"], name, when
        cycle, name = parse_cycle_season(text, clock)
        when = season_clock.season_window(clock, cycle, name)[0]
        return cycle, name, when
    moment = season_clock.parse_when(on_date, clock, now=now)
    fields = moment_fields(moment, clock)
    return fields["cycle"], fields["season"], moment


def add_order(
    ledger: Path,
    data_dir: Path,
    index: dict | None,
    nation: str,
    item: str,
    location: str,
    qty: int,
    note: str,
    source: str,
    placed: dict,
    dry_run: bool,
) -> str:
    table = load_classes(data_dir)
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    path = ledger / private_ledger.BUILDS_NAME
    rows = private_ledger.read_jsonl(path)
    ident = private_ledger.next_id(rows, "b")
    if qty < 1:
        raise ValueError("qty must be at least 1")
    if not str(item).strip():
        raise ValueError("item is empty")
    if not str(location).strip():
        raise ValueError("location is empty")
    canon_pair(nation, index, "builds add")
    done = finish_for(placed["cycle"], placed["season"], item, table, clock)
    record = {
        "id": ident,
        "kind": "order",
        "nation": str(nation).strip(),
        "item": str(item).strip(),
        "qty": int(qty),
        "location": str(location).strip(),
        "cycle": placed["cycle"],
        "season": placed["season"],
        "note": note or "",
        "source": source or "",
    }
    if placed.get("date"):
        record["date"] = placed["date"]
    line = order_line(
        {
            "id": ident,
            "nation": str(nation).strip(),
            "item": record["item"],
            "qty": int(qty),
            "location": record["location"],
            "cycle": placed["cycle"],
            "season": placed["season"],
            "note": note or "",
            "finish_cycle": done["cycle"],
            "finish_season": done["season"],
            "finish_year": done["year"],
            "finish_end": done["end"],
        }
    )
    text = f"{line}\nclass {done['timing']}" + (f" ({done['matched']})" if done["matched"] else "")
    if dry_run:
        return text + "\n(dry-run: not writing)"
    private_ledger.append_jsonl(path, record)
    return text


def mark_order(ledger: Path, data_dir: Path, ident: str, kind: str, note: str, dry_run: bool, index: dict | None) -> str:
    if kind not in {"complete", "cancel", "disband"}:
        raise ValueError(f"unknown mark {kind}")
    orders, warnings = load_orders(ledger, data_dir, index)
    for warning in warnings:
        eprint(warning)
    found = next((order for order in orders if order["id"] == ident), None)
    if found is None:
        raise ValueError(f"no build {ident}")
    if found["status"] != "open":
        raise ValueError(f"{ident} is already {found['status']}")
    record = {"id": ident, "kind": kind}
    if note:
        record["note"] = note
    status = {"complete": "completed", "cancel": "cancelled", "disband": "disbanded"}[kind]
    text = f"{ident}\t{status}"
    if dry_run:
        return text + "\n(dry-run: not writing)"
    private_ledger.append_jsonl(ledger / private_ledger.BUILDS_NAME, record)
    return text
