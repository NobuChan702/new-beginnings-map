"""Compare province counts from history with the static world.json lists.

History transfers up to the chosen cycle win. A province with no transfer yet
keeps its world.json nation. This only reports. It does not write.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path


def load_snapshots(history: Path) -> list[dict]:
    index_path = history / "index.json"
    if not index_path.is_file():
        return []
    index = json.loads(index_path.read_text(encoding="utf-8"))
    names = index["snapshots"] if isinstance(index, dict) else index
    snaps = []
    for name in names:
        if not isinstance(name, str):
            continue
        path = history / name
        if path.is_file():
            snaps.append(json.loads(path.read_text(encoding="utf-8")))
    return snaps


def latest_cycle(snaps: list[dict]) -> int:
    cycles = [int(snap.get("cycle", 0)) for snap in snaps if isinstance(snap, dict)]
    return max(cycles) if cycles else 0


def owners_at_cycle(world: dict, snaps: list[dict], cycle: int) -> dict[int, int | None]:
    """Owner of each published province after snapshots whose cycle is <= ``cycle``."""
    transferred: dict[int, int | None] = {}
    for snap in snaps:
        if not isinstance(snap, dict):
            continue
        if int(snap.get("cycle", 0)) > cycle:
            break
        for row in snap.get("transfers") or []:
            if not isinstance(row, dict):
                continue
            pid = row.get("province", row.get("id"))
            if isinstance(pid, bool) or not isinstance(pid, int) or pid < 1 or pid >= 9000:
                continue
            owner = row.get("owner")
            transferred[pid] = None if owner in (None, "") else int(owner)
        for row in snap.get("colonies") or []:
            if not isinstance(row, dict):
                continue
            stage = str(row.get("stage") or "").lower().replace(" ", "_").replace("-", "_")
            if stage not in ("integrated", "province"):
                continue
            pid = row.get("province", row.get("id"))
            owner = row.get("owner")
            if isinstance(pid, bool) or not isinstance(pid, int) or owner in (None, ""):
                continue
            transferred[pid] = int(owner)
    resolved: dict[int, int | None] = {}
    for key, prov in (world.get("provinces") or {}).items():
        try:
            pid = int(key)
        except (TypeError, ValueError):
            continue
        if pid in transferred:
            resolved[pid] = transferred[pid]
            continue
        if not isinstance(prov, dict):
            resolved[pid] = None
            continue
        nation = prov.get("nation_id")
        resolved[pid] = None if nation is None else int(nation)
    return resolved


def history_counts(owners: dict[int, int | None]) -> dict[int, int]:
    counts: dict[int, int] = {}
    for owner in owners.values():
        if owner is None:
            continue
        counts[owner] = counts.get(owner, 0) + 1
    return counts


def static_list_count(nation: dict) -> int:
    return len(nation.get("provinces") or [])


def nation_rows(world: dict) -> list[dict]:
    return [nation for nation in world.get("nations") or [] if isinstance(nation, dict) and isinstance(nation.get("id"), int)]


def world_differences(world: dict, counts: dict[int, int]) -> list[dict]:
    """Nations whose history count differs from the static provinces list."""
    rows = []
    seen = set()
    for nation in nation_rows(world):
        nid = int(nation["id"])
        seen.add(nid)
        static = static_list_count(nation)
        live = counts.get(nid, 0)
        field = nation.get("province_count")
        if live == static and (field is None or int(field) == static):
            continue
        rows.append(
            {
                "id": nid,
                "name": nation.get("short_name") or nation.get("name") or str(nid),
                "history": live,
                "list": static,
                "field": None if field is None else int(field),
            }
        )
    for nid, live in sorted(counts.items()):
        if nid in seen or live == 0:
            continue
        rows.append({"id": nid, "name": f"nation {nid}", "history": live, "list": 0, "field": None})
    rows.sort(key=lambda row: row["id"])
    return rows


def format_world_differences(rows: list[dict], cycle: int) -> str:
    lines = [f"Province counts at cycle {cycle}."]
    lines.append("Differences between history and the world.json province lists.")
    if not rows:
        lines.append("None.")
        return "\n".join(lines)
    lines.append("id\tname\thistory\tlist\tprovince_count")
    for row in rows:
        field = "" if row["field"] is None else str(row["field"])
        lines.append(f"{row['id']}\t{row['name']}\t{row['history']}\t{row['list']}\t{field}")
    lines.append(f"{len(rows)} nations.")
    return "\n".join(lines)


def _norm(text: str) -> str:
    return " ".join(str(text).strip().lower().split())


def load_sheet_counts(path: Path, world: dict) -> dict[int, int]:
    """CSV of nation id or name, and a count. A header row is optional."""
    by_id = {}
    by_name = {}
    for nation in nation_rows(world):
        nid = int(nation["id"])
        by_id[nid] = nation
        for key in (nation.get("short_name"), nation.get("name")):
            if key:
                by_name[_norm(key)] = nid
    text = path.read_text(encoding="utf-8")
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        kept.append(line)
    if not kept:
        raise ValueError("sheet export has no rows")
    parsed = list(csv.reader(kept))
    header = [cell.strip().lower() for cell in parsed[0]]
    start = 0
    nation_col = 0
    count_col = 1
    if header and header[0] in {"nation", "id", "nation_id", "name", "short_name"}:
        start = 1
        for index, cell in enumerate(header):
            if cell in {"nation", "id", "nation_id", "name", "short_name"} and "count" not in cell:
                nation_col = index
            if cell in {"count", "provinces", "province_count"}:
                count_col = index
    found: dict[int, int] = {}
    for row in parsed[start:]:
        if len(row) <= max(nation_col, count_col):
            raise ValueError(f"sheet row is short: {row!r}")
        label = row[nation_col].strip()
        count_text = row[count_col].strip()
        if not count_text.lstrip("-").isdigit():
            raise ValueError(f"sheet count is not a number: {count_text!r}")
        if label.isdigit():
            nid = int(label)
        else:
            nid = by_name.get(_norm(label))
            if nid is None:
                raise ValueError(f"sheet nation {label!r} is not on the map")
        if nid not in by_id and not label.isdigit():
            raise ValueError(f"sheet nation {label!r} is not on the map")
        found[nid] = int(count_text)
    return found


def sheet_differences(world: dict, counts: dict[int, int], sheet: dict[int, int]) -> list[dict]:
    names = {int(nation["id"]): nation.get("short_name") or str(nation["id"]) for nation in nation_rows(world)}
    rows = []
    for nid in sorted(set(sheet) | set(counts)):
        if nid not in sheet:
            continue
        live = counts.get(nid, 0)
        wanted = sheet[nid]
        if live == wanted:
            continue
        rows.append({"id": nid, "name": names.get(nid, f"nation {nid}"), "history": live, "sheet": wanted})
    return rows


def format_sheet_differences(rows: list[dict]) -> str:
    lines = ["Differences between history and the sheet export."]
    if not rows:
        lines.append("None.")
        return "\n".join(lines)
    lines.append("id\tname\thistory\tsheet")
    for row in rows:
        lines.append(f"{row['id']}\t{row['name']}\t{row['history']}\t{row['sheet']}")
    lines.append(f"{len(rows)} nations.")
    return "\n".join(lines)
