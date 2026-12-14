"""Read-only checks for NPC stocks and the build queue.

Game exports stay outside the repository. Tests pass invented nations.
economy_state.csv is the governing stock record for NPCs. The Resources
export is what the sheet currently shows. A player nation is skipped.
control or player_nations decides that, and a blank control uses the tier.
Names use the same resolver as the other NPC commands.
"""

from __future__ import annotations

import csv
import difflib
import re
from pathlib import Path

import build_queue
import name_key
import npc_ledger
import npc_relations
import private_ledger
import province_counts
import season_clock

COMPARE_RESOURCES = ("gold", "food", "timber", "iron")
_RESOURCE_INDEX = {name: index for index, name in enumerate(COMPARE_RESOURCES)}
_SECTOR_RE = re.compile(r"\b(\d+)-([A-Za-z])\b")
_PROVINCE_WORD_RE = re.compile(r"(?i)\bprovinces?\s+(\d+)\b")
_RANGE_RE = re.compile(r"\A(\d+)-(\d+)\Z")
_SKIP_PLACE = {"", "unspecified", "sector", "province", "none", "unknown"}
_FUZZY = 0.88


def divergence_phrase(sheet: dict, economy: dict) -> str:
    """Resources export minus economy_state, largest absolute delta first.

    Empty when the four governing resources agree. Manpower is not compared.
    """
    parts = []
    for name in COMPARE_RESOURCES:
        if name not in sheet or name not in economy:
            continue
        delta = int(sheet[name]) - int(economy[name])
        if delta:
            parts.append((abs(delta), _RESOURCE_INDEX[name], name, delta))
    if not parts:
        return ""
    bits = []
    for _size, _index, name, delta in sorted(parts, key=lambda item: (-item[0], item[1])):
        sign = "+" if delta > 0 else ""
        bits.append(f"{name} {sign}{delta}")
    return "DIVERGES from economy_state by " + ", ".join(bits)


def _signed(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def is_player(hit: name_key.NameHit, resolver: name_key.NameResolver, player_keys: set[str]) -> bool:
    """Skipped when governance says player.

    player_nations wins, then a non-blank control, then minor, regional, or major.
    A blank tier with no control is not a player.
    """
    if not hit.resolved:
        return False
    record = resolver.by_id.get(hit.key) if hit.key else None
    control = "" if record is None else str(record.get("control") or "")
    tier = str(hit.tier or "")
    if record is not None and record.get("tier"):
        tier = str(record.get("tier") or "")
    klass, _why = npc_ledger.classify_parts(str(hit.key or ""), tier, control, player_keys)
    return klass == "player"


def reconcile(
    ledger: Path,
    data_dir: Path,
    resources: Path,
    economy: Path,
    *,
    nation: str | None = None,
    resource: str | None = None,
    threshold: int = 0,
    world: dict | None = None,
    root: Path | None = None,
    specials: Path | None = None,
    config: Path | None = None,
) -> dict:
    """Diff the Resources export against economy_state for NPC nations."""
    if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 0:
        raise ValueError("threshold must be a whole number, 0 or more")
    wanted = None
    if resource not in (None, ""):
        wanted = str(resource).strip().casefold()
        if wanted not in COMPARE_RESOURCES:
            raise ValueError("resource must be gold, food, timber, or iron")
    resolver = name_key.load_resolver(ledger, data_dir, world=world, economy=economy)
    npc_ledger._attach_name_aliases(resolver, ledger, root, specials, config)
    player_keys, _missed = npc_ledger.player_exclusion(resolver, ledger, config)
    sheet_rows = npc_ledger.parse_resources(resources)
    economy_rows = npc_ledger.parse_economy(economy)
    want_key = None
    if nation not in (None, ""):
        want_hit = resolver.resolve(nation)
        if want_hit.via == "ambiguous":
            raise ValueError(f"{nation} matches {' and '.join(want_hit.ambiguous)}; not guessing")
        if not want_hit.resolved:
            raise ValueError(f"{nation} is not in the nation map, the aliases, or either export")
        want_key = want_hit.key
    groups: dict[tuple, dict] = {}
    skipped = []
    unresolved = []

    def take(raw: str, side: str, stocks: dict) -> None:
        hit = resolver.resolve(raw)
        if hit.via == "ambiguous":
            unresolved.append({"name": hit.display or raw, "via": "ambiguous", "matches": list(hit.ambiguous), "where": side})
            return
        if is_player(hit, resolver, player_keys):
            label = hit.display or raw
            if label not in skipped:
                skipped.append(label)
            return
        if want_key is not None and hit.key != want_key:
            return
        if not hit.resolved:
            unresolved.append({"name": hit.display or raw, "via": "unresolved", "matches": [], "where": side})
            return
        bucket = groups.setdefault(
            ("id", hit.key),
            {
                "key": hit.key,
                "name": hit.display or raw,
                "nation_id": hit.nation_id,
                "resources": None,
                "economy": None,
            },
        )
        if hit.display:
            bucket["name"] = hit.display
        bucket[side] = {name: int(stocks[name]) for name in COMPARE_RESOURCES}

    for row in sheet_rows:
        take(row["nation"], "resources", row["stocks"])
    for row in economy_rows:
        take(row["nation"], "economy", {name: row[f"stock_{name}"] for name in COMPARE_RESOURCES})

    deltas = []
    only_resources = []
    only_economy = []
    for bucket in groups.values():
        if bucket["resources"] is None and bucket["economy"] is None:
            continue
        if bucket["resources"] is None:
            only_economy.append(bucket)
            continue
        if bucket["economy"] is None:
            only_resources.append(bucket)
            continue
        for name in COMPARE_RESOURCES:
            if wanted is not None and name != wanted:
                continue
            delta = bucket["resources"][name] - bucket["economy"][name]
            if delta == 0:
                continue
            deltas.append(
                {
                    "name": bucket["name"],
                    "nation_id": bucket["nation_id"],
                    "resource": name,
                    "resources": bucket["resources"][name],
                    "economy": bucket["economy"][name],
                    "delta": delta,
                }
            )
    deltas.sort(key=lambda row: (-abs(row["delta"]), row["name"].casefold(), _RESOURCE_INDEX[row["resource"]]))
    only_resources.sort(key=lambda row: row["name"].casefold())
    only_economy.sort(key=lambda row: row["name"].casefold())
    skipped.sort(key=str.casefold)
    over = [row for row in deltas if abs(row["delta"]) > threshold]
    failed = bool(over or only_resources or only_economy or unresolved)
    return {
        "command": "npc reconcile",
        "threshold": threshold,
        "resource": wanted,
        "deltas": deltas,
        "over": over,
        "only_resources": only_resources,
        "only_economy": only_economy,
        "skipped_players": skipped,
        "unresolved": unresolved,
        "failed": failed,
    }


def format_reconcile(report: dict) -> str:
    lines = [
        "Resource reconcile.",
        "economy_state.csv is the governing record. Delta is the Resources export minus economy_state.",
        "Player nations are skipped. control or player_nations decides, and a blank control uses the tier (minor, regional, or major).",
        f"Threshold: {report['threshold']}.",
    ]
    if report["resource"]:
        lines.append(f"Resource: {report['resource']}.")
    lines.append("Skipped player nations: " + (", ".join(report["skipped_players"]) if report["skipped_players"] else "None."))
    lines.append("Deltas:")
    if not report["deltas"]:
        lines.append("None.")
    else:
        lines.append("nation\tid\tresource\tresources\teconomy\tdelta")
        for row in report["deltas"]:
            lines.append(
                "\t".join(
                    [
                        row["name"],
                        row["nation_id"] or "",
                        row["resource"],
                        str(row["resources"]),
                        str(row["economy"]),
                        _signed(row["delta"]),
                    ]
                )
            )
        lines.append(f"{len(report['deltas'])} deltas.")
    lines.append("Only in the Resources export:")
    if not report["only_resources"]:
        lines.append("None.")
    else:
        for row in report["only_resources"]:
            lines.append(f"{row['name']}\t{row['nation_id']}")
    lines.append("Only in economy_state.csv:")
    if not report["only_economy"]:
        lines.append("None.")
    else:
        for row in report["only_economy"]:
            lines.append(f"{row['name']}\t{row['nation_id']}")
    lines.append("Unresolved:")
    if not report["unresolved"]:
        lines.append("None.")
    else:
        for row in report["unresolved"]:
            extra = ""
            if row["matches"]:
                extra = " matches " + ", ".join(row["matches"])
            lines.append(f"{row['name']}\t{row['where']}\t{row['via']}{extra}")
    if report["failed"]:
        reasons = []
        if report["over"]:
            reasons.append(f"{len(report['over'])} deltas over {report['threshold']}")
        if report["only_resources"] or report["only_economy"]:
            reasons.append(
                f"{len(report['only_resources']) + len(report['only_economy'])} nations in only one file"
            )
        if report["unresolved"]:
            reasons.append(f"{len(report['unresolved'])} unresolved names")
        lines.append("Gate: failed (" + "; ".join(reasons) + ").")
    else:
        lines.append("Gate: clear.")
    return "\n".join(lines)


def write_reconcile_csv(report: dict, path: Path) -> None:
    """Exception rows only: deltas over the threshold, one-file nations, unresolved names."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["kind", "nation", "nation_id", "resource", "resources", "economy", "delta", "where"])
        for row in report["over"]:
            writer.writerow(
                ["delta", row["name"], row["nation_id"], row["resource"], row["resources"], row["economy"], row["delta"], ""]
            )
        for row in report["only_resources"]:
            writer.writerow(["only_resources", row["name"], row["nation_id"], "", "", "", "", "resources"])
        for row in report["only_economy"]:
            writer.writerow(["only_economy", row["name"], row["nation_id"], "", "", "", "", "economy_state"])
        for row in report["unresolved"]:
            writer.writerow(["unresolved", row["name"], "", "", "", "", "", row["where"]])


def _norm_place(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(text).casefold()).split())


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).casefold())


def canon_building(text: str, table: dict) -> str:
    """Case, punctuation, and the class-table aliases (fortress, castle) collapse."""
    lookup: dict[str, str] = {}

    def add(key: str, display: str) -> None:
        token = _squash(key)
        if token and token not in lookup:
            lookup[token] = display

    for key, display in npc_ledger.BUILDING_CANON.items():
        add(key, display)
        add(display, display)
    for name in table.get("heavy") or []:
        add(str(name), str(name))
    for raw, target in (table.get("aliases") or {}).items():
        display = lookup.get(_squash(str(target)), str(target))
        add(str(raw), display)
        add(str(target), display)
    found = lookup.get(_squash(text))
    if found:
        return found
    return _norm_place(text) or str(text).strip()


def load_place_aliases(data_dir: Path) -> dict[int, set[str]]:
    """Province and settlement names, including a parenthetical alternate name."""
    found: dict[int, set[str]] = {}

    def add(pid: int, raw: str) -> None:
        text = str(raw).strip()
        if not text:
            return
        bucket = found.setdefault(pid, set())
        spaced = _norm_place(text)
        if spaced and spaced not in _SKIP_PLACE:
            bucket.add(spaced)
            bucket.add(spaced.replace(" ", ""))
        bare = re.sub(r"\s*\([^)]*\)\s*", " ", text).strip()
        if bare and bare != text:
            add(pid, bare)
        for inner in re.findall(r"\(([^)]*)\)", text):
            add(pid, inner)
        stripped = re.sub(r"(?i)^province of\s+", "", bare or text).strip()
        if stripped and stripped != text:
            key = _norm_place(stripped)
            if key and key not in _SKIP_PLACE:
                bucket.add(key)
                bucket.add(key.replace(" ", ""))
        for word in spaced.split():
            if len(word) >= 4:
                bucket.add(word)

    names = data_dir / "province_names.csv"
    if names.is_file():
        for row in name_key.read_table(names)[1:]:
            if len(row) < 2 or not row[0].strip().isdigit():
                continue
            add(int(row[0].strip()), row[1])
    settlements = data_dir / "settlement_name_overrides.csv"
    if settlements.is_file():
        for row in name_key.read_table(settlements)[1:]:
            if len(row) < 2:
                continue
            match = _SECTOR_RE.search(row[0])
            if not match:
                continue
            add(int(match.group(1)), row[1])
    return found


def _resolve_place_name(name: str, aliases: dict[int, set[str]]) -> int | None:
    key = _norm_place(name)
    squash = key.replace(" ", "")
    if not key or key in _SKIP_PLACE:
        return None
    exact = [pid for pid, names in aliases.items() if key in names or squash in names]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None
    if len(squash) < 5:
        return None
    best_pid = None
    best_score = 0.0
    for pid, names in aliases.items():
        for alias in names:
            if len(alias) < 5:
                continue
            score = difflib.SequenceMatcher(None, squash, alias.replace(" ", "")).ratio()
            if score > best_score:
                best_score = score
                best_pid = pid
    if best_pid is not None and best_score >= _FUZZY:
        return best_pid
    return None


def extract_place(province: str, sector: str, location: str, aliases: dict[int, set[str]]) -> dict:
    """Province ids from the cells, plus a name that resolves to one province."""
    ids: set[int] = set()
    for text in (province, sector, location):
        for match in _SECTOR_RE.finditer(text or ""):
            ids.add(int(match.group(1)))
        for match in _PROVINCE_WORD_RE.finditer(text or ""):
            ids.add(int(match.group(1)))
    raw = str(province or "").strip()
    if raw.isdigit():
        ids.add(int(raw))
    ranged = _RANGE_RE.fullmatch(raw)
    if ranged:
        ids.add(int(ranged.group(1)))
        ids.add(int(ranged.group(2)))
    names = []
    for text in (province, location):
        cleaned = _SECTOR_RE.sub(" ", text or "")
        cleaned = _PROVINCE_WORD_RE.sub(" ", cleaned)
        cleaned = re.sub(r"\b\d+\b", " ", cleaned)
        key = _norm_place(cleaned)
        if key and key not in _SKIP_PLACE:
            names.append(key)
    named: set[int] = set()
    for name in names:
        hit = _resolve_place_name(name, aliases)
        if hit is not None:
            named.add(hit)
    return {"ids": ids | named, "explicit_ids": set(ids), "names": names}


def names_match(left: str, right: str) -> bool:
    a = _norm_place(left)
    b = _norm_place(right)
    if not a or not b or a in _SKIP_PLACE or b in _SKIP_PLACE:
        return False
    if a == b or a.replace(" ", "") == b.replace(" ", ""):
        return True
    squash_a = a.replace(" ", "")
    squash_b = b.replace(" ", "")
    if len(squash_a) < 5 or len(squash_b) < 5:
        return False
    return difflib.SequenceMatcher(None, squash_a, squash_b).ratio() >= _FUZZY


def places_match(left: dict, right: dict, aliases: dict[int, set[str]]) -> bool:
    """Same province id, or a name variant of that province. Different ids do not match."""
    if left["explicit_ids"] and right["explicit_ids"] and left["explicit_ids"].isdisjoint(right["explicit_ids"]):
        # A sector on one row and a different province on the other is not the same place,
        # even when a fuzzy name would have pointed at one of them.
        if left["ids"].isdisjoint(right["ids"]):
            return False
    if left["ids"] and right["ids"]:
        return not left["ids"].isdisjoint(right["ids"])
    if left["ids"] and right["names"]:
        return any(_resolve_place_name(name, _only(aliases, left["ids"])) is not None or _name_hits(name, left, aliases) for name in right["names"])
    if right["ids"] and left["names"]:
        return any(_resolve_place_name(name, _only(aliases, right["ids"])) is not None or _name_hits(name, right, aliases) for name in left["names"])
    for a in left["names"]:
        for b in right["names"]:
            if names_match(a, b):
                return True
    return False


def _only(aliases: dict[int, set[str]], ids: set[int]) -> dict[int, set[str]]:
    return {pid: aliases.get(pid, set()) for pid in ids}


def _name_hits(name: str, place: dict, aliases: dict[int, set[str]]) -> bool:
    hit = _resolve_place_name(name, aliases)
    if hit is not None and hit in place["ids"]:
        return True
    for pid in place["ids"]:
        for alias in aliases.get(pid, ()):
            if names_match(name, alias):
                return True
    return False


def _owners(data_dir: Path, world_spec: str | None) -> tuple[dict[int, int | None], int, dict]:
    world_file, history_dir = npc_relations.world_paths(world_spec, data_dir)
    world = npc_relations.load_world_file(world_file)
    snaps = province_counts.load_snapshots(history_dir)
    cycle = province_counts.latest_cycle(snaps) if snaps else 0
    owners = province_counts.owners_at_cycle(world, snaps, cycle)
    return owners, cycle, world


def _nation_labels(world: dict) -> dict[int, str]:
    labels = {}
    for nation in world.get("nations") or []:
        if not isinstance(nation, dict) or isinstance(nation.get("id"), bool) or not isinstance(nation.get("id"), int):
            continue
        labels[int(nation["id"])] = str(nation.get("short_name") or nation.get("name") or nation["id"])
    return labels


def _owner_phrase(pid: int, owner: int | None, labels: dict[int, str]) -> str:
    if owner is None:
        return f"province {pid} is unclaimed"
    label = labels.get(owner, f"nation {owner}")
    return f"province {pid} is owned by {label} ({owner})"


def impossible_reason(cycle: int, season: str, item: str, stated: dict | None, table: dict, clock: dict) -> str | None:
    """A stated completion earlier than the class table is impossible.

    Opening is the preceding Winter, the same rule finish_for already uses.
    A later stated season is not impossible.
    """
    try:
        expected = build_queue.finish_for(cycle, season, item, table, clock)
    except ValueError as err:
        return str(err)
    if not stated:
        return None
    stated_key = build_queue.season_key(int(stated["cycle"]), stated["season"], clock)
    expected_key = build_queue.season_key(expected["cycle"], expected["season"], clock)
    if stated_key < expected_key:
        return (
            f"stated end of {stated['season']} {stated['year']} is earlier than the "
            f"{expected['timing']} finish end of {expected['season']} {expected['year']}"
        )
    return None


def _sheet_records(rows: list[dict], table: dict) -> list[dict]:
    records = []
    for row in rows:
        if row["status_kind"] == "void":
            continue
        records.append(
            {
                "ref": f"sheet:{row['line']}",
                "nation": row["nation"],
                "item": canon_building(row["building"], table),
                "province": row["province"],
                "sector": row["sector_id"],
                "location": row["location"],
                "source_key": row["source_key"],
                "source_kind": "imported",
                "standing": row["status_kind"] in {"active", "built"},
                "order": row["order"],
                "stated": row["stated"],
                "status": row["status"],
            }
        )
    return records


def _queue_records(orders: list[dict], table: dict) -> list[dict]:
    records = []
    for order in orders:
        if order.get("status") in {"cancelled", "disbanded"}:
            continue
        source = str(order.get("source") or "")
        records.append(
            {
                "ref": f"queue {order['id']}",
                "nation": order["nation"],
                "item": canon_building(order["item"], table),
                "province": "",
                "sector": "",
                "location": order.get("location") or "",
                "source_key": source if source.startswith("buildings:") else "",
                "source_kind": "imported" if source.startswith("buildings:") else "hand",
                "standing": order.get("status") == "completed",
                "order": (int(order["cycle"]), str(order["season"])),
                "stated": None,
                "status": order.get("note") or "",
                "finish_cycle": order.get("finish_cycle"),
                "finish_season": order.get("finish_season"),
            }
        )
    return records


def validate_buildings(
    ledger: Path,
    data_dir: Path,
    buildings: Path | None,
    *,
    world_spec: str | None = None,
    world: dict | None = None,
) -> dict:
    """Ownership against the history fold, and completions the season rule cannot allow."""
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    table = build_queue.load_classes(data_dir)
    if world is not None:
        snaps = province_counts.load_snapshots(data_dir / "history")
        cycle = province_counts.latest_cycle(snaps) if snaps else 0
        owners = province_counts.owners_at_cycle(world, snaps, cycle)
        labels = _nation_labels(world)
        resolver_world = world
    else:
        owners, cycle, loaded = _owners(data_dir, world_spec)
        labels = _nation_labels(loaded)
        resolver_world = loaded
    aliases = load_place_aliases(data_dir)
    resolver = name_key.load_resolver(ledger, data_dir, world=resolver_world)
    rows = npc_ledger.parse_buildings(buildings, clock) if buildings is not None else []
    index = private_ledger.nation_index(resolver_world)
    orders, warnings = build_queue.load_orders(ledger, data_dir, index)
    for warning in warnings:
        build_queue.eprint(warning)
    raw_finish = {}
    for row in private_ledger.read_jsonl(ledger / private_ledger.BUILDS_NAME):
        if str(row.get("kind") or "").casefold() != "order":
            continue
        if row.get("finish_cycle") in (None, "") or row.get("finish_season") in (None, ""):
            continue
        raw_finish[str(row.get("id") or "")] = row
    findings = []
    seen = set()

    def add(kind: str, nation: str, item: str, where: str, detail: str) -> None:
        marker = (kind, nation, item, where, detail)
        if marker in seen:
            return
        seen.add(marker)
        findings.append({"kind": kind, "nation": nation, "item": item, "where": where, "detail": detail})

    def check_owner(nation: str, item: str, where: str, place: dict) -> None:
        ids = place["explicit_ids"] | place["ids"]
        if not ids:
            return
        hit = resolver.resolve(nation)
        builder = int(hit.nation_id) if hit.resolved and str(hit.nation_id).isdigit() else None
        label = hit.display or nation
        if builder is None:
            add("ownership", label, item, where, f"{nation} is not a nation on the map")
            return
        for pid in sorted(ids):
            if pid not in owners:
                add("ownership", label, item, where, f"province {pid} is not on the map")
                continue
            owner = owners[pid]
            if owner != builder:
                add("ownership", label, item, where, f"{_owner_phrase(pid, owner, labels)}, not {label} ({builder})")

    def check_timing(nation: str, item: str, where: str, order, stated, raw_row: dict | None = None) -> None:
        if order is None and raw_row is None:
            return
        if order is not None:
            reason = impossible_reason(int(order[0]), str(order[1]), item, stated, table, clock)
            if reason:
                add("completion", nation, item, where, reason)
        if raw_row is None:
            return
        try:
            stated_cycle = int(raw_row["finish_cycle"])
            stated_season = season_clock.canonical_season(clock, str(raw_row["finish_season"]))
        except (TypeError, ValueError):
            add("completion", nation, item, where, "stored finish is not a cycle and season")
            return
        stored = {
            "cycle": stated_cycle,
            "season": stated_season,
            "year": season_clock.year_of(clock, stated_cycle),
        }
        if order is None:
            return
        reason = impossible_reason(int(order[0]), str(order[1]), item, stored, table, clock)
        if reason:
            add("completion", nation, item, where, "stored " + reason)

    for record in _sheet_records(rows, table):
        place = extract_place(record["province"], record["sector"], record["location"], aliases)
        check_owner(record["nation"], record["item"], record["ref"], place)
        note_timing = npc_ledger.parse_status_timing(record["status"], clock, record["ref"])
        check_timing(record["nation"], record["item"], record["ref"], record["order"], note_timing["stated"] or record["stated"])
    for record in _queue_records(orders, table):
        place = extract_place("", "", record["location"], aliases)
        check_owner(record["nation"], record["item"], record["ref"], place)
        note_timing = npc_ledger.parse_status_timing(record["status"], clock, record["ref"]) if record["status"] else {"stated": None}
        order_id = record["ref"].split()[-1]
        check_timing(
            record["nation"],
            record["item"],
            record["ref"],
            record["order"],
            note_timing.get("stated"),
            raw_finish.get(order_id),
        )
    findings.sort(key=lambda row: (row["kind"], row["nation"].casefold(), row["where"], row["detail"]))
    return {"command": "builds validate", "cycle": cycle, "findings": findings, "failed": bool(findings)}


def format_validate(report: dict) -> str:
    lines = [
        "Building validation.",
        f"Ownership is the history fold through cycle {report['cycle']}, the same fold the map uses for borders.",
        "A completion is impossible when it is earlier than the class table. Opening counts as the preceding Winter.",
    ]
    if not report["findings"]:
        lines.append("None.")
        return "\n".join(lines)
    lines.append(f"Findings: {len(report['findings'])}.")
    for row in report["findings"]:
        lines.append(f"{row['kind']}\t{row['nation']}\t{row['item']}\t{row['where']}\t{row['detail']}")
    return "\n".join(lines)


def _collapse(records: list[dict]) -> list[dict]:
    """A sheet row and the queue line imported from it are one booking."""
    collapsed = []
    seen_source = set()
    for record in records:
        key = str(record.get("source_key") or "")
        if key.startswith("buildings:"):
            if key in seen_source:
                continue
            seen_source.add(key)
        collapsed.append(record)
    return collapsed


def live_records(
    ledger: Path,
    data_dir: Path,
    buildings: Path | None,
    *,
    world: dict | None = None,
) -> list[dict]:
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    table = build_queue.load_classes(data_dir)
    aliases = load_place_aliases(data_dir)
    rows = npc_ledger.parse_buildings(buildings, clock) if buildings is not None and buildings.is_file() else []
    index = None if world is None else private_ledger.nation_index(world)
    orders, warnings = build_queue.load_orders(ledger, data_dir, index)
    for warning in warnings:
        build_queue.eprint(warning)
    records = _collapse(_sheet_records(rows, table) + _queue_records(orders, table))
    resolver = name_key.load_resolver(ledger, data_dir, world=world)
    for record in records:
        hit = resolver.resolve(record["nation"])
        record["nation_key"] = hit.key if hit.resolved else name_key.normalize_name(record["nation"])
        record["nation_label"] = hit.display or record["nation"]
        record["place"] = extract_place(record["province"], record["sector"], record["location"], aliases)
        record["table"] = table
    return records


def find_overlaps(records: list[dict], aliases: dict[int, set[str]]) -> list[dict]:
    """Same nation, same province, same building type, including name variants."""
    pairs = []
    for index, left in enumerate(records):
        for right in records[index + 1 :]:
            if left["nation_key"] != right["nation_key"]:
                continue
            if left["item"] != right["item"]:
                continue
            if not places_match(left["place"], right["place"], aliases):
                continue
            kinds = {left["source_kind"], right["source_kind"]}
            pairs.append(
                {
                    "nation": left["nation_label"],
                    "item": left["item"],
                    "left": left["ref"],
                    "right": right["ref"],
                    "left_location": left["location"] or left["province"] or left["sector"],
                    "right_location": right["location"] or right["province"] or right["sector"],
                    "left_kind": left["source_kind"],
                    "right_kind": right["source_kind"],
                    "cross_source": kinds == {"hand", "imported"},
                    "active": bool(left["standing"] and right["standing"]),
                }
            )
    pairs.sort(key=lambda row: (row["nation"].casefold(), row["item"].casefold(), row["left"], row["right"]))
    return pairs


def format_overlaps(pairs: list[dict]) -> str:
    lines = ["Build overlaps.", "Same nation, same province, and the same building type, including name variants."]
    if not pairs:
        lines.append("None.")
        return "\n".join(lines)
    lines.append(f"Overlaps: {len(pairs)}.")
    for row in pairs:
        tags = []
        if row["cross_source"]:
            tags.append("hand-booked and imported")
        if row["active"]:
            tags.append("active-vs-active")
        if not tags:
            tags.append(f"{row['left_kind']} and {row['right_kind']}")
        lines.append(
            f"{row['nation']}\t{row['item']}\t{row['left']} ({row['left_location']})\t"
            f"{row['right']} ({row['right_location']})\t{', '.join(tags)}"
        )
    return "\n".join(lines)


def overlap_warnings(pairs: list[dict]) -> list[str]:
    warnings = []
    for row in pairs:
        tags = []
        if row["cross_source"]:
            tags.append("hand-booked and imported")
        if row["active"]:
            tags.append("active-vs-active")
        suffix = f" ({', '.join(tags)})" if tags else ""
        warnings.append(
            f"WARNING overlap: {row['nation']} {row['item']} — {row['left']} ({row['left_location']}) "
            f"and {row['right']} ({row['right_location']}){suffix}"
        )
    return warnings


def check_buildings(
    ledger: Path,
    data_dir: Path,
    buildings: Path | None,
    *,
    world: dict | None = None,
) -> dict:
    aliases = load_place_aliases(data_dir)
    records = live_records(ledger, data_dir, buildings, world=world)
    pairs = find_overlaps(records, aliases)
    return {"command": "builds check", "overlaps": pairs, "failed": bool(pairs)}


def warn_new_order(
    ledger: Path,
    data_dir: Path,
    nation: str,
    item: str,
    location: str,
    *,
    buildings: Path | None = None,
    world: dict | None = None,
) -> list[dict]:
    """Overlaps between one order that is not written yet and the live bookings."""
    table = build_queue.load_classes(data_dir)
    aliases = load_place_aliases(data_dir)
    records = live_records(ledger, data_dir, buildings, world=world)
    resolver = name_key.load_resolver(ledger, data_dir, world=world)
    hit = resolver.resolve(nation)
    records.append(
        {
            "ref": "new order",
            "nation": nation,
            "nation_key": hit.key if hit.resolved else name_key.normalize_name(nation),
            "nation_label": hit.display or nation,
            "item": canon_building(item, table),
            "province": "",
            "sector": "",
            "location": location,
            "source_key": "",
            "source_kind": "hand",
            "standing": False,
            "place": extract_place("", "", location, aliases),
        }
    )
    return [pair for pair in find_overlaps(records, aliases) if pair["left"] == "new order" or pair["right"] == "new order"]
