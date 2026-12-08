"""Private ledger directory.

The public repo holds rules and commands. Player stocks, build queues, and
balances live in a directory outside the working tree.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

ENV = "NB_LEDGER_DIR"
BUILDS_NAME = "builds.jsonl"
LEDGER_NAME = "ledger.jsonl"


def resolve_ledger_dir(explicit: str | None, root: Path) -> Path:
    """Return the private directory. Refuse anything inside ``root``."""
    raw = explicit if explicit not in (None, "") else os.environ.get(ENV)
    if raw is None or str(raw).strip() == "":
        raise ValueError(
            f"set --ledger DIR or {ENV} to a directory outside this repo. "
            "Player stocks, build queues, and balances are not committed."
        )
    resolved = Path(str(raw)).expanduser().resolve()
    root_r = Path(root).resolve()
    if resolved == root_r or root_r in resolved.parents:
        raise ValueError(
            f"refusing ledger path {resolved}: it is inside the repo working tree {root_r}. "
            "Player stocks, queues, and balances stay in a directory outside the clone."
        )
    if resolved.exists() and not resolved.is_dir():
        raise ValueError(f"ledger path {resolved} is not a directory")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def refuse_repo_input(path: Path, root: Path) -> Path:
    """A game export is private. Refuse a path that resolves inside the repo."""
    resolved = Path(path).expanduser().resolve()
    root_r = Path(root).resolve()
    if resolved == root_r or root_r in resolved.parents:
        raise ValueError(
            f"refusing input path {resolved}: it is inside the repo working tree {root_r}. "
            "Game exports stay outside the clone."
        )
    if not resolved.is_file():
        raise ValueError(f"input file not found: {resolved}")
    return resolved


def refuse_repo_output(path: Path, root: Path) -> Path:
    """Generated state of play is player data. It cannot be written inside the repo."""
    resolved = Path(path).expanduser().resolve()
    root_r = Path(root).resolve()
    if resolved == root_r or root_r in resolved.parents:
        raise ValueError(
            f"refusing output path {resolved}: it is inside the repo working tree {root_r}. "
            "Generated state of play is player data and stays outside the clone."
        )
    return resolved


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            row = json.loads(stripped)
        except json.JSONDecodeError as err:
            raise ValueError(f"{path.name}:{index} is not JSON") from err
        if not isinstance(row, dict):
            raise ValueError(f"{path.name}:{index} must be an object")
        rows.append(row)
    return rows


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)


def next_id(rows: list[dict], prefix: str) -> str:
    best = 0
    head = prefix + "-"
    for row in rows:
        ident = str(row.get("id") or "")
        tail = ident[len(head):] if ident.startswith(head) else ""
        if tail.isdigit():
            best = max(best, int(tail))
    return f"{prefix}-{best + 1:04d}"


def norm_label(text: str) -> str:
    return " ".join(str(text).strip().casefold().split())


def nation_index(world: dict | None) -> dict:
    by_id: dict[str, dict] = {}
    labels: dict[str, list[str]] = {}
    for nation in (world or {}).get("nations") or []:
        if not isinstance(nation, dict) or isinstance(nation.get("id"), bool) or not isinstance(nation.get("id"), int):
            continue
        nid = str(nation["id"])
        by_id[nid] = nation
        for key in (nid, nation.get("short_name"), nation.get("name")):
            if not key:
                continue
            token = norm_label(str(key))
            bucket = labels.setdefault(token, [])
            if nid not in bucket:
                bucket.append(nid)
    return {"by_id": by_id, "labels": labels}


def canon_nation(token: str, index: dict | None) -> tuple[str, str]:
    """Return ``(key, display)``.

    A unique published id, short name, or full name uses that nation id as the
    key. Any other text keeps its own spelling, so fixture nations stay fake.
    """
    text = str(token).strip()
    if not text:
        raise ValueError("nation is empty")
    if not index:
        return text.casefold(), text
    hits = index["labels"].get(norm_label(text), [])
    if len(hits) == 1:
        nid = hits[0]
        nation = index["by_id"][nid]
        display = str(nation.get("short_name") or nation.get("name") or nid)
        return nid, display
    return text.casefold(), text


def load_world(data_dir: Path) -> dict:
    path = data_dir / "world.json"
    if not path.is_file():
        return {"nations": [], "provinces": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("world.json must be an object")
    return data
