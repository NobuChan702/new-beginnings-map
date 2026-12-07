"""Guards for data/sector_control.csv.

The shape builder must not reset a sheet that already records holders.
A public fogged build must not publish who is advancing through land the
player has not explored.
"""

from __future__ import annotations

import csv
from pathlib import Path


def refuse_control_reset(path: Path) -> None:
    """Stop build_sectors.py from replacing an existing control sheet.

    The builder's own write sets every sector back to the province owner at
    cycle 0. That erases a front. Fail before any file is opened for write.
    """
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.strip()]
    if len(rows) <= 1:
        return
    raise SystemExit(
        "refusing to rewrite data/sector_control.csv: "
        f"it already has {len(rows) - 1} rows. "
        "Rebuilding sector shapes would reset every holder to cycle 0 and erase the front. "
        "Record a holder with: python3 tools/nb.py sector set SECTOR NATION CYCLE"
    )


def concealed_ids(snapshots) -> set[int]:
    """Provinces still concealed at the end of the published history."""
    revealed: set[int] = set()
    concealed: set[int] = set()
    for snap in snapshots or []:
        if not isinstance(snap, dict):
            continue
        reveals = snap.get("reveals") or {}
        for pid in reveals.get("provinces") or []:
            if isinstance(pid, bool) or not isinstance(pid, int):
                continue
            revealed.add(pid)
            concealed.discard(pid)
        fog = snap.get("fog") or {}
        listed = fog.get("provinces") if isinstance(fog, dict) else None
        if listed is None:
            listed = snap.get("conceal") or []
        for pid in listed or []:
            if isinstance(pid, bool) or not isinstance(pid, int):
                continue
            if pid in revealed:
                continue
            concealed.add(pid)
    return concealed


def hidden_front_reason(sector_id: str, controller: str, state: str, concealed: set[int], public_owner: str) -> str | None:
    """Why this row must not be published, or None when it is safe.

    ``controller`` and ``public_owner`` are nation-id strings. Empty means unclaimed.
    ``state`` is the province fog state. Explored land may name a holder.
    """
    fog = state or "explored"
    holder = controller or ""
    if fog == "hidden":
        return f"{sector_id} is on a hidden province"
    if fog in ("sighted", "charted") and holder != "":
        return f"{sector_id} names holder {holder} on a {fog} province. That leaks a front through the fog."
    try:
        pid = int(str(sector_id).split("-", 1)[0])
    except (TypeError, ValueError):
        return None
    if pid in concealed and holder != (public_owner or ""):
        shown = holder or "unclaimed"
        return (
            f"{sector_id} names holder {shown} while province {pid} is still concealed. "
            "That leaks a front through the fog."
        )
    return None


def filter_public_rows(rows: list[list[str]], state_of) -> list[list[str]]:
    """Rows safe to publish.

    Hidden provinces are omitted. Sighted and charted provinces keep one blank
    holder at cycle 0, so the sheet does not name who is advancing. Explored
    provinces keep every row.
    """
    kept: list[list[str]] = []
    limited: set[str] = set()
    for row in rows:
        if not row or not str(row[0]).strip():
            continue
        sid = str(row[0]).strip()
        controller = str(row[1]).strip() if len(row) > 1 else ""
        cycle = str(row[2]).strip() if len(row) > 2 else "0"
        try:
            pid = int(sid.split("-", 1)[0])
        except (TypeError, ValueError):
            continue
        state = state_of(pid) or "hidden"
        if state == "hidden":
            continue
        if state in ("sighted", "charted"):
            if sid in limited:
                continue
            limited.add(sid)
            kept.append([sid, "", "0"])
            continue
        kept.append([sid, controller, cycle])
    return kept


def _norm_rows(rows: list[list[str]]) -> list[list[str]]:
    out = []
    for row in rows:
        if not row or not str(row[0]).strip():
            continue
        out.append(
            [
                str(row[0]).strip(),
                str(row[1]).strip() if len(row) > 1 else "",
                str(row[2]).strip() if len(row) > 2 else "0",
            ]
        )
    return out


def write_public_control(path: Path, state_of) -> int:
    """Rewrite ``path`` for a public fogged build. Returns how many rows changed."""
    if not path.is_file():
        return 0
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    if not rows:
        return 0
    header = rows[0]
    if header != ["sector_id", "controller", "cycle"]:
        raise SystemExit("sector_control.csv: header must be sector_id,controller,cycle")
    original = _norm_rows(rows[1:])
    filtered = filter_public_rows(rows[1:], state_of)
    if original == filtered:
        return 0
    before = {}
    for row in original:
        before[tuple(row)] = before.get(tuple(row), 0) + 1
    after = {}
    for row in filtered:
        after[tuple(row)] = after.get(tuple(row), 0) + 1
    changed = 0
    for key, count in before.items():
        changed += max(0, count - after.get(key, 0))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(filtered)
    return changed
