"""Read and check the append-only map changelog."""

from __future__ import annotations

import json
from pathlib import Path

LOG_NAME = "map_changelog.jsonl"
WATCHED_PREFIXES = ("data/", "js/", "assets/")


def log_path(data_dir: Path) -> Path:
    return data_dir / LOG_NAME


def watched(path: str) -> bool:
    rel = path.replace("\\", "/").lstrip("./")
    if rel == f"data/{LOG_NAME}":
        return True
    return rel.startswith(WATCHED_PREFIXES) or "/history/" in f"/{rel}"


def split_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip()]


def read_entries(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    entries = []
    for index, line in enumerate(split_lines(path.read_text(encoding="utf-8")), start=1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError as err:
            raise ValueError(f"{LOG_NAME}:{index} is not JSON") from err
        if not isinstance(row, dict):
            raise ValueError(f"{LOG_NAME}:{index} must be an object")
        entries.append(row)
    return entries


def entry_error(row: dict, where: str) -> str | None:
    if not isinstance(row, dict):
        return f"{where} must be an object"
    if not str(row.get("date") or "").strip():
        return f"{where} needs a date"
    if not str(row.get("summary") or "").strip():
        return f"{where} needs a summary"
    files = row.get("files")
    if not isinstance(files, list) or any(not isinstance(item, str) for item in files):
        return f"{where} files must be a list of paths"
    corrects = row.get("corrects")
    if corrects not in (None, "", "commit"):
        return f'{where} corrects must be "commit" when set'
    if corrects == "commit" and not str(row.get("commit") or "").strip():
        return f"{where} commit correction needs a commit"
    return None


def commit_fills(entries: list[dict]) -> dict[int, str]:
    """A later correction line can supply the commit an earlier line left blank.

    The log is append-only, so the original line stays as it was written.
    ``{"corrects": "commit", "pr": N, "commit": "<sha>"}`` fills the first
    blank commit for that pull request. Display and ``--since`` use the fill.
    """
    pending: dict[object, int] = {}
    filled: dict[int, str] = {}
    for index, row in enumerate(entries):
        pr = row.get("pr")
        if pr in (None, ""):
            continue
        if str(row.get("corrects") or "") == "commit":
            target = pending.get(pr)
            commit = str(row.get("commit") or "")
            if target is not None and commit and target not in filled:
                filled[target] = commit
            continue
        if not str(row.get("commit") or ""):
            pending.setdefault(pr, index)
    return filled


def _commit_match(commit: str, needle: str) -> bool:
    if not commit:
        return False
    return commit == needle or commit.startswith(needle) or needle.startswith(commit)


def append_errors(base_text: str, head_text: str) -> list[str]:
    """Existing lines must stay byte-for-byte. New lines may only be added at the end."""
    base_lines = split_lines(base_text)
    head_lines = split_lines(head_text)
    errors = []
    if head_lines[: len(base_lines)] != base_lines:
        errors.append(f"{LOG_NAME} edited or removed an existing line. The log is append-only.")
        return errors
    for offset, line in enumerate(head_lines[len(base_lines):], start=len(base_lines) + 1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            errors.append(f"{LOG_NAME}:{offset} is not JSON")
            continue
        problem = entry_error(row, f"{LOG_NAME}:{offset}")
        if problem:
            errors.append(problem)
    return errors


def filter_entries(entries: list[dict], since: str | None, commit_dates: dict[str, str] | None = None) -> list[dict]:
    if not since:
        return entries
    token = since.strip()
    if len(token) == 10 and token[4] == "-" and token[7] == "-":
        return [row for row in entries if str(row.get("date") or "") >= token]
    needle = token.lower()
    fills = commit_fills(entries)
    start = None
    for index, row in enumerate(entries):
        candidates = [str(row.get("commit") or "").lower()]
        if index in fills:
            candidates.append(fills[index].lower())
        if any(_commit_match(commit, needle) for commit in candidates):
            start = index
            break
    if start is not None:
        return entries[start:]
    dates = commit_dates or {}
    day = dates.get(needle) or dates.get(token)
    if day:
        return [row for row in entries if str(row.get("date") or "") >= day]
    raise ValueError(f"changes: {since} is not a changelog commit or a YYYY-MM-DD date")


def format_entries(entries: list[dict]) -> str:
    if not entries:
        return "None."
    fills = commit_fills(entries)
    lines = []
    for index, row in enumerate(entries):
        pr = row.get("pr")
        pr_text = "" if pr in (None, "") else f"#{pr}"
        own = str(row.get("commit") or "")
        commit = own or fills.get(index, "")
        short = commit[:7] if commit else ""
        if str(row.get("corrects") or "") == "commit":
            tail = "commit correction"
        else:
            files = row.get("files") or []
            tail = f"{len(files)} files"
        lines.append(f"{row.get('date')}\t{pr_text}\t{short}\t{row.get('summary')}\t{tail}")
    return "\n".join(lines)
