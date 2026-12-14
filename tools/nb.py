#!/usr/bin/env python3
"""Safe local edits to published map data (claims, names, transfers, building limits, flags, capitals, season batches).

Every mutating command validates inputs, shows a diff summary, supports --dry-run,
backs up the target file, runs scripts/check_history.py, then saves (or restores on failure).

builds, ledger, state, settle-check, npc, xp, and rolls do not write map files.
They read and append a private ledger outside this repo (--ledger or
NB_LEDGER_DIR) and refuse a path inside the working tree. Game-sheet CSV paths
are refused the same way. NPC stocks, building imports, experience checks,
subject views, the special-NPC checklist, the turn runner, and the
validation commands read those exports. They do not copy them into this
repository. npc subjects, npc specials-due, and builds validate read
world.json and history from this repo's data/, or from --world. rolls.jsonl
in the ledger directory is the only NPC seed source.

Build finishes are computed on every read from data/build_classes.json. Standard
work finishes at the end of the same season it was ordered in. Heavy work finishes
at the end of the next season. Opening follows the Winter that just ended. The
order line does not store a finish, so builds list and builds due already show
the table's dates for orders already in the queue.

export runs those checks plus the building-limits check and zips the working tree
diff. It does not commit or push.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
BACKUP_DIR = DATA / ".nb-backups"
CHECK_HISTORY = ROOT / "scripts" / "check_history.py"
_SCRIPTS = ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
import sector_safety  # noqa: E402

WEST = 3592
WORK_MIN = 9000
# Windows sync drop. On any other OS the default is ./sync/out (relative to the cwd).
WINDOWS_EXPORT_DIR = r"D:\NewBeginnings\sync\out"
PNG_SIG = b"\x89PNG\r\n\x1a\n"


def set_root(root: Path | None = None) -> None:
    """Point later commands at another checkout. Tests pass a temp copy of the repo."""
    global ROOT, DATA, BACKUP_DIR, CHECK_HISTORY
    ROOT = Path(root).resolve() if root is not None else Path(__file__).resolve().parents[1]
    DATA = ROOT / "data"
    BACKUP_DIR = DATA / ".nb-backups"
    CHECK_HISTORY = ROOT / "scripts" / "check_history.py"


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def load_world() -> tuple[dict[str, Any], dict[int, dict], dict[int, dict]]:
    path = DATA / "world.json"
    world = json.loads(path.read_text(encoding="utf-8"))
    provinces = {int(k): v for k, v in world["provinces"].items()}
    nations = {int(n["id"]): n for n in world["nations"]}
    return world, provinces, nations


def assert_public_province(pid: int, provinces: dict[int, dict], where: str) -> None:
    if pid >= WORK_MIN:
        raise ValueError(f"{where}: {pid} is reserved for man-made land")
    prov = provinces.get(pid)
    if prov is None:
        raise ValueError(f"{where}: province {pid} is not on the published map")
    box = prov.get("bbox") or [0, 0, 0, 0]
    xy = prov.get("xy") or [0, 0]
    if box[0] < WEST or xy[0] < WEST:
        raise ValueError(f"{where}: province {pid} is west of the fog line")


def assert_public_nation(nid: int, nations: dict[int, dict], where: str) -> None:
    nation = nations.get(nid)
    if nation is None:
        raise ValueError(f"{where}: nation {nid} is not on the published map")
    box = nation.get("bbox") or [0, 0, 0, 0]
    xy = nation.get("capital_xy") or [0, 0]
    if box[0] < WEST or xy[0] < WEST:
        raise ValueError(f"{where}: nation {nid} is west of the fog line")


def json_style(path: Path) -> tuple[str, bool]:
    if not path.is_file():
        return "  ", True
    text = path.read_text(encoding="utf-8")
    compact = "\n" not in text.strip()[:500]
    return ("  ", not compact) if not compact else (", ", False)


def dumps_claims(data: dict[str, Any]) -> str:
    lines = ["{"]
    items = list(data.items())
    for i, (key, value) in enumerate(items):
        comma = "," if i < len(items) - 1 else ""
        if isinstance(value, str):
            inner = json.dumps(value, ensure_ascii=False)
        else:
            inner = json.dumps(value, ensure_ascii=False, separators=(", ", ": "))
            if inner.startswith("{") and inner.endswith("}"):
                inner = "{ " + inner[1:-1] + " }"
        lines.append(f'  "{key}": {inner}{comma}')
    lines.append("}\n")
    return "\n".join(lines)


def dumps_json(data: Any, path: Path) -> str:
    indent, pretty = json_style(path)
    if pretty:
        return json.dumps(data, indent=2 if indent == "  " else None, ensure_ascii=False) + "\n"
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"


def diff_summary(before: str, after: str, label: str) -> None:
    before_lines = before.splitlines(keepends=True)
    after_lines = after.splitlines(keepends=True)
    if any(len(line) > 4000 for line in before_lines[:3] + after_lines[:3]):
        print(f"Diff {label}: one long line, {len(before)} -> {len(after)} bytes")
        return
    delta = list(difflib.unified_diff(before_lines, after_lines, fromfile=f"a/{label}", tofile=f"b/{label}"))
    if not delta:
        print("No changes.")
        return
    adds = sum(1 for line in delta if line.startswith("+") and not line.startswith("+++"))
    dels = sum(1 for line in delta if line.startswith("-") and not line.startswith("---"))
    print(f"Diff {label}: +{adds} -{dels} lines")
    cap = 40
    for line in delta[:cap]:
        print(line.rstrip())
    if len(delta) > cap:
        print(f"... ({len(delta) - cap} more diff lines)")


def run_secrecy_check() -> None:
    if not CHECK_HISTORY.is_file():
        raise RuntimeError(f"missing {CHECK_HISTORY}")
    proc = subprocess.run(
        [sys.executable, str(CHECK_HISTORY)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "check_history failed").strip()
        raise RuntimeError(msg)
    line = (proc.stdout or "").strip()
    if line:
        print(line)


def text_changed(old: str, new: str) -> bool:
    """False when the texts match, or the only difference is a trailing newline.

    province_slots.json is one line with no newline at the end. Re-serializing
    it used to append ``\\n`` and rewrite the file even though the JSON was the same.
    """
    if old == new:
        return False
    return old.rstrip("\r\n") != new.rstrip("\r\n")


def safe_write(path: Path, new_text: str, dry_run: bool) -> None:
    # Compare and write the raw bytes. read_text/write_text translate \n to
    # os.linesep, so a CRLF file looked changed and was saved with different endings.
    old_text = path.read_bytes().decode("utf-8") if path.is_file() else ""
    if not text_changed(old_text, new_text):
        print("No changes.")
        print("Nothing to write.")
        return
    diff_summary(old_text, new_text, path.relative_to(ROOT).as_posix())
    if dry_run:
        print("(dry-run: not writing)")
        return

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = BACKUP_DIR / f"{path.name}.{stamp}.bak"
    if path.is_file():
        shutil.copy2(path, backup)
        print(f"Backup: {backup.relative_to(ROOT)}")

    tmp = path.with_suffix(path.suffix + ".nb.tmp")
    tmp.write_bytes(new_text.encode("utf-8"))
    os.replace(tmp, path)
    try:
        run_secrecy_check()
    except RuntimeError as err:
        if backup.is_file():
            shutil.copy2(backup, path)
            eprint(f"Secrecy check failed; restored {path.name} from backup.")
        else:
            path.unlink(missing_ok=True)
            eprint(f"Secrecy check failed; removed new {path.name}.")
        raise SystemExit(str(err)) from err
    print(f"Wrote {path.relative_to(ROOT)}")


def read_csv_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    if not rows:
        raise ValueError(f"{path.name}: empty file")
    return rows[0], rows[1:]


def csv_lineterminator(path: Path) -> str:
    """Keep a CSV on its current newline so a one-cell edit does not rewrite the file."""
    if path.is_file() and b"\r\n" in path.read_bytes():
        return "\r\n"
    return "\n"


def _csv_line(row: list[str]) -> str:
    import io

    buf = io.StringIO()
    csv.writer(buf, lineterminator="").writerow(row)
    return buf.getvalue()


def _split_csv_lines(original: str, newline: str) -> list[str]:
    lines = original.split(newline)
    if lines and lines[-1] == "":
        lines = lines[:-1]
    return [line for line in lines if line != ""]


def write_csv_rows(path: Path, header: list[str], body: list[list[str]]) -> str:
    """Serialize CSV without reordering rows or touching unchanged lines.

    When the parsed rows already match, the original file text is returned so
    a no-op edit does not rewrite the file or its line endings.
    """
    import io

    new_rows = [list(header)] + [list(row) for row in body]
    raw = path.read_bytes() if path.is_file() else b""
    if not raw:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        for row in new_rows:
            writer.writerow(row)
        return buf.getvalue()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    original = raw.decode("utf-8")
    kept = _split_csv_lines(original, newline)
    parsed = [next(csv.reader([line])) for line in kept]
    if parsed == new_rows:
        return original
    out: list[str] = []
    shared = min(len(kept), len(new_rows))
    for index in range(shared):
        if parsed[index] == new_rows[index]:
            out.append(kept[index])
        else:
            out.append(_csv_line(new_rows[index]))
    for row in new_rows[shared:]:
        out.append(_csv_line(row))
    text = newline.join(out)
    if original.endswith(newline):
        text += newline
    return text


def cmd_claim_assign(args: argparse.Namespace) -> None:
    path = DATA / "claims.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not isinstance(data, dict):
        raise ValueError("claims.json must be an object")
    _, provinces, nations = load_world()
    nid = int(args.nation)
    assert_public_nation(nid, nations, "claim assign")
    player = args.player.strip()
    if not player:
        raise ValueError("player name is required")
    short = (args.short or player).strip()
    if short.lower() == "terillia":
        raise ValueError("Terillia is reserved")
    key = str(nid)
    entry: dict[str, str] | str
    if args.legacy_string:
        entry = player
    else:
        entry = {"player": player, "short": short}
    data[key] = entry
    new_text = dumps_claims(data)
    safe_write(path, new_text, args.dry_run)


def cmd_claim_unassign(args: argparse.Namespace) -> None:
    path = DATA / "claims.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    key = str(int(args.nation))
    if key not in data:
        raise ValueError(f"nation {key} has no claim")
    del data[key]
    new_text = dumps_claims(data)
    safe_write(path, new_text, args.dry_run)


def apply_rename_province(
    header: list[str],
    body: list[list[str]],
    provinces: dict[int, dict],
    pid: int,
    name: str,
) -> None:
    if header != ["province", "name"]:
        raise ValueError("province_names.csv: header must be province,name")
    assert_public_province(pid, provinces, "rename province")
    name = name.strip()
    if not name or name.lower() == "terillia":
        raise ValueError("name is missing or reserved")
    replaced = False
    for row in body:
        if row and row[0].strip() == str(pid):
            row[1] = name
            replaced = True
            break
    if not replaced:
        body.append([str(pid), name])


def cmd_rename_province(args: argparse.Namespace) -> None:
    path = DATA / "province_names.csv"
    header, body = read_csv_rows(path)
    _, provinces, _ = load_world()
    apply_rename_province(header, body, provinces, int(args.province), args.name)
    safe_write(path, write_csv_rows(path, header, body), args.dry_run)


def cmd_rename_settlement(args: argparse.Namespace) -> None:
    path = DATA / "settlement_name_overrides.csv"
    header, body = read_csv_rows(path)
    if header != ["sector_id", "name"]:
        raise ValueError("settlement_name_overrides.csv: header must be sector_id,name")
    sector_id = args.sector_id.strip()
    prefix, _, letter = sector_id.rpartition("-")
    if not prefix.isdigit() or letter not in ("A", "B", "C"):
        raise ValueError(f"{sector_id} is not a sector id")
    _, provinces, _ = load_world()
    assert_public_province(int(prefix), provinces, "rename settlement")
    name = args.name.strip()
    if not name or name.lower() == "terillia":
        raise ValueError("name is missing or reserved")
    replaced = False
    for row in body:
        if row and row[0].strip() == sector_id:
            row[1] = name
            replaced = True
            break
    if not replaced:
        body.append([sector_id, name])
    new_text = write_csv_rows(path, header, body)
    safe_write(path, new_text, args.dry_run)


def apply_transfer(
    world: dict[str, Any],
    provinces: dict[int, dict],
    nations: dict[int, dict],
    slots: dict[str, Any],
    header: list[str],
    body: list[list[str]],
    from_id: int | None,
    to_id: int,
    pids: list[int],
    cycle: str | int,
) -> None:
    """Move provinces to another nation. Mutates world, slots, and the sector-control rows."""
    assert_public_nation(to_id, nations, "transfer --to")
    if from_id is not None:
        assert_public_nation(from_id, nations, "transfer --from")
        if from_id == to_id:
            raise ValueError("from and to nation must differ")
    if not pids:
        raise ValueError("list at least one province id")
    resolved_from: list[int] = []
    for pid in pids:
        assert_public_province(pid, provinces, "transfer")
        owner = provinces[pid].get("nation_id")
        if from_id is None:
            if owner is None:
                raise ValueError(f"province {pid} is unclaimed")
            source = int(owner)
            assert_public_nation(source, nations, "transfer --from")
            if source == to_id:
                raise ValueError("from and to nation must differ")
        else:
            source = from_id
            if owner != source:
                raise ValueError(f"province {pid} is owned by nation {owner}, not {source}")
        resolved_from.append(source)

    to_name = nations[to_id]["name"]
    owners = set(resolved_from)
    for source in owners:
        from_n = nations[source]
        from_list = list(from_n.get("provinces") or [])
        for pid, pid_source in zip(pids, resolved_from):
            if pid_source == source and pid in from_list:
                from_list.remove(pid)
        from_list.sort()
        from_n["provinces"] = from_list
        from_n["province_count"] = len(from_list)
    to_n = nations[to_id]
    to_list = list(to_n.get("provinces") or [])
    for pid in pids:
        world["provinces"][str(pid)]["nation_id"] = to_id
        if pid not in to_list:
            to_list.append(pid)
    to_list.sort()
    to_n["provinces"] = to_list
    to_n["province_count"] = len(to_list)

    slot_provs = slots.get("provinces") or {}
    for pid in pids:
        row = slot_provs.get(str(pid))
        if isinstance(row, dict):
            row["nation_id"] = to_id
            row["nation"] = to_name

    if header != ["sector_id", "controller", "cycle"]:
        raise ValueError("sector_control.csv: header must be sector_id,controller,cycle")
    _apply_sector_transfer(body, pids, to_id, cycle)


def _apply_sector_transfer(body: list[list[str]], pids: list[int], to_id: int, cycle: str | int) -> None:
    """Point sector rows at the new owner without erasing a front.

    One row per sector is the baseline. It is rewritten, as before.
    Two or more rows are a timeline. Those earlier cycles stay, the new
    holder is recorded at ``cycle``, and a warning is printed.
    """
    cycle_text = str(int(cycle))
    targets = {f"{pid}-{letter}" for pid in pids for letter in ("A", "B", "C")}
    grouped: dict[str, list[list[str]]] = {}
    for row in body:
        if row and row[0].strip() in targets:
            grouped.setdefault(row[0].strip(), []).append(row)
    timeline = {sid.split("-", 1)[0] for sid, rows in grouped.items() if len(rows) > 1}
    warned: list[str] = []
    for sid, rows in grouped.items():
        if sid.split("-", 1)[0] not in timeline:
            for row in rows:
                row[1] = str(to_id)
                row[2] = cycle_text
            continue
        warned.append(sid)
        matched = [row for row in rows if len(row) > 2 and row[2].strip() == cycle_text]
        if matched:
            for row in matched:
                row[1] = str(to_id)
        else:
            body.append([sid, str(to_id), cycle_text])
    if warned:
        provinces = ", ".join(sorted({sid.split("-", 1)[0] for sid in warned}, key=int))
        eprint(
            f"warning: transfer of province {provinces} would wipe the sector timeline "
            f"({', '.join(sorted(warned))}). Earlier cycles were kept. "
            f"Holder {to_id} is recorded at cycle {cycle_text}."
        )


def _sector_match(sector_id: str) -> tuple[str, int]:
    text = sector_id.strip()
    prefix, _, letter = text.rpartition("-")
    if not prefix.isdigit() or letter not in ("A", "B", "C"):
        raise ValueError(f"{sector_id} is not a sector id (expected 562-B)")
    return text, int(prefix)


def _known_sector_ids() -> set[str]:
    path = DATA / "sectors.geojson"
    if not path.is_file():
        raise ValueError("missing data/sectors.geojson")
    data = json.loads(path.read_text(encoding="utf-8"))
    found = set()
    for feature in data.get("features") or []:
        sid = (feature.get("properties") or {}).get("id")
        if isinstance(sid, str):
            found.add(sid)
    return found


def _history_snapshots() -> list[dict]:
    index_path = DATA / "history" / "index.json"
    if not index_path.is_file():
        return []
    index = json.loads(index_path.read_text(encoding="utf-8"))
    files = index["snapshots"] if isinstance(index, dict) else index
    snaps = []
    for name in files:
        if not isinstance(name, str):
            continue
        path = DATA / "history" / name
        if path.is_file():
            snaps.append(json.loads(path.read_text(encoding="utf-8")))
    return snaps


def official_owners(provinces: dict[int, dict]) -> dict[int, int | None]:
    """History transfers win. A province with no transfer keeps world.json."""
    owners: dict[int, int | None] = {}
    for snap in _history_snapshots():
        for row in snap.get("transfers") or []:
            if not isinstance(row, dict):
                continue
            pid = row.get("province", row.get("id"))
            if isinstance(pid, bool) or not isinstance(pid, int):
                continue
            owner = row.get("owner")
            owners[pid] = None if owner in (None, "") else int(owner)
    resolved: dict[int, int | None] = {}
    for pid, prov in provinces.items():
        if pid in owners:
            resolved[pid] = owners[pid]
            continue
        nation = prov.get("nation_id")
        resolved[pid] = None if nation is None else int(nation)
    return resolved


def latest_sector_holders(body: list[list[str]]) -> dict[str, str]:
    """Latest row per sector. The same cycle: the later row in the file wins."""
    chosen: dict[str, tuple[int, int, str]] = {}
    for index, row in enumerate(body):
        if not row or len(row) < 3:
            continue
        sid = row[0].strip()
        if not sid or sid == "sector_id":
            continue
        cycle_text = row[2].strip()
        if not cycle_text.isdigit():
            continue
        cycle = int(cycle_text)
        prev = chosen.get(sid)
        if prev is None or cycle >= prev[0]:
            chosen[sid] = (cycle, index, row[1].strip())
    return {sid: item[2] for sid, item in chosen.items()}


def apply_sector_set(
    header: list[str],
    body: list[list[str]],
    sector_id: str,
    nation_id: str,
    cycle: str,
    known_ids: set[str],
    provinces: dict[int, dict],
    nations: dict[int, dict],
) -> str:
    """Append or update one sector holder. Returns 'added' or 'updated'."""
    if header != ["sector_id", "controller", "cycle"]:
        raise ValueError("sector_control.csv: header must be sector_id,controller,cycle")
    sid, pid = _sector_match(sector_id)
    if sid not in known_ids:
        raise ValueError(f"{sid} is not in sectors.geojson")
    assert_public_province(pid, provinces, "sector set")
    prov = provinces[pid]
    state = prov.get("state") or "explored"
    if state != "explored":
        raise ValueError(
            f"sector set: province {pid} is {state}. Naming a holder there would leak a front through the fog."
        )
    cycle_text = str(cycle).strip()
    if not cycle_text.isdigit():
        raise ValueError("cycle must be a whole number")
    controller = str(nation_id).strip()
    if not controller.isdigit():
        raise ValueError(f"sector set: nation {nation_id} is not a nation id")
    assert_public_nation(int(controller), nations, "sector set")
    owner = prov.get("nation_id")
    owner_s = "" if owner is None else str(int(owner))
    concealed = sector_safety.concealed_ids(_history_snapshots())
    reason = sector_safety.hidden_front_reason(sid, controller, state, concealed, owner_s)
    if reason:
        raise ValueError(f"sector set: {reason}")
    updated = 0
    for row in body:
        if row and row[0].strip() == sid and len(row) > 2 and row[2].strip() == cycle_text:
            row[1] = controller
            updated += 1
    if updated:
        return "updated"
    body.append([sid, controller, cycle_text])
    return "added"


def parse_sector_triples(items: list[str]) -> list[tuple[str, str, str]]:
    """Sector, nation, and cycle, repeated. ``562-B 26 6 563-A 25 6``."""
    if len(items) % 3 != 0:
        raise ValueError(
            "sector set: expected sector, nation, and cycle, repeated "
            f"(for example 562-B 26 6). Got {len(items)} values."
        )
    return [(items[i], items[i + 1], items[i + 2]) for i in range(0, len(items), 3)]


def parse_sector_package(text: str) -> list[tuple[str, str, str]]:
    """CSV rows of sector, nation, cycle. A header and blank or # lines are optional."""
    kept: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        kept.append(line)
    if not kept:
        raise ValueError("sector set: package file has no rows.")
    parsed = list(csv.reader(kept))
    header_names = {
        "sector": "sector",
        "sector_id": "sector",
        "nation": "nation",
        "controller": "nation",
        "holder": "nation",
        "cycle": "cycle",
    }
    first = [cell.strip().lower() for cell in parsed[0]]
    columns: dict[str, int] | None = None
    start = 0
    if first and first[0] in {"sector", "sector_id"}:
        columns = {}
        for index, cell in enumerate(first):
            key = header_names.get(cell)
            if key and key not in columns:
                columns[key] = index
        missing = [name for name in ("sector", "nation", "cycle") if name not in columns]
        if missing:
            raise ValueError("sector set: package header must include sector, nation, and cycle.")
        start = 1
    rows: list[tuple[str, str, str]] = []
    for row in parsed[start:]:
        if not any(cell.strip() for cell in row):
            continue
        if columns is None:
            if len(row) < 3:
                raise ValueError(f"sector set: package row needs 3 columns, got {row!r}")
            rows.append((row[0], row[1], row[2]))
            continue
        try:
            rows.append((row[columns["sector"]], row[columns["nation"]], row[columns["cycle"]]))
        except IndexError as err:
            raise ValueError(f"sector set: package row is short: {row!r}") from err
    if not rows:
        raise ValueError("sector set: package file has no rows.")
    return rows


def fully_held_warnings(provinces: dict[int, dict], nations: dict[int, dict], body: list[list[str]], known_ids: set[str]) -> list[str]:
    """Provinces whose every sector is held by someone other than the official owner.

    A partial front is not listed. Nothing here changes ownership.
    """
    holders = latest_sector_holders(body)
    by_province: dict[int, dict[str, str]] = {}
    for sid in known_ids:
        try:
            pid = int(sid.split("-", 1)[0])
        except ValueError:
            continue
        if sid not in holders:
            continue
        by_province.setdefault(pid, {})[sid] = holders[sid]
    owners = official_owners(provinces)
    lines = []
    for pid in sorted(by_province):
        sector_holders = by_province[pid]
        present = [sid for sid in known_ids if sid.startswith(f"{pid}-")]
        if not present or any(sid not in sector_holders for sid in present):
            continue
        values = {sector_holders[sid] for sid in present}
        if len(values) != 1:
            continue
        holder = next(iter(values))
        if holder != "" and not holder.isdigit():
            continue
        official = owners.get(pid)
        official_s = "" if official is None else str(int(official))
        if holder == official_s:
            continue
        if holder == "":
            holder_id = "none"
            holder_name = "Unclaimed"
        else:
            holder_id = int(holder)
            holder_nation = nations.get(holder_id)
            holder_name = holder_nation.get("short_name") if holder_nation else "unknown nation"
        if official is None:
            owner_name = "Unclaimed"
            owner_id = "none"
        else:
            owner_nation = nations.get(int(official))
            owner_name = owner_nation.get("short_name") if owner_nation else "unknown nation"
            owner_id = str(int(official))
        lines.append(
            f"{pid}\tsector sheet: {holder_name} ({holder_id})\tofficial owner: {owner_name} ({owner_id})"
        )
    return lines


def _holder_label(holder: str, nations: dict[int, dict]) -> str:
    if holder == "":
        return "Unclaimed (none)"
    if not holder.isdigit():
        return f"unknown ({holder})"
    holder_id = int(holder)
    nation = nations.get(holder_id)
    name = nation.get("short_name") if nation else "unknown nation"
    return f"{name} ({holder_id})"


def partial_front_warnings(nations: dict[int, dict], body: list[list[str]], known_ids: set[str]) -> list[str]:
    """Provinces whose sectors are not all held by the same nation.

    Every sector of the province has to have a row. A partial front is only
    printed. Nothing here changes ownership.
    """
    holders = latest_sector_holders(body)
    by_province: dict[int, dict[str, str]] = {}
    for sid in known_ids:
        try:
            pid = int(sid.split("-", 1)[0])
        except ValueError:
            continue
        if sid not in holders:
            continue
        by_province.setdefault(pid, {})[sid] = holders[sid]
    lines = []
    for pid in sorted(by_province):
        sector_holders = by_province[pid]
        present = sorted(sid for sid in known_ids if sid.startswith(f"{pid}-"))
        if not present or any(sid not in sector_holders for sid in present):
            continue
        if len({sector_holders[sid] for sid in present}) < 2:
            continue
        parts = [f"{sid} {_holder_label(sector_holders[sid], nations)}" for sid in present]
        lines.append(f"{pid}\t" + "; ".join(parts))
    return lines


def cmd_sector_set(args: argparse.Namespace) -> None:
    triples: list[tuple[str, str, str]] = []
    package = getattr(args, "package", None)
    if package:
        path = Path(package)
        if not path.is_file():
            raise ValueError(f"sector set: package file not found: {package}")
        triples.extend(parse_sector_package(path.read_text(encoding="utf-8")))
    triples.extend(parse_sector_triples(list(getattr(args, "rows", None) or [])))
    if not triples:
        raise ValueError("sector set: give sector, nation, and cycle, or --file with those rows.")
    _world, provinces, nations = load_world()
    path = DATA / "sector_control.csv"
    header, body = read_csv_rows(path)
    if header != ["sector_id", "controller", "cycle"]:
        raise ValueError("sector_control.csv: header must be sector_id,controller,cycle")
    known = _known_sector_ids()
    trial = [list(row) for row in body]
    planned: list[tuple[str, str, str, str]] = []
    errors: list[str] = []
    for sector_id, nation, cycle in triples:
        try:
            action = apply_sector_set(header, trial, sector_id, nation, cycle, known, provinces, nations)
        except ValueError as err:
            errors.append(str(err))
            continue
        planned.append((str(sector_id).strip(), str(nation).strip(), str(cycle).strip(), action))
    if errors:
        if len(triples) == 1 and len(errors) == 1:
            raise ValueError(errors[0])
        raise ValueError("sector set: nothing written.\n" + "\n".join(errors))
    print(f"Sector rows: {len(planned)}")
    for sector_id, nation, cycle, action in planned:
        print(f"{sector_id}\tholder {nation}\tcycle {cycle}\t{action}")
    safe_write(path, write_csv_rows(path, header, trial), args.dry_run)


def cmd_sector_warn(args: argparse.Namespace) -> None:
    """List fully held provinces, and with --partial the split ones. Does not write."""
    _world, provinces, nations = load_world()
    path = DATA / "sector_control.csv"
    header, body = read_csv_rows(path)
    if header != ["sector_id", "controller", "cycle"]:
        raise ValueError("sector_control.csv: header must be sector_id,controller,cycle")
    known = _known_sector_ids()
    lines = fully_held_warnings(provinces, nations, body, known)
    print("Provinces fully held on the sector sheet, with no official transfer to that holder.")
    print("Ownership was not changed.")
    if not lines:
        print("None.")
    else:
        print("province\tsector-sheet holder\tofficial owner")
        for line in lines:
            print(line)
        print(f"{len(lines)} provinces.")
    if not getattr(args, "partial", False):
        return
    partial = partial_front_warnings(nations, body, known)
    print("Provinces whose sectors are split between holders.")
    print("Ownership was not changed.")
    if not partial:
        print("None.")
        return
    print("province\tholders")
    for line in partial:
        print(line)
    print(f"{len(partial)} provinces.")


def cmd_transfer(args: argparse.Namespace) -> None:
    world, provinces, nations = load_world()
    from_id = int(args.from_nation)
    to_id = int(args.to_nation)
    pids = [int(x) for x in args.provinces]
    slots_path = DATA / "province_slots.json"
    slots = json.loads(slots_path.read_text(encoding="utf-8"))
    control_path = DATA / "sector_control.csv"
    header, body = read_csv_rows(control_path)
    apply_transfer(world, provinces, nations, slots, header, body, from_id, to_id, pids, args.cycle)

    settlements_path = DATA / "settlements.csv"
    settlement_header, settlement_body = read_csv_rows(settlements_path)
    if settlement_header != ["nation", "province", "name", "type", "port", "sector_id"]:
        raise ValueError("settlements.csv: header must be nation,province,name,type,port,sector_id")
    # The sheet stores the short name. The full name, with the tier, is the same nation.
    owner_label = nations[to_id]["short_name"]
    moved = {str(pid) for pid in pids}
    for row in settlement_body:
        if len(row) >= 2 and row[1].strip() in moved:
            row[0] = owner_label

    world_text = dumps_json(world, DATA / "world.json")
    slots_text = dumps_json(slots, slots_path)
    control_text = write_csv_rows(control_path, header, body)
    settlement_text = write_csv_rows(settlements_path, settlement_header, settlement_body)
    files = (
        (DATA / "world.json", world_text),
        (slots_path, slots_text),
        (control_path, control_text),
        (settlements_path, settlement_text),
    )
    changed_files: list[tuple[Path, str, str]] = []
    for path, text in files:
        old = path.read_bytes().decode("utf-8") if path.is_file() else ""
        if text_changed(old, text):
            changed_files.append((path, text, old))
        else:
            print("No changes.")
    if not changed_files:
        print("Nothing to write.")
        return

    if args.dry_run:
        for path, text, old in changed_files:
            diff_summary(old, text, path.relative_to(ROOT).as_posix())
        print("(dry-run: not writing)")
        return

    # Write in order; restore all on failure after first successful write.
    written: list[tuple[Path, Path | None]] = []
    try:
        for path, text, _old in changed_files:
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup = None
            if path.is_file():
                backup = BACKUP_DIR / f"{path.name}.{stamp}.bak"
                shutil.copy2(path, backup)
                print(f"Backup: {backup.relative_to(ROOT)}")
            tmp = path.with_suffix(path.suffix + ".nb.tmp")
            tmp.write_bytes(text.encode("utf-8"))
            os.replace(tmp, path)
            written.append((path, backup))
        run_secrecy_check()
    except RuntimeError as err:
        for path, backup in reversed(written):
            if backup and backup.is_file():
                shutil.copy2(backup, path)
        raise SystemExit(str(err)) from err
    names = ", ".join(path.relative_to(ROOT).as_posix() for path, _text, _old in changed_files)
    print(f"Wrote {names}")


def cmd_limits_check(args: argparse.Namespace) -> None:
    slots_path = DATA / "province_slots.json"
    slots = json.loads(slots_path.read_text(encoding="utf-8"))
    _, provinces, nations = load_world()
    default_max = args.default_max
    only_type = args.type.strip() if args.type else None

    violations: list[tuple[int, str, int, int]] = []
    for key, row in (slots.get("provinces") or {}).items():
        if not str(key).isdigit():
            continue
        pid = int(key)
        if pid not in provinces:
            continue
        limits = row.get("limits") if isinstance(row, dict) else None
        if not isinstance(limits, dict):
            if default_max is None:
                continue
            built_list = row.get("built") or [] if isinstance(row, dict) else []
            counts: dict[str, int] = {}
            for item in built_list:
                counts[str(item)] = counts.get(str(item), 0) + 1
            for btype, count in counts.items():
                if only_type and btype != only_type:
                    continue
                if count > default_max:
                    violations.append((pid, btype, count, default_max))
            continue
        for btype, spec in limits.items():
            if only_type and btype != only_type:
                continue
            if not isinstance(spec, dict):
                continue
            built = int(spec.get("built") or 0)
            max_val = spec.get("max")
            if max_val is None or max_val == "":
                if default_max is not None:
                    max_val = default_max
                else:
                    continue
            max_n = int(max_val)
            if built > max_n:
                violations.append((pid, btype, built, max_n))

    if not violations:
        print("No building-limit violations found.")
        return

    by_nation: dict[int, list[tuple[int, str, int, int]]] = {}
    for pid, btype, built, max_n in violations:
        nid = provinces[pid].get("nation_id")
        if nid is None:
            nid = -1
        by_nation.setdefault(int(nid), []).append((pid, btype, built, max_n))

    print(f"Provinces over limit ({len(violations)} row(s)):")
    for pid, btype, built, max_n in sorted(violations):
        nid = provinces[pid].get("nation_id")
        nname = nations.get(int(nid), {}).get("short_name") or nations.get(int(nid), {}).get("name") if nid else "?"
        print(f"  province {pid} (nation {nid} {nname}): {btype} built={built} max={max_n}")

    print("\nBy nation:")
    for nid in sorted(by_nation):
        label = nations.get(nid, {}).get("name", "unclaimed") if nid >= 0 else "unknown"
        print(f"  nation {nid} ({label}): {len(by_nation[nid])} violation(s)")
    raise SystemExit(1)


def _unique_backup(path: Path, stamp: str) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    candidate = BACKUP_DIR / f"{path.name}.{stamp}.bak"
    n = 2
    while candidate.exists():
        candidate = BACKUP_DIR / f"{path.name}.{stamp}.{n}.bak"
        n += 1
    return candidate


def _rollback(written: list[tuple[Path, Path | None]]) -> None:
    for path, backup in reversed(written):
        if backup is not None and backup.is_file():
            shutil.copy2(backup, path)
            eprint(f"Secrecy check failed; restored {path.name} from backup.")
        else:
            path.unlink(missing_ok=True)
            eprint(f"Secrecy check failed; removed new {path.name}.")


def safe_write_many(items: list[tuple[Path, str | bytes]], dry_run: bool) -> None:
    """Write several files with one diff, one backup pass, and one secrecy check."""
    prepared: list[tuple[Path, bytes, bytes, bool]] = []
    changed = False
    for path, data in items:
        new_b = data.encode("utf-8") if isinstance(data, str) else data
        old_b = path.read_bytes() if path.is_file() else b""
        rel = path.relative_to(ROOT).as_posix()
        if isinstance(data, str):
            old_text = old_b.decode("utf-8") if old_b else ""
            this_changed = text_changed(old_text, data)
            if this_changed:
                diff_summary(old_text, data, rel)
            else:
                print("No changes.")
        elif old_b == new_b:
            this_changed = False
            print(f"No changes to {rel}.")
        else:
            this_changed = True
            action = "replace" if path.is_file() else "add"
            print(f"Binary {rel}: {action} ({len(new_b)} bytes)")
        if this_changed:
            changed = True
        prepared.append((path, new_b, old_b, this_changed))
    if not changed:
        print("Nothing to write.")
        return
    if dry_run:
        print("(dry-run: not writing)")
        return

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    written: list[tuple[Path, Path | None]] = []
    try:
        for path, new_b, old_b, this_changed in prepared:
            if not this_changed:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            backup = None
            if path.is_file():
                backup = _unique_backup(path, stamp)
                shutil.copy2(path, backup)
                print(f"Backup: {backup.relative_to(ROOT)}")
            tmp = path.with_suffix(path.suffix + ".nb.tmp")
            tmp.write_bytes(new_b)
            try:
                os.replace(tmp, path)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise
            written.append((path, backup))
        run_secrecy_check()
    except RuntimeError as err:
        _rollback(written)
        raise SystemExit(str(err)) from err
    except Exception:
        _rollback(written)
        raise
    names = ", ".join(path.relative_to(ROOT).as_posix() for path, _backup in written)
    print(f"Wrote {names}")


def nation_slug(name: str) -> str:
    """Slug of the nation name, matching assets/flags/*.png.

    world.json `name` ends with a tier parenthesis such as " (major)". The files
    already in the repo drop that suffix (which is `short_name` for every nation)
    and turn everything else that is not a letter or digit into a hyphen.
    """
    base = re.sub(r"\s*\([^)]*\)\s*$", "", name.strip())
    slug = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")
    if not slug or slug in {".", ".."}:
        raise ValueError(f"nation name {name!r} does not yield a flag slug")
    return slug


def assert_png(path: Path) -> tuple[int, int]:
    """Reject anything that is not a PNG: signature, IHDR, chunk CRCs, and IEND."""
    data = path.read_bytes()
    if len(data) < 8 or data[:8] != PNG_SIG:
        raise ValueError(f"{path}: not a PNG (bad signature)")
    valid_depth = {
        0: {1, 2, 4, 8, 16},
        2: {8, 16},
        3: {1, 2, 4, 8},
        4: {8, 16},
        6: {8, 16},
    }
    pos = 8
    saw_ihdr = False
    saw_iend = False
    width = height = 0
    first = True
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        if length > len(data) or pos + 12 + length > len(data):
            raise ValueError(f"{path}: truncated PNG chunk")
        ctype = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        crc_got = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])[0]
        crc_calc = zlib.crc32(ctype + chunk) & 0xFFFFFFFF
        if crc_got != crc_calc:
            raise ValueError(f"{path}: PNG chunk CRC mismatch")
        if first and ctype != b"IHDR":
            raise ValueError(f"{path}: PNG must start with IHDR")
        first = False
        if ctype == b"IHDR":
            if length != 13 or saw_ihdr:
                raise ValueError(f"{path}: bad IHDR")
            width, height, bit_depth, color_type, comp, filt, inter = struct.unpack(">IIBBBBB", chunk)
            if width <= 0 or height <= 0:
                raise ValueError(f"{path}: PNG has empty dimensions")
            if color_type not in valid_depth or bit_depth not in valid_depth[color_type]:
                raise ValueError(f"{path}: PNG color type or bit depth is invalid")
            if comp != 0 or filt != 0 or inter not in (0, 1):
                raise ValueError(f"{path}: PNG IHDR flags are invalid")
            saw_ihdr = True
        if ctype == b"IEND":
            if length != 0:
                raise ValueError(f"{path}: IEND must be empty")
            saw_iend = True
            pos += 12 + length
            break
        pos += 12 + length
    if not saw_ihdr or not saw_iend:
        raise ValueError(f"{path}: PNG is missing IHDR or IEND")
    if pos != len(data):
        raise ValueError(f"{path}: trailing bytes after IEND")
    return width, height


def cmd_flag_set(args: argparse.Namespace) -> None:
    """Copy a real PNG to assets/flags/<slug>.png and point data/flags.json at it."""
    _world, _provinces, nations = load_world()
    nid = int(args.nation)
    assert_public_nation(nid, nations, "flag set")
    src = Path(args.png).expanduser()
    if not src.is_file():
        raise ValueError(f"PNG not found: {src}")
    width, height = assert_png(src)
    nation = nations[nid]
    slug = nation_slug(nation["name"])
    rel = f"assets/flags/{slug}.png"
    dest = (ROOT / "assets" / "flags" / f"{slug}.png").resolve()
    flag_dir = (ROOT / "assets" / "flags").resolve()
    if flag_dir not in dest.parents:
        raise ValueError("flag path escapes assets/flags")
    flags_path = DATA / "flags.json"
    raw = json.loads(flags_path.read_text(encoding="utf-8")) if flags_path.is_file() else {}
    if not isinstance(raw, dict):
        raise ValueError("flags.json must be an object")
    for key, existing in raw.items():
        if existing == rel and str(key) != str(nid):
            raise ValueError(f"{rel} is already used by nation {key}")
    raw[str(nid)] = rel
    print(f"Flag for nation {nid} ({nation['short_name']}): {rel} ({width}x{height})")
    safe_write_many([(dest, src.read_bytes()), (flags_path, dumps_json(raw, flags_path))], args.dry_run)


def _rename_settlement_fields(node: Any, old: str, new: str, nation_id: int) -> bool:
    changed = False
    if isinstance(node, dict):
        nation = node.get("nation")
        same_nation = nation == nation_id or (
            isinstance(nation, str) and nation.isdigit() and int(nation) == nation_id
        )
        if same_nation and node.get("settlement") == old:
            node["settlement"] = new
            changed = True
        for value in node.values():
            if _rename_settlement_fields(value, old, new, nation_id):
                changed = True
    elif isinstance(node, list):
        for item in node:
            if _rename_settlement_fields(item, old, new, nation_id):
                changed = True
    return changed


def _retarget_capital_routes(
    old: str,
    new: str,
    nation_id: int,
    pending: dict[Path, str] | None = None,
) -> list[tuple[Path, str]]:
    """Keep trade endpoints that named this capital pointing at the new name."""
    if not old or old == new:
        return []
    paths = [DATA / "trade_routes.json"]
    history = DATA / "history"
    if history.is_dir():
        paths.extend(sorted(history.glob("*.json")))
    if pending:
        for path in pending:
            if path not in paths:
                paths.append(path)
    found: list[tuple[Path, str]] = []
    for path in paths:
        if pending is not None and path in pending:
            data = json.loads(pending[path])
        elif path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            continue
        if not _rename_settlement_fields(data, old, new, nation_id):
            continue
        text = dumps_json(data, path)
        if pending is not None:
            pending[path] = text
        found.append((path, text))
    return found


def cmd_capital_set(args: argparse.Namespace) -> None:
    """Rename the capital the page renders.

    data/world.json stores where the capital sits (`capital_province` and
    `capital_xy`) and does not store the place name. js/map.js reads the name
    from the type=capital row in data/settlements.csv for that province
    (loadCapitalNames). Claim markers at the capital point use short_name, not
    this place name. data/infrastructure.json does not list capital markers;
    the page synthesizes the star from the nation record plus that settlement
    name. data/settlement_name_overrides.csv is what build_settlements.py
    reapplies, so the rename is written there too (sector <province>-A).
    """
    _world, provinces, nations = load_world()
    nid = int(args.nation)
    assert_public_nation(nid, nations, "capital set")
    name = str(args.name).strip()
    if not name or name.lower() == "terillia":
        raise ValueError("name is missing or reserved")
    if any(ch in name for ch in ",\"\r\n"):
        raise ValueError("capital name cannot contain commas or quotes (the map splits settlements.csv on commas)")
    nation = nations[nid]
    cap_pid = int(nation["capital_province"])
    assert_public_province(cap_pid, provinces, "capital set")

    settlements_path = DATA / "settlements.csv"
    header, body = read_csv_rows(settlements_path)
    if header != ["nation", "province", "name", "type", "port", "sector_id"]:
        raise ValueError("settlements.csv: header must be nation,province,name,type,port,sector_id")
    matches = [
        index
        for index, row in enumerate(body)
        if len(row) >= 6 and row[1].strip() == str(cap_pid) and row[3].strip().lower() == "capital"
    ]
    if len(matches) != 1:
        raise ValueError(f"nation {nid} has {len(matches)} capital rows for province {cap_pid}")
    row = body[matches[0]]
    if row[0].strip() != nation["short_name"]:
        raise ValueError(
            f"capital row for province {cap_pid} belongs to {row[0].strip()!r}, not {nation['short_name']}"
        )
    sector_id = row[5].strip()
    if sector_id != f"{cap_pid}-A":
        raise ValueError(f"capital row sector is {sector_id}, expected {cap_pid}-A")
    old_name = row[2]
    row[2] = name

    overrides_path = DATA / "settlement_name_overrides.csv"
    ov_header, ov_body = read_csv_rows(overrides_path)
    if ov_header != ["sector_id", "name"]:
        raise ValueError("settlement_name_overrides.csv: header must be sector_id,name")
    replaced = False
    for ov in ov_body:
        if ov and ov[0].strip() == sector_id:
            ov[1] = name
            replaced = True
    if not replaced:
        ov_body.append([sector_id, name])

    print(
        f"Capital of nation {nid} ({nation['short_name']}), province {cap_pid}: {old_name!r} -> {name!r}"
    )
    items: list[tuple[Path, str | bytes]] = [
        (settlements_path, write_csv_rows(settlements_path, header, body)),
        (overrides_path, write_csv_rows(overrides_path, ov_header, ov_body)),
    ]
    items.extend(_retarget_capital_routes(old_name, name, nid))
    safe_write_many(items, args.dry_run)


def _xy_pair(value: Any) -> list[Any] | None:
    if not isinstance(value, list) or len(value) < 2:
        return None
    if isinstance(value[0], bool) or isinstance(value[1], bool):
        return None
    if not isinstance(value[0], (int, float)) or not isinstance(value[1], (int, float)):
        return None
    return [value[0], value[1]]


def _find_place(places: list[dict[str, Any]], province: int, name: str, kind: str) -> dict[str, Any] | None:
    for place in places:
        if place.get("province") == province and place.get("name") == name and place.get("type") == kind:
            return place
    return None


def cmd_capital_move(args: argparse.Namespace) -> None:
    """Move a nation's capital to another province it owns.

    The old capital settlement becomes a city. The target province's city
    sector (sector A, or its city / main settlement if that row is missing)
    becomes type=capital. capital_xy is that settlement's marker in
    infrastructure.json. The province ledger's capital flag and map_label
    follow the move. Claims do not store a capital. --name is written to
    settlement_name_overrides.csv and to the capital row the page reads.
    """
    from batch_ops import run_capital_move

    run_capital_move(args)


def default_export_dir() -> Path:
    if os.name == "nt":
        return Path(WINDOWS_EXPORT_DIR)
    return Path("sync") / "out"


def export_directory(arg: str | None) -> Path:
    path = Path(arg) if arg else default_export_dir()
    if not path.is_absolute():
        path = Path.cwd() / path
    return path


def _git_bytes(root: Path, *args: str) -> bytes:
    proc = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise ValueError(f"git {' '.join(args)} failed: {detail}")
    return proc.stdout


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_export_files(root: Path) -> tuple[str, list[dict[str, str]]]:
    """Tracked changes versus HEAD, plus untracked files under data/ and assets/."""
    head_proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
        capture_output=True,
    )
    if head_proc.returncode != 0:
        detail = head_proc.stderr.decode("utf-8", "replace").strip()
        raise ValueError(f"export needs a git checkout with a HEAD commit ({detail})")
    base = head_proc.stdout.decode("utf-8").strip()
    if _git_bytes(root, "ls-files", "-u").strip():
        raise ValueError("export refused: unmerged files")

    status_of: dict[str, str] = {}
    raw = _git_bytes(root, "diff", "-z", "--name-status", "--no-renames", "HEAD")
    parts = raw.split(b"\0")
    index = 0
    while index + 1 < len(parts):
        code = parts[index].decode("utf-8", "surrogateescape")[:1]
        rel = parts[index + 1].decode("utf-8", "surrogateescape")
        index += 2
        if not rel:
            continue
        if code == "A":
            status_of[rel] = "added"
        elif code == "D":
            status_of[rel] = "deleted"
        else:
            status_of[rel] = "modified"

    others = _git_bytes(root, "ls-files", "-z", "--others", "--exclude-standard", "--", "data", "assets")
    for part in others.split(b"\0"):
        if not part:
            continue
        rel = part.decode("utf-8", "surrogateescape")
        if rel.startswith("data/") or rel.startswith("assets/"):
            status_of.setdefault(rel, "added")

    records: list[dict[str, str]] = []
    root_resolved = root.resolve()
    for rel in sorted(status_of):
        if "\\" in rel or rel.startswith("/") or ".." in Path(rel).parts:
            raise ValueError(f"export refused: unsafe path {rel}")
        status = status_of[rel]
        full = root / rel
        if status == "deleted" or not full.exists():
            blob = _git_bytes(root, "show", f"HEAD:{rel}")
            records.append({"path": rel, "sha256": _sha256(blob), "status": "deleted"})
            continue
        resolved = full.resolve()
        if root_resolved != resolved and root_resolved not in resolved.parents:
            raise ValueError(f"export refused: {rel} escapes the repository")
        if not full.is_file():
            raise ValueError(f"export refused: {rel} is not a regular file")
        records.append({"path": rel, "sha256": _file_sha256(full), "status": status})
    return base, records


def _print_export_plan(dest: Path, base: str, records: list[dict[str, str]]) -> None:
    print(f"Export {dest}")
    print(f"base {base}")
    if not records:
        print("No changed files.")
        return
    for row in records:
        print(f"{row['status']} {row['path']} {row['sha256']}")


def write_export_zip(dest: Path, root: Path, base: str, records: list[dict[str, str]]) -> None:
    if any(row["path"] == "manifest.json" for row in records):
        raise ValueError("export refused: a changed path is named manifest.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    manifest = {"base": base, "files": records}
    payload = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    tmp = dest.with_suffix(dest.suffix + ".nb.tmp")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", payload)
            for row in records:
                if row["status"] == "deleted":
                    continue
                archive.write(root / row["path"], arcname=row["path"])
        os.replace(tmp, dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def run_limits_check() -> None:
    try:
        cmd_limits_check(argparse.Namespace(default_max=None, type=None))
    except SystemExit as err:
        if err.code not in (0, None):
            eprint("export refused: building limits check failed")
            raise SystemExit("export refused: building limits check failed") from err


def cmd_export(args: argparse.Namespace) -> None:
    """Zip the working-tree diff. Never commits and never pushes."""
    dry = bool(getattr(args, "dry_run", False) or getattr(args, "export_dry_run", False))
    try:
        run_secrecy_check()
    except RuntimeError as err:
        eprint(f"export refused: check_history.py failed: {err}")
        raise SystemExit(f"export refused: check_history.py failed: {err}") from err
    run_limits_check()

    base, records = collect_export_files(ROOT)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    directory = export_directory(getattr(args, "out", None))
    dest = directory / f"map-{stamp}.zip"
    if dest.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        dest = directory / f"map-{stamp}.zip"
    _print_export_plan(dest, base, records)
    if dry:
        print("(dry-run: not writing)")
        return
    write_export_zip(dest, ROOT, base, records)
    print(f"Wrote {dest}")


def _marker_rows() -> list[dict[str, Any]]:
    world = json.loads((DATA / "world.json").read_text(encoding="utf-8"))
    infra = json.loads((DATA / "infrastructure.json").read_text(encoding="utf-8"))
    places = {}
    for place in infra.get("places") or []:
        places[(place.get("type"), place.get("province"), place.get("name"))] = place
    capitals = {}
    for nation in world["nations"]:
        xy = nation.get("capital_xy") or [None, None]
        capitals[int(nation["capital_province"])] = {
            "nation_id": int(nation["id"]),
            "x": xy[0],
            "y": xy[1],
            "name": nation.get("short_name"),
        }
    rows = []
    with (DATA / "settlements.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            sector = (row.get("sector_id") or "").strip()
            kind = (row.get("type") or "").strip().lower()
            name = (row.get("name") or "").strip()
            if not sector or not str(row.get("province") or "").isdigit():
                continue
            province = int(row["province"])
            if kind == "capital":
                cap = capitals.get(province) or {}
                rows.append(
                    {
                        "sector": sector,
                        "province": province,
                        "name": name,
                        "kind": kind,
                        "x": cap.get("x"),
                        "y": cap.get("y"),
                        "target": "capital",
                        "place_id": None,
                        "nation_id": cap.get("nation_id"),
                    }
                )
                continue
            place = places.get((kind, province, name))
            rows.append(
                {
                    "sector": sector,
                    "province": province,
                    "name": name,
                    "kind": kind,
                    "x": None if place is None else place.get("x"),
                    "y": None if place is None else place.get("y"),
                    "target": "missing" if place is None else "infrastructure",
                    "place_id": None if place is None else place.get("id"),
                    "nation_id": None if place is None else place.get("nation"),
                }
            )
    return rows


def _follow_marker_roads(infra: dict[str, Any], moves: list[dict[str, Any]]) -> int:
    """Keep a road end on a settlement marker when that marker moves."""
    pending = []
    for move in moves:
        if not move.get("ok", True) or not move.get("moved", True):
            continue
        old_x, old_y = move.get("old_x"), move.get("old_y")
        new_x, new_y = move.get("x"), move.get("y")
        if not isinstance(old_x, (int, float)) or not isinstance(new_x, (int, float)):
            continue
        if not isinstance(old_y, (int, float)) or not isinstance(new_y, (int, float)):
            continue
        pending.append(move)
    if not pending:
        return 0
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from road_ends import Land, shift_marker

    land = Land(ROOT)
    total = 0
    for move in pending:
        total += shift_marker(
            infra,
            (move["old_x"], move["old_y"]),
            (move["x"], move["y"]),
            move.get("nation_id"),
            land,
        )
    if total:
        print(f"Road ends following markers: {total}")
    return total


def _apply_marker_moves(moves: list[dict[str, Any]], dry_run: bool) -> None:
    world = json.loads((DATA / "world.json").read_text(encoding="utf-8"))
    infra = json.loads((DATA / "infrastructure.json").read_text(encoding="utf-8"))
    by_id = {str(place.get("id")): place for place in infra.get("places") or []}
    nations = {int(nation["id"]): nation for nation in world["nations"]}
    summary = []
    changed = False
    for move in moves:
        if not move.get("ok", True):
            summary.append(f"{move.get('sector')}: {move.get('reason', 'not moved')}")
            continue
        if not move.get("moved", True):
            continue
        old = (move.get("old_x"), move.get("old_y"))
        summary.append(
            f"{move['sector']} {move.get('kind')} {move.get('name')}: {old} -> ({move['x']}, {move['y']})"
        )
        if move.get("target") == "capital" and move.get("nation_id") in nations:
            nations[int(move["nation_id"])]["capital_xy"] = [move["x"], move["y"]]
            changed = True
        elif move.get("target") == "infrastructure" and str(move.get("place_id")) in by_id:
            place = by_id[str(move["place_id"])]
            place["x"] = move["x"]
            place["y"] = move["y"]
            changed = True
    roads_changed = _follow_marker_roads(infra, moves) > 0
    if roads_changed:
        changed = True
    if not summary:
        print("No marker moves.")
        return
    for line in summary[:40]:
        print(line)
    if len(summary) > 40:
        print(f"... {len(summary) - 40} more")
    if not changed:
        print("Nothing to write.")
        return
    items: list[tuple[Path, str | bytes]] = []
    if any(move.get("target") == "capital" and move.get("moved") for move in moves):
        items.append((DATA / "world.json", dumps_json(world, DATA / "world.json")))
    if roads_changed or any(move.get("target") == "infrastructure" and move.get("moved") for move in moves):
        items.append((DATA / "infrastructure.json", dumps_json(infra, DATA / "infrastructure.json")))
    # These catalogs are one long line. A unified diff of that line is not readable.
    for path, text in items:
        old = path.read_text(encoding="utf-8") if path.is_file() else ""
        if old == text:
            continue
        print(f"Will rewrite {path.relative_to(ROOT).as_posix()} ({len(text)} bytes)")
    safe_write_many(items, dry_run)


def cmd_check_markers(args: argparse.Namespace) -> None:
    script = ROOT / "scripts" / "check_settlement_markers.py"
    if not script.is_file():
        raise ValueError(f"missing {script}")
    proc = subprocess.run(
        [sys.executable, str(script), "--root", str(ROOT), "--min-px", str(args.min_px)],
        cwd=ROOT,
    )
    raise SystemExit(proc.returncode)


def cmd_settlement_move(args: argparse.Namespace) -> None:
    sector = getattr(args, "sector_id", None)
    auto = bool(getattr(args, "auto", False))
    entire = bool(getattr(args, "all_markers", False))
    xy = getattr(args, "xy", None)
    if auto == (xy is not None):
        raise ValueError("use either --auto or --xy X Y")
    if entire and not auto:
        raise ValueError("--all is only valid with --auto")
    if not entire and not sector:
        raise ValueError("give a sector id, or pass --all --auto")
    if xy is not None:
        script = ROOT / "scripts" / "check_settlement_markers.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--root",
                str(ROOT),
                "--sector",
                sector,
                "--xy",
                str(xy[0]),
                str(xy[1]),
                "--min-px",
                "0",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            detail = (proc.stdout or proc.stderr or "point is outside the sector").strip()
            raise ValueError(detail)
        moves = []
        for row in _marker_rows():
            if row["sector"] != sector:
                continue
            if row["target"] == "missing":
                raise ValueError(f"{sector}: no infrastructure place for {row['kind']} {row['name']}")
            moves.append(
                {
                    **row,
                    "ok": True,
                    "old_x": row["x"],
                    "old_y": row["y"],
                    "x": round(float(xy[0]), 2),
                    "y": round(float(xy[1]), 2),
                    "moved": True,
                }
            )
        if not moves:
            raise ValueError(f"{sector}: no settlement")
        _apply_marker_moves(moves, args.dry_run)
        return

    script = ROOT / "scripts" / "marker_placement.py"
    if not script.is_file():
        raise ValueError(f"missing {script}")
    command = [sys.executable, str(script), "--root", str(ROOT), "place"]
    if not entire:
        command.extend(["--sector", sector])
    proc = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "placement failed").strip()
        raise ValueError(detail)
    moves = json.loads(proc.stdout)
    bad = [move for move in moves if not move.get("ok")]
    for move in bad:
        print(f"{move.get('sector')}: {move.get('reason', 'not placed')}")
    _apply_marker_moves(moves, args.dry_run)


def parse_religion_target(token: str, provinces: dict[int, dict], nations: dict[int, dict]) -> tuple[str, int]:
    text = token.strip()
    kind = None
    raw = text
    lower = text.lower()
    if lower.startswith("province:"):
        kind = "province"
        raw = text.split(":", 1)[1].strip()
    elif lower.startswith("nation:"):
        kind = "nation"
        raw = text.split(":", 1)[1].strip()
    if not raw.isdigit():
        raise ValueError(f"{token} is not a nation or province id")
    number = int(raw)
    is_nation = number in nations
    is_province = number in provinces
    if kind is None:
        if is_nation and is_province:
            raise ValueError(f"{number} is both a nation and a province; use nation:{number} or province:{number}")
        if is_nation:
            kind = "nation"
        elif is_province:
            kind = "province"
        else:
            raise ValueError(f"{number} is not a published nation or province")
    if kind == "nation":
        assert_public_nation(number, nations, "religion set")
    else:
        assert_public_province(number, provinces, "religion set")
    return kind, number


def apply_religion(
    header: list[str],
    body: list[list[str]],
    provinces: dict[int, dict],
    nations: dict[int, dict],
    target: str,
    name: str,
    color: str | None,
) -> tuple[str, int, str]:
    """Set one religion row. ``color`` None keeps an existing colour and leaves a new row blank."""
    if header != ["target", "id", "religion", "color"]:
        raise ValueError("religions.csv: header must be target,id,religion,color")
    kind, number = parse_religion_target(str(target), provinces, nations)
    religion = str(name).strip()
    if not religion or religion.lower() == "terillia":
        raise ValueError("religion name is missing or reserved")
    if any(ch in religion for ch in ",\"\r\n"):
        raise ValueError("religion name cannot contain commas or quotes")
    given = None if color is None else str(color).strip()
    if given and not re.fullmatch(r"#[0-9A-Fa-f]{3}|#[0-9A-Fa-f]{6}", given):
        raise ValueError("color must be a hex colour such as #2f6fbe")
    replaced = False
    for row in body:
        while len(row) < 4:
            row.append("")
        if row[0].strip().lower() == kind and row[1].strip() == str(number):
            row[0] = kind
            row[1] = str(number)
            row[2] = religion
            if given is not None:
                row[3] = given
            replaced = True
            break
    if not replaced:
        body.append([kind, str(number), religion, given or ""])
    shown = given if given is not None else ""
    return kind, number, shown


def cmd_religion_set(args: argparse.Namespace) -> None:
    """Map a nation or a province to a religion name. A province row overrides its nation."""
    _, provinces, nations = load_world()
    path = DATA / "religions.csv"
    if path.is_file():
        header, body = read_csv_rows(path)
    else:
        header, body = ["target", "id", "religion", "color"], []
    kind, number, shown = apply_religion(header, body, provinces, nations, str(args.target), str(args.name), args.color)
    print(f"Religion {kind} {number}: {args.name.strip()}" + (f" {shown}" if shown else ""))
    safe_write(path, write_csv_rows(path, header, body), args.dry_run)


def cmd_season(args: argparse.Namespace) -> None:
    import season_clock

    clock = season_clock.load_clock(DATA / "season_clock.json")
    moment = season_clock.parse_when(getattr(args, "when", None), clock)
    row = season_clock.describe(moment, clock)
    if getattr(args, "as_json", False):
        print(json.dumps(row, ensure_ascii=False, indent=2))
        return
    print(season_clock.format_report(row))


def cmd_counts(args: argparse.Namespace) -> None:
    """Compare history province counts with world.json. Does not write."""
    import province_counts

    world, _provinces, _nations = load_world()
    snaps = province_counts.load_snapshots(DATA / "history")
    cycle = args.cycle if args.cycle is not None else province_counts.latest_cycle(snaps)
    owners = province_counts.owners_at_cycle(world, snaps, int(cycle))
    counts = province_counts.history_counts(owners)
    print(province_counts.format_world_differences(province_counts.world_differences(world, counts), int(cycle)))
    sheet = getattr(args, "sheet", None)
    if sheet:
        path = Path(sheet)
        if not path.is_file():
            raise ValueError(f"counts: sheet export not found: {sheet}")
        sheet_counts = province_counts.load_sheet_counts(path, world)
        print(province_counts.format_sheet_differences(province_counts.sheet_differences(world, counts, sheet_counts)))


def cmd_changes(args: argparse.Namespace) -> None:
    import map_log

    path = map_log.log_path(DATA)
    entries = map_log.read_entries(path)
    since = getattr(args, "since", None)
    dates = None
    if since and not (len(since) == 10 and since[4] == "-" and since[7] == "-"):
        dates = _commit_dates(since)
    shown = map_log.filter_entries(entries, since, dates)
    print(map_log.format_entries(shown))


def _commit_dates(token: str) -> dict[str, str]:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "log", "-1", "--format=%H%x09%cd", "--date=short", token],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    sha, _, day = proc.stdout.strip().partition("\t")
    return {token.lower(): day, sha.lower(): day}


def _ledger_dir(args: argparse.Namespace):
    import private_ledger

    return private_ledger.resolve_ledger_dir(getattr(args, "ledger", None), ROOT)


def _nation_index():
    import private_ledger

    return private_ledger.nation_index(private_ledger.load_world(DATA))


def _print_warnings(warnings: list[str]) -> None:
    for warning in warnings:
        eprint(warning)


def cmd_builds_add(args: argparse.Namespace) -> None:
    import season_clock

    import build_queue

    clock = season_clock.load_clock(DATA / "season_clock.json")
    placed = build_queue.placement(clock, getattr(args, "on_date", None), args.cycle, args.season)
    ledger = _ledger_dir(args)
    import ledger_checks

    sheet = ledger / "buildings-current.csv"
    pairs = ledger_checks.warn_new_order(
        ledger,
        DATA,
        args.nation,
        args.item,
        args.location,
        buildings=sheet if sheet.is_file() else None,
    )
    for line in ledger_checks.overlap_warnings(pairs):
        eprint(line)
    if getattr(args, "strict", False) and pairs:
        raise SystemExit(1)
    print(
        build_queue.add_order(
            ledger,
            DATA,
            _nation_index(),
            args.nation,
            args.item,
            args.location,
            args.qty,
            args.note or "",
            args.source or "",
            placed,
            args.dry_run,
        )
    )


def cmd_builds_due(args: argparse.Namespace) -> None:
    import season_clock

    import build_queue

    clock = season_clock.load_clock(DATA / "season_clock.json")
    cycle, season, _moment = build_queue.query_season(clock, getattr(args, "on_date", None), args.season)
    orders, warnings = build_queue.load_orders(_ledger_dir(args), DATA, _nation_index())
    _print_warnings(warnings)
    print(build_queue.format_due(orders, cycle, season, clock))


def cmd_builds_list(args: argparse.Namespace) -> None:
    import build_queue

    orders, warnings = build_queue.load_orders(_ledger_dir(args), DATA, _nation_index())
    _print_warnings(warnings)
    if args.nation:
        key, _display = build_queue.canon_pair(args.nation, _nation_index(), "builds list")
        orders = [order for order in orders if order["nation_key"] == key]
    print(build_queue.format_list(orders))


def cmd_builds_mark(args: argparse.Namespace) -> None:
    import build_queue

    print(
        build_queue.mark_order(
            _ledger_dir(args),
            DATA,
            args.order_id,
            args.mark,
            args.note or "",
            args.dry_run,
            _nation_index(),
        )
    )


def cmd_ledger_add(args: argparse.Namespace) -> None:
    import season_clock

    import asset_ledger
    import build_queue

    clock = season_clock.load_clock(DATA / "season_clock.json")
    placed = build_queue.placement(clock, getattr(args, "on_date", None), args.cycle, args.season)
    amount = asset_ledger.parse_amount(args.amount, "ledger add")
    print(
        asset_ledger.add_event(
            _ledger_dir(args),
            DATA,
            _nation_index(),
            args.kind,
            args.nation,
            args.resource,
            amount,
            args.reason or "",
            args.source or "",
            placed,
            args.dry_run,
        )
    )


def cmd_ledger_balance(args: argparse.Namespace) -> None:
    import season_clock

    import asset_ledger
    import build_queue

    clock = season_clock.load_clock(DATA / "season_clock.json")
    if getattr(args, "at", None) and getattr(args, "on_date", None):
        raise ValueError("pass --at or --date, not both")
    if args.at:
        cycle, season = build_queue.parse_cycle_season(args.at, clock)
    else:
        fields = build_queue.moment_fields(season_clock.parse_when(getattr(args, "on_date", None), clock), clock)
        cycle, season = fields["cycle"], fields["season"]
    events, clock, resources = asset_ledger.load_events(_ledger_dir(args), DATA, _nation_index())
    nation_key = None
    if args.nation:
        nation_key, _display = build_queue.canon_pair(args.nation, _nation_index(), "ledger balance")
    query = (cycle, season_clock.season_index(clock, season))
    print(asset_ledger.format_balance(events, query, clock, resources, nation_key))


def cmd_ledger_history(args: argparse.Namespace) -> None:
    import build_queue

    import asset_ledger

    events, _clock, _resources = asset_ledger.load_events(_ledger_dir(args), DATA, _nation_index())
    key, _display = build_queue.canon_pair(args.nation, _nation_index(), "ledger history")
    print(asset_ledger.format_history(events, key))


def cmd_ledger_import(args: argparse.Namespace) -> None:
    import season_clock

    import asset_ledger
    import build_queue

    clock = season_clock.load_clock(DATA / "season_clock.json")
    placed = build_queue.placement(clock, getattr(args, "on_date", None), args.cycle, args.season)
    print(
        asset_ledger.import_opening(
            _ledger_dir(args),
            DATA,
            _nation_index(),
            Path(args.file),
            placed,
            args.dry_run,
        )
    )


def cmd_state(args: argparse.Namespace) -> None:
    import season_clock

    import asset_ledger
    import private_ledger

    clock = season_clock.load_clock(DATA / "season_clock.json")
    moment = season_clock.parse_when(getattr(args, "on_date", None), clock)
    dest = None
    if args.out:
        dest = private_ledger.refuse_repo_output(Path(args.out), ROOT)
    text = asset_ledger.render_state(_ledger_dir(args), DATA, moment, args.nation)
    print(text)
    if dest is not None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text + "\n", encoding="utf-8")
        print(f"Wrote {dest}")


def cmd_settle_check(args: argparse.Namespace) -> None:
    import season_clock

    import asset_ledger

    if args.cycle is not None and getattr(args, "on_date", None):
        raise ValueError("pass --cycle or --date, not both")
    clock = season_clock.load_clock(DATA / "season_clock.json")
    cycle = args.cycle if args.cycle is not None else asset_ledger.default_cycle(clock, getattr(args, "on_date", None))
    index = _nation_index()
    events, clock, resources = asset_ledger.load_events(_ledger_dir(args), DATA, index)
    sheet = asset_ledger.load_sheet(Path(args.sheet), resources)
    rows = asset_ledger.settle_rows(events, sheet, asset_ledger.winter_query(clock, cycle), index, resources)
    print(asset_ledger.format_settle(rows, cycle, clock))


def _outside_file(path: str) -> Path:
    import private_ledger

    return private_ledger.refuse_repo_input(Path(path), ROOT)


def _optional_export(explicit: str | None, ledger: Path, name: str) -> Path | None:
    if explicit:
        return _outside_file(explicit)
    candidate = ledger / name
    if candidate.is_file():
        return candidate
    return None


def _collect_exports(args: argparse.Namespace, ledger: Path, specs: tuple[tuple[str, str], ...]) -> tuple[dict[str, Path | None], list[str]]:
    """Explicit paths are refused inside the repo. A missing default file is reported, not created."""
    paths: dict[str, Path | None] = {}
    missing: list[str] = []
    for attr, filename in specs:
        explicit = getattr(args, attr, None)
        if explicit:
            paths[attr] = _outside_file(explicit)
            continue
        candidate = ledger / filename
        if candidate.is_file():
            paths[attr] = candidate
        else:
            paths[attr] = None
            missing.append(filename)
    return paths, missing


def _emit_report(text: str, dest: Path | None) -> None:
    print(text)
    if dest is None:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text + "\n", encoding="utf-8")
    print(f"Wrote {dest}")


def _cycle_season(args: argparse.Namespace, clock: dict, *, season_required: bool) -> tuple[int, str | None]:
    import season_clock

    import build_queue

    cycle = getattr(args, "cycle", None)
    season = getattr(args, "season", None)
    has_season = season not in (None, "")
    if season_required and (cycle is None) != (not has_season):
        raise ValueError("pass both --cycle and --season")
    if not season_required and cycle is None and has_season:
        raise ValueError("pass --cycle with --season")
    if cycle is None:
        fields = build_queue.moment_fields(season_clock.parse_when(None, clock), clock)
        return fields["cycle"], fields["season"] if season_required else None
    if int(cycle) < 1:
        raise ValueError(f"cycle {cycle} is before cycle 1")
    if has_season:
        return int(cycle), season_clock.canonical_season(clock, season)
    return int(cycle), None


def cmd_builds_import(args: argparse.Namespace) -> None:
    import npc_ledger

    text = npc_ledger.import_buildings(
        _ledger_dir(args),
        DATA,
        _outside_file(args.file),
        dry_run=args.dry_run,
        only_status=args.only_status,
        nation=args.nation,
        supersede_lump=args.supersede_lump,
        strict=getattr(args, "strict", False),
    )
    print(text)
    if getattr(args, "strict", False) and "Refused: overlaps" in text:
        raise SystemExit(1)


def cmd_builds_validate(args: argparse.Namespace) -> None:
    import ledger_checks
    import private_ledger

    ledger = _ledger_dir(args)
    dest = private_ledger.refuse_repo_output(Path(args.out), ROOT) if args.out else None
    buildings = _optional_export(args.buildings, ledger, "buildings-current.csv")
    report = ledger_checks.validate_buildings(ledger, DATA, buildings, world_spec=args.world)
    text = ledger_checks.format_validate(report)
    _emit_report(text, dest)
    if report["failed"]:
        raise SystemExit(1)


def cmd_builds_check(args: argparse.Namespace) -> None:
    import ledger_checks

    ledger = _ledger_dir(args)
    buildings = _optional_export(args.buildings, ledger, "buildings-current.csv")
    report = ledger_checks.check_buildings(ledger, DATA, buildings)
    print(ledger_checks.format_overlaps(report["overlaps"]))
    if report["failed"]:
        raise SystemExit(1)


def cmd_npc_reconcile(args: argparse.Namespace) -> None:
    import ledger_checks
    import private_ledger

    ledger = _ledger_dir(args)
    dest = private_ledger.refuse_repo_output(Path(args.csv), ROOT) if args.csv else None
    resources = _optional_export(args.resources, ledger, "resources.csv")
    economy = _optional_export(args.economy, ledger, "economy_state.csv")
    if resources is None:
        raise ValueError("resources.csv is not in the ledger directory. Pass --resources.")
    if economy is None:
        raise ValueError("economy_state.csv is not in the ledger directory. Pass --economy.")
    report = ledger_checks.reconcile(
        ledger,
        DATA,
        resources,
        economy,
        nation=args.nation,
        resource=args.resource,
        threshold=args.threshold,
        root=ROOT,
    )
    text = ledger_checks.format_reconcile(report)
    print(text)
    if dest is not None:
        ledger_checks.write_reconcile_csv(report, dest)
        print(f"Wrote {dest}")
    if report["failed"]:
        raise SystemExit(1)


def cmd_npc_state(args: argparse.Namespace) -> None:
    import json

    import season_clock

    import npc_ledger
    import private_ledger

    clock = season_clock.load_clock(DATA / "season_clock.json")
    cycle, season = _cycle_season(args, clock, season_required=True)
    ledger = _ledger_dir(args)
    dest = None
    if args.out:
        dest = private_ledger.refuse_repo_output(Path(args.out), ROOT)
    report = npc_ledger.build_npc_report(
        ledger,
        DATA,
        cycle,
        season or "Spring",
        resources=_optional_export(args.resources, ledger, "resources.csv"),
        tech=_optional_export(args.tech, ledger, "npc_tech.csv"),
        economy=_optional_export(args.economy, ledger, "economy_state.csv"),
        buildings=_optional_export(args.buildings, ledger, "buildings-current.csv"),
        wars=_optional_export(args.wars, ledger, "wars.csv"),
        nation=args.nation,
        all_nations=args.all_nations,
        root=ROOT,
    )
    if args.summary:
        payload = {
            "command": "npc state --summary",
            "cycle": report["cycle"],
            "season": report["season"],
            "year": report["year"],
            "npc_nations": report["summary"]["npc_nations"],
            "player_nations": report["summary"]["player_nations"],
            "unclassified": report["summary"]["unclassified"],
            "unclassified_nations": report["summary"]["unclassified_nations"],
            "classes": report["summary"]["classes"],
            "by_class": report["summary"]["by_class"],
            "with_activity": report["summary"]["with_activity"],
            "income_only_count": report["summary"]["income_only_count"],
            "income_only": report["summary"]["income_only"],
            "control_npc": report["summary"]["control_npc"],
            "control_player": report["summary"]["control_player"],
            "tier_fallback": report["summary"]["tier_fallback"],
            "player_nations_named": report["summary"]["player_nations_named"],
            "player_nations_unresolved": report["summary"]["player_nations_unresolved"],
            "unresolved": report["unresolved"],
        }
        text = json.dumps(payload, indent=2, ensure_ascii=False) if args.as_json else npc_ledger.format_npc_summary(report)
    else:
        text = json.dumps(report, indent=2, ensure_ascii=False) if args.as_json else npc_ledger.format_npc_state(report)
    _emit_report(text, dest)


def cmd_npc_subjects(args: argparse.Namespace) -> None:
    import json

    import npc_relations
    import npc_runner
    import private_ledger

    ledger = _ledger_dir(args)
    specials = _specials_dir(args, ledger)
    dest = private_ledger.refuse_repo_output(Path(args.out), ROOT) if args.out else None
    specs = (
        ("vassals", npc_relations.VASSAL_NAME),
        ("coalitions", npc_relations.COALITION_NAME),
        ("unions", npc_relations.UNION_NAME),
    )
    paths, missing = _collect_exports(args, ledger, specs)
    pinned = npc_runner._explicit_relation_sheets(ledger, ROOT, None)
    kind_for = {"vassals": "vassal", "unions": "union"}
    for attr, filename in specs:
        if paths[attr] is not None:
            continue
        kind = kind_for.get(attr)
        if kind is not None and kind in pinned:
            sheet = pinned[kind]
            if sheet.is_file():
                paths[attr] = sheet
                missing.remove(filename)
            continue
        found = npc_relations.locate_ledger_csv(filename, ledger, specials)
        if found is None:
            continue
        paths[attr] = found
        missing.remove(filename)
    report = npc_relations.build_subjects_report(
        ledger,
        DATA,
        ROOT,
        args.cycle,
        args.season,
        world=args.world,
        vassals=paths["vassals"],
        coalitions=paths["coalitions"],
        unions=paths["unions"],
        nation=args.nation,
        missing_files=missing,
        specials=specials,
    )
    text = json.dumps(report, indent=2, ensure_ascii=False) if args.as_json else npc_relations.format_subjects(report)
    _emit_report(text, dest)


def _specials_dir(args: argparse.Namespace, ledger: Path) -> Path:
    import npc_runner

    config_path = getattr(args, "config", None)
    if config_path:
        setting = npc_runner.configured_specials_ledger(ledger, Path(config_path))
    else:
        setting = npc_runner.configured_specials_ledger(ledger)
    return npc_runner.resolve_specials_ledger(getattr(args, "specials_ledger", None), ledger, ROOT, setting)


def cmd_npc_specials(args: argparse.Namespace) -> None:
    import json

    import npc_relations
    import npc_runner
    import private_ledger

    ledger = _ledger_dir(args)
    dest = private_ledger.refuse_repo_output(Path(args.out), ROOT) if args.out else None
    specials_dir = _specials_dir(args, ledger)
    explicit_personality = Path(args.personalities) if args.personalities else None
    if explicit_personality is not None:
        explicit_personality = _outside_file(str(explicit_personality))
    personality_path, personality_note = npc_relations.personality_file(explicit_personality, specials_dir, ledger)
    missing = [] if personality_path is not None else [npc_relations.PERSONALITY_NAME]
    specials_paths, specials_missing = _collect_exports(
        args,
        specials_dir,
        (
            ("growth", npc_relations.GROWTH_NAME),
            ("armies", npc_relations.ARMIES_NAME),
            ("tech", npc_relations.TECH_NAME),
        ),
    )
    missing.extend(specials_missing)
    traits_path = npc_runner.resolve_traits_path(
        getattr(args, "traits", None),
        specials_dir,
        ledger,
        ROOT,
        npc_runner.configured_traits_path(ledger),
    )
    if traits_path is None:
        missing.append(npc_relations.TRAITS_NAME)
    report = npc_relations.build_specials_report(
        ledger,
        DATA,
        ROOT,
        args.cycle,
        args.season,
        world=args.world,
        personalities=personality_path,
        growth=specials_paths["growth"],
        armies=specials_paths["armies"],
        tech=specials_paths["tech"],
        traits=traits_path,
        missing_files=missing,
        specials_ledger=str(specials_dir),
        personality_note=personality_note,
    )
    text = json.dumps(report, indent=2, ensure_ascii=False) if args.as_json else npc_relations.format_specials(report)
    _emit_report(text, dest)


def cmd_npc_aliases(args: argparse.Namespace) -> None:
    import npc_relations

    ledger = _ledger_dir(args)
    specials = _specials_dir(args, ledger)
    report = npc_relations.build_alias_check(ledger, DATA, ROOT, specials)
    print(npc_relations.format_alias_check(report))


def cmd_npc_run(args: argparse.Namespace) -> None:
    import npc_runner

    code = npc_runner.run_from_args(args, ROOT, DATA)
    if code:
        raise SystemExit(code)


def cmd_rolls(args: argparse.Namespace) -> None:
    import npc_runner

    npc_runner.rolls_from_args(args, ROOT)


def cmd_xp_check(args: argparse.Namespace) -> None:
    import json

    import season_clock

    import npc_ledger

    clock = season_clock.load_clock(DATA / "season_clock.json")
    cycle, season = _cycle_season(args, clock, season_required=False)
    if args.cycle is None:
        raise ValueError("xp check needs --cycle")
    report = npc_ledger.check_experience(
        _ledger_dir(args),
        DATA,
        _outside_file(args.ledger_csv),
        _outside_file(args.wars),
        cycle,
        season,
    )
    text = json.dumps(report, indent=2, ensure_ascii=False) if args.as_json else npc_ledger.format_xp(report)
    print(text)


def _extract_ledger(argv: list[str]) -> tuple[list[str], str | None]:
    """Allow --ledger before or after the subcommand."""
    cleaned: list[str] = []
    found = None
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--ledger":
            if index + 1 >= len(argv) or argv[index + 1].startswith("-"):
                raise ValueError("--ledger needs a directory outside the repo")
            if found is not None:
                raise ValueError("--ledger was given twice")
            found = argv[index + 1]
            index += 2
            continue
        if arg.startswith("--ledger="):
            if found is not None:
                raise ValueError("--ledger was given twice")
            found = arg.split("=", 1)[1]
            index += 1
            continue
        cleaned.append(arg)
        index += 1
    return cleaned, found


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="nb.py", description="Edit published map data safely.")
    parser.add_argument("--dry-run", action="store_true", help="Show diff only; do not write.")
    parser.add_argument(
        "--ledger",
        default=None,
        help="Private ledger directory outside this repository. Overrides NB_LEDGER_DIR. "
        "May be placed before or after the subcommand. Player stocks never go in the repo.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    claim = sub.add_parser("claim", help="Player claims on nations (data/claims.json).")
    claim_sub = claim.add_subparsers(dest="claim_cmd", required=True)
    assign = claim_sub.add_parser("assign", help="Assign a player to a nation id.")
    assign.add_argument("nation", help="Nation id (published map).")
    assign.add_argument("player", help="Full player name.")
    assign.add_argument("--short", help="Short label on the map (defaults to player).")
    assign.add_argument(
        "--legacy-string",
        action="store_true",
        help="Store claim as a plain string instead of {player, short}.",
    )
    assign.set_defaults(func=cmd_claim_assign)
    unassign = claim_sub.add_parser("unassign", help="Remove a nation claim.")
    unassign.add_argument("nation", help="Nation id.")
    unassign.set_defaults(func=cmd_claim_unassign)

    rename = sub.add_parser("rename", help="Province or settlement display names.")
    rename_sub = rename.add_subparsers(dest="rename_cmd", required=True)
    rp = rename_sub.add_parser("province", help="Set a row in data/province_names.csv.")
    rp.add_argument("province", help="Province id.")
    rp.add_argument("name", help="Display name.")
    rp.set_defaults(func=cmd_rename_province)
    rs = rename_sub.add_parser("settlement", help="Set data/settlement_name_overrides.csv.")
    rs.add_argument("sector_id", help="Sector id, e.g. 2201-A.")
    rs.add_argument("name", help="Settlement name.")
    rs.set_defaults(func=cmd_rename_settlement)

    sector = sub.add_parser("sector", help="Sector holders (data/sector_control.csv).")
    sector_sub = sector.add_subparsers(dest="sector_cmd", required=True)
    sector_set = sector_sub.add_parser(
        "set",
        help="Record who holds one or more sectors from a cycle onward.",
    )
    sector_set.add_argument(
        "rows",
        nargs="*",
        help="Sector, nation, and cycle, repeated. Example: 562-B 26 6 563-A 25 6.",
    )
    sector_set.add_argument(
        "--file",
        dest="package",
        help="CSV of sector,nation,cycle rows. A header row is optional.",
    )
    sector_set.set_defaults(func=cmd_sector_set)
    sector_warn = sector_sub.add_parser(
        "warn",
        help="List provinces whose sectors are all held by someone other than the official owner.",
    )
    sector_warn.add_argument(
        "--partial",
        action="store_true",
        help="Also list provinces whose sectors are split between holders. Prints only.",
    )
    sector_warn.set_defaults(func=cmd_sector_warn)

    transfer = sub.add_parser("transfer", help="Move provinces to another nation (world + slots + sectors).")
    transfer.add_argument("--from", dest="from_nation", required=True, help="Current owner nation id.")
    transfer.add_argument("--to", dest="to_nation", required=True, help="New owner nation id.")
    transfer.add_argument("--cycle", default="0", help="sector_control cycle column (default 0).")
    transfer.add_argument("provinces", nargs="+", help="Province ids to move.")
    transfer.set_defaults(func=cmd_transfer)

    limits = sub.add_parser("limits", help="Building slot checks (data/province_slots.json).")
    limits_sub = limits.add_subparsers(dest="limits_cmd", required=True)
    check = limits_sub.add_parser("check", help="Report built > max (exit 1 if any).")
    check.add_argument("--type", help="Only report this building type (e.g. Fort).")
    check.add_argument(
        "--default-max",
        type=int,
        default=None,
        help="When a province has no limits object, flag types above this count in built[].",
    )
    check.set_defaults(func=cmd_limits_check)

    flag = sub.add_parser("flag", help="Nation flags (data/flags.json and assets/flags).")
    flag_sub = flag.add_subparsers(dest="flag_cmd", required=True)
    flag_set = flag_sub.add_parser("set", help="Copy a PNG to assets/flags/<slug>.png and record it.")
    flag_set.add_argument("nation", help="Nation id (published map).")
    flag_set.add_argument("png", help="Path to a PNG file.")
    flag_set.set_defaults(func=cmd_flag_set)

    capital = sub.add_parser("capital", help="Capital place name shown on the map.")
    capital_sub = capital.add_subparsers(dest="capital_cmd", required=True)
    capital_set = capital_sub.add_parser(
        "set",
        help="Rename the capital in settlements.csv and the sector-A override.",
    )
    capital_set.add_argument("nation", help="Nation id (published map).")
    capital_set.add_argument("name", help="Capital place name.")
    capital_set.set_defaults(func=cmd_capital_set)
    capital_move = capital_sub.add_parser(
        "move",
        help="Move a nation's capital to a province it owns.",
    )
    capital_move.add_argument("nation", help="Nation id.")
    capital_move.add_argument("province", help="Province id the nation must already own.")
    capital_move.add_argument("--name", default=None, help="Capital place name, stored in settlement_name_overrides.csv.")
    capital_move.set_defaults(func=cmd_capital_move)

    export = sub.add_parser(
        "export",
        help="Zip files changed vs HEAD plus untracked data/ and assets/. Does not commit or push.",
    )
    export.add_argument(
        "--dry-run",
        action="store_true",
        dest="export_dry_run",
        help="Run the checks and print the manifest, but do not write the zip.",
    )
    export.add_argument(
        "--out",
        default=None,
        help="Directory for map-<stamp>.zip. Default: D:\\NewBeginnings\\sync\\out on Windows, else ./sync/out.",
    )
    export.set_defaults(func=cmd_export)

    check = sub.add_parser("check", help="Read-only checks.")
    check_sub = check.add_subparsers(dest="check_cmd", required=True)
    markers = check_sub.add_parser("markers", help="Report settlement markers on a border or off their polygon.")
    markers.add_argument("--min-px", type=float, default=2.0, help="Flag markers closer than N pixels to a border (default 2).")
    markers.set_defaults(func=cmd_check_markers)

    settlement = sub.add_parser("settlement", help="Move a settlement marker.")
    settlement_sub = settlement.add_subparsers(dest="settlement_cmd", required=True)
    move = settlement_sub.add_parser("move", help="Move one sector marker, or every marker with --all --auto.")
    move.add_argument("sector_id", nargs="?", help="Sector id, for example 878-B.")
    move.add_argument("--all", dest="all_markers", action="store_true", help="With --auto, place every settlement.")
    move.add_argument("--auto", action="store_true", help="Use the inland pole of the sector and province.")
    move.add_argument("--xy", nargs=2, type=float, metavar=("X", "Y"), help="Map-pixel coordinates.")
    move.set_defaults(func=cmd_settlement_move)

    religion = sub.add_parser("religion", help="Religion names for nations and provinces (data/religions.csv).")
    religion_sub = religion.add_subparsers(dest="religion_cmd", required=True)
    religion_set = religion_sub.add_parser("set", help="Set the religion for a nation or province id.")
    religion_set.add_argument("target", help="Nation or province id. Use nation:25 or province:878 when the number is both.")
    religion_set.add_argument("name", help="Religion name. Nobu chooses the real names.")
    religion_set.add_argument("--color", default=None, help="Optional hex colour, such as #2f6fbe. Omit to keep or leave blank.")
    religion_set.set_defaults(func=cmd_religion_set)

    from batch_ops import cmd_apply_batch

    batch = sub.add_parser(
        "apply-batch",
        help="Apply a season batch of transfers, wars, capital moves, religions, and renames.",
    )
    batch.add_argument("file", help="CSV or JSON batch file.")
    batch.add_argument(
        "--dry-run",
        action="store_true",
        dest="batch_dry_run",
        help="Print a JSON summary and do not write. Also accepted before the subcommand.",
    )
    batch.set_defaults(func=cmd_apply_batch)

    season = sub.add_parser(
        "season",
        help="Print the cycle, in-game year, and season for a Pacific time.",
    )
    season.add_argument(
        "when",
        nargs="?",
        default=None,
        help="YYYY-MM-DD or an ISO datetime. A date alone is local midnight. Default: now in America/Los_Angeles.",
    )
    season.add_argument("--json", action="store_true", dest="as_json", help="Print a JSON object.")
    season.set_defaults(func=cmd_season)

    counts = sub.add_parser(
        "counts",
        help="Compare history province counts with world.json. Prints differences only.",
    )
    counts.add_argument("--cycle", type=int, default=None, help="History cycle. Default: the latest snapshot.")
    counts.add_argument("--sheet", default=None, help="CSV of nation id or name, and a count, to compare as well.")
    counts.set_defaults(func=cmd_counts)

    changes = sub.add_parser("changes", help="Read the append-only map changelog.")
    changes.add_argument("--since", default=None, help="YYYY-MM-DD, or a commit recorded in the log.")
    changes.set_defaults(func=cmd_changes)

    builds_help = (
        "Build and recruit queue in the private ledger. "
        "Standard work finishes at the end of the same season it was ordered in. "
        "Heavy work finishes at the end of the next season. "
        "Opening follows the Winter that just ended. "
        "builds list and builds due recompute finishes from the class table."
    )
    builds = sub.add_parser("builds", help=builds_help, description=builds_help)
    builds_sub = builds.add_subparsers(dest="builds_cmd", required=True)
    builds_add = builds_sub.add_parser("add", help="Queue a build or recruit. Do not pass a finish season.")
    builds_add.add_argument("--nation", required=True, help="Nation id, short name, or the label you want stored.")
    builds_add.add_argument("--item", required=True, help="What is being built or recruited.")
    builds_add.add_argument("--location", required=True, help="Province or place.")
    builds_add.add_argument("--qty", type=int, default=1, help="How many. Default 1.")
    builds_add.add_argument("--note", default="", help="Order note.")
    builds_add.add_argument("--source", default="", help="Where the order came from.")
    builds_add.add_argument("--date", dest="on_date", default=None, help="When it was ordered. A date alone is local midnight.")
    builds_add.add_argument("--cycle", type=int, default=None, help="Order cycle, with --season. Not with --date.")
    builds_add.add_argument("--season", default=None, help="Order season, with --cycle. Opening is allowed.")
    builds_add.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Print the order and do not write it.")
    builds_add.add_argument(
        "--strict",
        action="store_true",
        help="Refuse the order when it overlaps a live booking for the same nation, province, and building.",
    )
    builds_add.set_defaults(func=cmd_builds_add)
    builds_due = builds_sub.add_parser(
        "due",
        help="Recompute finishes from the class table: due this season, still pending, and already passed.",
    )
    builds_due.add_argument("--date", dest="on_date", default=None, help="Report the season that contains this time. Default: now.")
    builds_due.add_argument("--season", default=None, help="A season name, or CYCLE/SEASON such as 6/Autumn. Not with --date.")
    builds_due.set_defaults(func=cmd_builds_due)
    builds_list = builds_sub.add_parser(
        "list",
        help="Every order, with finishes recomputed from the class table. Completed and cancelled stay listed.",
    )
    builds_list.add_argument("--nation", default=None, help="Only this nation.")
    builds_list.set_defaults(func=cmd_builds_list)
    builds_complete = builds_sub.add_parser("complete", help="Mark an open order completed. Appends a line.")
    builds_complete.add_argument("order_id", help="Order id, such as b-0001.")
    builds_complete.add_argument("--note", default="", help="Why it was marked.")
    builds_complete.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Print the mark and do not write it.")
    builds_complete.set_defaults(func=cmd_builds_mark, mark="complete")
    builds_cancel = builds_sub.add_parser("cancel", help="Mark an open order cancelled. Appends a line.")
    builds_cancel.add_argument("order_id", help="Order id, such as b-0001.")
    builds_cancel.add_argument("--note", default="", help="Why it was cancelled.")
    builds_cancel.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Print the mark and do not write it.")
    builds_cancel.set_defaults(func=cmd_builds_mark, mark="cancel")
    builds_disband = builds_sub.add_parser("disband", help="Mark an open order disbanded: the force was raised and stood down. Appends a line.")
    builds_disband.add_argument("order_id", help="Order id, such as b-0001.")
    builds_disband.add_argument("--note", default="", help="Why it was disbanded.")
    builds_disband.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Print the mark and do not write it.")
    builds_disband.set_defaults(func=cmd_builds_mark, mark="disband")
    builds_import = builds_sub.add_parser(
        "import-buildings",
        help="Append buildings-current.csv rows to the private queue. Identical rows are skipped. Impossible completions are flagged and left as written.",
    )
    builds_import.add_argument("file", help="buildings-current.csv. The path must be outside this repo.")
    builds_import.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Print the lines and do not write them.")
    builds_import.add_argument("--only-status", default=None, help="Import only rows whose status starts with this word, usually building.")
    builds_import.add_argument("--nation", default=None, help="Only this nation. A name or an id.")
    builds_import.add_argument(
        "--supersede-lump",
        default=None,
        help="Append cancel lines for open queue entries whose id starts with this prefix or whose source is this tag. Old lines stay.",
    )
    builds_import.add_argument(
        "--strict",
        action="store_true",
        help="Refuse the import when a row overlaps a live booking for the same nation, province, and building.",
    )
    builds_import.set_defaults(func=cmd_builds_import)
    builds_validate = builds_sub.add_parser(
        "validate",
        help="Report buildings in a province the builder does not own, and completions the season rule cannot allow.",
    )
    builds_validate.add_argument("--buildings", default=None, help="buildings-current.csv outside the repo. Default: that file in the ledger directory.")
    builds_validate.add_argument("--world", default=None, help="world.json, or a directory with world.json and history/. Default: data/ in this repo.")
    builds_validate.add_argument("--out", default=None, help="Also write the report here. The path must be outside the repo.")
    builds_validate.set_defaults(func=cmd_builds_validate)
    builds_check = builds_sub.add_parser(
        "check",
        help="Flag the same nation, province, and building booked twice, including name variants.",
    )
    builds_check.add_argument("--buildings", default=None, help="buildings-current.csv outside the repo. Default: that file in the ledger directory.")
    builds_check.set_defaults(func=cmd_builds_check)

    ledger = sub.add_parser(
        "ledger",
        help="Append-only resource ledger in the private directory. Corrections are new lines.",
    )
    ledger_sub = ledger.add_subparsers(dest="ledger_cmd", required=True)
    ledger_add = ledger_sub.add_parser("add", help="Append one income, spend, loss, capture, trade, adjustment, or opening.")
    ledger_add.add_argument("--kind", required=True, choices=["opening", "income", "spend", "loss", "capture", "trade", "adjustment", "war", "annexation"])
    ledger_add.add_argument("--nation", required=True)
    ledger_add.add_argument("--resource", required=True, help="gold, food, timber, iron, research, or another name.")
    ledger_add.add_argument("--amount", required=True, help="Whole number. Spend and loss are magnitudes. Trade and adjustment are signed.")
    ledger_add.add_argument("--reason", default="", help="Why the line exists.")
    ledger_add.add_argument("--source", default="", help="Sheet row, order id, or message.")
    ledger_add.add_argument("--date", dest="on_date", default=None, help="When it happened. A date alone is local midnight.")
    ledger_add.add_argument("--cycle", type=int, default=None)
    ledger_add.add_argument("--season", default=None)
    ledger_add.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Print the line and do not write it.")
    ledger_add.set_defaults(func=cmd_ledger_add)
    ledger_balance = ledger_sub.add_parser("balance", help="Opening plus later deltas through a season.")
    ledger_balance.add_argument("--nation", default=None)
    ledger_balance.add_argument("--at", default=None, help="CYCLE/SEASON, such as 6/Autumn. Through the end of that season.")
    ledger_balance.add_argument("--date", dest="on_date", default=None, help="Season that contains this time. Not with --at.")
    ledger_balance.set_defaults(func=cmd_ledger_balance)
    ledger_history = ledger_sub.add_parser("history", help="Every ledger line for one nation, oldest first.")
    ledger_history.add_argument("--nation", required=True)
    ledger_history.set_defaults(func=cmd_ledger_history)
    ledger_import = ledger_sub.add_parser("import-opening", help="Seed opening balances from a CSV export. Refuses a second opening.")
    ledger_import.add_argument("file", help="CSV with a nation column and resource columns, or nation, resource, amount.")
    ledger_import.add_argument("--date", dest="on_date", default=None)
    ledger_import.add_argument("--cycle", type=int, default=None)
    ledger_import.add_argument("--season", default=None)
    ledger_import.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Print the opening lines and do not write them.")
    ledger_import.set_defaults(func=cmd_ledger_import)

    state = sub.add_parser("state", help="Generated state of play from the ledger, the queue, history, and the clock.")
    state.add_argument("--nation", default=None)
    state.add_argument("--out", default=None, help="Also write the report here. The path must be outside the repo.")
    state.add_argument("--date", dest="on_date", default=None, help="As-of time. Default: now.")
    state.set_defaults(func=cmd_state)

    settle = sub.add_parser(
        "settle-check",
        help="Compare ledger balances through Winter with a sheet export. Prints mismatches only.",
    )
    settle.add_argument("--sheet", required=True, help="CSV export of the sheet's per-nation figures.")
    settle.add_argument("--cycle", type=int, default=None, help="Cycle whose Winter is the settlement. Default: the cycle of --date or now.")
    settle.add_argument("--date", dest="on_date", default=None, help="Use the cycle that contains this time. Not with --cycle.")
    settle.set_defaults(func=cmd_settle_check)

    npc_help = (
        "NPC stocks, subjects, the special-NPC checklist, and the turn runner. "
        "An NPC with no spend, research, or builds this cycle is still listed. "
        "npc run wraps scripts that live outside this repo. Its config stays in the ledger directory."
    )
    npc = sub.add_parser("npc", help=npc_help, description=npc_help)
    npc_sub = npc.add_subparsers(dest="npc_cmd", required=True)
    npc_state = npc_sub.add_parser(
        "state",
        help="State of play for NPC nations. Stocks prefer the Resources export. economy_state stocks are marked STALE source.",
    )
    npc_state.add_argument("--nation", default=None, help="One nation, by name or id. Other tiers are included when named.")
    npc_state.add_argument("--all", dest="all_nations", action="store_true", help="Include nations whose tier is not NPC.")
    npc_state.add_argument("--resources", default=None, help="Resources tab CSV. Outside the repo. Default: resources.csv in the ledger directory.")
    npc_state.add_argument("--tech", default=None, help="Tech tab or npc_tech.csv. Outside the repo. Default: npc_tech.csv in the ledger directory.")
    npc_state.add_argument("--economy", default=None, help="economy_state.csv. Outside the repo. Default: economy_state.csv in the ledger directory.")
    npc_state.add_argument("--buildings", default=None, help="buildings-current.csv. Outside the repo. Default: buildings-current.csv in the ledger directory.")
    npc_state.add_argument("--wars", default=None, help="Wars tab CSV. Outside the repo. Default: wars.csv in the ledger directory.")
    npc_state.add_argument("--cycle", type=int, default=None, help="Report this cycle. Pass --season too. Default: now.")
    npc_state.add_argument("--season", default=None, help="Report this season, with --cycle.")
    npc_state.add_argument(
        "--summary",
        action="store_true",
        help="Totals for every nation in nation_id_map.csv and economy_state.csv, plus NPC nations with income and no spend, research, or builds this cycle.",
    )
    npc_state.add_argument("--out", default=None, help="Also write the report here. The path must be outside the repo.")
    npc_state.add_argument("--json", action="store_true", dest="as_json", help="Print a JSON object.")
    npc_state.set_defaults(func=cmd_npc_state)
    npc_reconcile = npc_sub.add_parser(
        "reconcile",
        help="Diff the Resources export against economy_state.csv. Exit 1 when a delta exceeds the threshold.",
    )
    npc_reconcile.add_argument("--nation", default=None, help="Only this nation. A name or an id. Player nations are skipped.")
    npc_reconcile.add_argument("--resource", default=None, help="gold, food, timber, or iron. Default: those four.")
    npc_reconcile.add_argument("--threshold", type=int, default=0, help="Exit 1 when a delta is larger than this. Default 0.")
    npc_reconcile.add_argument("--resources", default=None, help="Resources export. Outside the repo. Default: resources.csv in the ledger directory.")
    npc_reconcile.add_argument("--economy", default=None, help="economy_state.csv. Outside the repo. Default: that file in the ledger directory.")
    npc_reconcile.add_argument("--csv", default=None, help="Write the exception rows here. The path must be outside the repo.")
    npc_reconcile.set_defaults(func=cmd_npc_reconcile)
    npc_subjects = npc_sub.add_parser(
        "subjects",
        help="Vassal loyalty, unions, and coalitions for one cycle. --nation shows both sides.",
    )
    npc_subjects.add_argument("--nation", default=None, help="One nation, by name or id. Shows it as overlord and as subject.")
    npc_subjects.add_argument("--cycle", type=int, required=True, help="Cycle to judge loyalty rolls, union timers, and lockouts.")
    npc_subjects.add_argument("--season", default=None, help="Optional season, recorded on the report.")
    npc_subjects.add_argument(
        "--vassals",
        default=None,
        help="vassal_loyalty.csv. Outside the repo. Default: that file in the main ledger, then the specials ledger.",
    )
    npc_subjects.add_argument(
        "--coalitions",
        default=None,
        help="coalitions.csv. Outside the repo. Default: that file in the main ledger, then the specials ledger.",
    )
    npc_subjects.add_argument(
        "--unions",
        default=None,
        help="unions.csv. Outside the repo. Default: that file in the main ledger, then the specials ledger.",
    )
    npc_subjects.add_argument(
        "--specials-ledger",
        default=None,
        help="Directory tried after the main ledger for vassal_loyalty.csv, unions.csv, and coalitions.csv. "
        "Overrides NB_SPECIALS_LEDGER_DIR, then specials_ledger_dir in npc_runner.json, then the ledger directory.",
    )
    npc_subjects.add_argument("--world", default=None, help="world.json, or a directory with world.json and history/. Default: this repo's data/.")
    npc_subjects.add_argument("--out", default=None, help="Also write the report here. The path must be outside the repo.")
    npc_subjects.add_argument("--json", action="store_true", dest="as_json", help="Print a JSON object.")
    npc_subjects.set_defaults(func=cmd_npc_subjects)
    npc_specials = npc_sub.add_parser(
        "specials-due",
        help="GM-only checklist for expansionist, colonizer, and underdog NPCs. Prints to stdout.",
    )
    npc_specials.add_argument("--cycle", type=int, required=True, help="Cycle whose growth pass, if any, is already logged.")
    npc_specials.add_argument("--season", default=None, help="Optional season, recorded on the report. The check is the cycle.")
    npc_specials.add_argument(
        "--personality",
        dest="personalities",
        default=None,
        help="npc_personality.csv. Outside the repo. Default: that file in the specials ledger, then the main ledger. Keep it in exactly one folder.",
    )
    npc_specials.add_argument("--growth", default=None, help="specials_growth.csv. Outside the repo. Default: that file in the specials ledger.")
    npc_specials.add_argument("--armies", default=None, help="starting_armies.csv. Outside the repo. Default: that file in the specials ledger.")
    npc_specials.add_argument("--tech", default=None, help="npc_tech.csv. Outside the repo. Default: that file in the specials ledger.")
    npc_specials.add_argument(
        "--traits",
        default=None,
        help="special-npc-traits-GM-ONLY.md. Outside the repo. "
        "Lookup is this flag, then NB_SPECIALS_TRAITS_PATH, then specials_traits_path in npc_runner.json, "
        "then that file in the specials ledger, then the main ledger.",
    )
    npc_specials.add_argument(
        "--specials-ledger",
        default=None,
        help="Directory for specials_growth.csv, traits, starting_armies.csv, and npc_tech.csv. "
        "Overrides NB_SPECIALS_LEDGER_DIR, then specials_ledger_dir in npc_runner.json, then the ledger directory.",
    )
    npc_specials.add_argument("--world", default=None, help="world.json, or a directory with world.json and history/. Default: this repo's data/.")
    npc_specials.add_argument("--out", default=None, help="Also write the report here. The path must be outside the repo.")
    npc_specials.add_argument("--json", action="store_true", dest="as_json", help="Print a JSON object.")
    npc_specials.set_defaults(func=cmd_npc_specials)
    npc_aliases = npc_sub.add_parser(
        "aliases",
        help="Report nation_id_map rows with no starting army name, and starting_armies names with no nation. Exit 0.",
    )
    npc_aliases.add_argument(
        "--check",
        action="store_true",
        required=True,
        help="List those gaps so name_aliases.csv can be filled. Writes nothing. Exit 0.",
    )
    npc_aliases.add_argument(
        "--specials-ledger",
        default=None,
        help="Directory that holds starting_armies.csv. Same lookup as npc specials-due.",
    )
    npc_aliases.set_defaults(func=cmd_npc_aliases)
    npc_run = npc_sub.add_parser(
        "run",
        help="Run one NPC sitting from npc_runner.json in the ledger directory. Checkpoints live in that directory.",
    )
    npc_run.add_argument("--mode", default=None, help="season or settlement. Stage order comes from the config.")
    npc_run.add_argument("--cycle", type=int, default=None, help="Cycle passed to every stage as {cycle}.")
    npc_run.add_argument("--season", default=None, help="Season passed to every stage as {season}.")
    npc_run.add_argument("--config", default=None, help="Runner config JSON outside the repo. Default: npc_runner.json in the ledger directory.")
    npc_run.add_argument(
        "--specials-ledger",
        default=None,
        help="Directory the closing specials-due gate reads for growth, armies, and tech. "
        "Overrides NB_SPECIALS_LEDGER_DIR, then specials_ledger_dir in the config, then the ledger directory. "
        "The traits file falls back to this directory, then the main ledger. "
        "Class waivers read vassal_loyalty.csv and unions.csv from the main ledger, then this directory.",
    )
    npc_run.add_argument(
        "--traits",
        default=None,
        help="Traits file for the closing specials gate. Same lookup as npc specials-due: "
        "this flag, NB_SPECIALS_TRAITS_PATH, specials_traits_path, the specials ledger, then the main ledger.",
    )
    npc_run.add_argument("--resume", default=None, metavar="RUN_ID", help="Continue a run. Skips stages whose output fingerprints still match.")
    npc_run.add_argument("--confirm", default=None, metavar="STAGE", help="With --resume, mark a waiting manual stage done, or confirm gates.")
    npc_run.add_argument("--rollback", default=None, metavar="RUN_ID", help="Restore a stage snapshot. rolls.jsonl is never restored.")
    npc_run.add_argument("--stage", default=None, help="Stage name for --rollback.")
    npc_run.add_argument("--status", default=None, metavar="RUN_ID", help="Short progress for one run.")
    npc_run.add_argument("--list", action="store_true", dest="list_runs", help="List runs in the ledger directory.")
    npc_run.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Run each stage's dry-run or read-only command. Write nothing to the ledger except the run directory.")
    npc_run.set_defaults(func=cmd_npc_run)

    rolls_help = (
        "Counter seeds live in rolls.jsonl. Next is one past the highest 10-digit seed, or the floor when that is higher. "
        "Roller lines from resolve.py and npc_cycle.py are ignored."
    )
    rolls = sub.add_parser("rolls", help=rolls_help, description=rolls_help)
    rolls_sub = rolls.add_subparsers(dest="rolls_cmd", required=True)

    def _rolls_file(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--rolls",
            default=None,
            help="rolls.jsonl outside the repo. Else NB_ROLLS_LOG, else rolls_log in npc_runner.json, else rolls.jsonl in the ledger directory.",
        )
        parser.add_argument("--init", action="store_true", dest="init_log", help="Create the rolls log if it is missing. Does not change an existing log.")

    rolls_next = rolls_sub.add_parser("next", help="Print the next counter seed or seeds. Writes nothing.")
    rolls_next.add_argument("--n", type=int, default=1, help="How many seeds to print. Default 1.")
    _rolls_file(rolls_next)
    rolls_next.set_defaults(func=cmd_rolls)
    rolls_floor = rolls_sub.add_parser("floor", help="Show or raise the floor for draws that were not written to the log. The floor file sits beside the log.")
    rolls_floor.add_argument("--set", dest="set_floor", type=int, default=None, help="Set the floor. Refuses a lower value.")
    _rolls_file(rolls_floor)
    rolls_floor.set_defaults(func=cmd_rolls)
    rolls_append = rolls_sub.add_parser("append", help="Append one typed roll line. Refuses a seed already in the log or below next.")
    rolls_append.add_argument("--type", dest="kind", default=None, help="Roll type, such as scout.")
    rolls_append.add_argument("--cycle", type=int, default=None)
    rolls_append.add_argument("--nation", default=None)
    rolls_append.add_argument("--target", default=None)
    rolls_append.add_argument("--basis", type=int, default=None)
    rolls_append.add_argument("--parts", default=None, help="JSON object of roll parts.")
    rolls_append.add_argument("--seed", type=int, default=None)
    rolls_append.add_argument("--roll", type=int, default=None)
    rolls_append.add_argument("--outcome", default=None)
    rolls_append.add_argument("--from-json", dest="from_json", default=None, help="Append one raw JSON object instead of the fields above.")
    _rolls_file(rolls_append)
    rolls_append.set_defaults(func=cmd_rolls)
    rolls_roll = rolls_sub.add_parser("roll", help="Draw the next seed, roll 1-100 under the basis, and append the line.")
    rolls_roll.add_argument("--type", dest="kind", default=None)
    rolls_roll.add_argument("--cycle", type=int, default=None)
    rolls_roll.add_argument("--nation", default=None)
    rolls_roll.add_argument("--target", default=None)
    rolls_roll.add_argument("--basis", type=int, default=None)
    rolls_roll.add_argument("--parts", default=None, help="JSON object of roll parts.")
    _rolls_file(rolls_roll)
    rolls_roll.set_defaults(func=cmd_rolls)

    xp_help = (
        "Experience Ledger checks. Confirms a cycle entry exists. Does not compute XP amounts. "
        "The war sheet has no fought, won, or decisive columns."
    )
    xp = sub.add_parser("xp", help=xp_help, description=xp_help)
    xp_sub = xp.add_subparsers(dest="xp_cmd", required=True)
    xp_check = xp_sub.add_parser("check", help="List nations owed a battle-XP entry, and training gaps.")
    xp_check.add_argument("--ledger-csv", required=True, help="Experience Ledger CSV. The path must be outside this repo.")
    xp_check.add_argument("--wars", required=True, help="Wars tab CSV. The path must be outside this repo.")
    xp_check.add_argument("--cycle", type=int, required=True, help="Cycle to check.")
    xp_check.add_argument("--season", default=None, help="Optional season, recorded on the report. The check is the whole cycle.")
    xp_check.add_argument("--json", action="store_true", dest="as_json", help="Print a JSON object.")
    xp_check.set_defaults(func=cmd_xp_check)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    raw = list(sys.argv[1:] if argv is None else argv)
    try:
        cleaned, ledger = _extract_ledger(raw)
        args = parser.parse_args(cleaned)
        if ledger is not None:
            args.ledger = ledger
        args.func(args)
    except ValueError as err:
        eprint(err)
        raise SystemExit(2) from err


if __name__ == "__main__":
    main()
