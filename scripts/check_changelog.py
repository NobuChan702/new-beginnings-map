#!/usr/bin/env python3
"""Fail a pull request that changes the map without appending a changelog line.

data/, js/, assets/, and history files are watched. Existing changelog lines
must stay byte-for-byte. New lines may only be added at the end.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import map_log  # noqa: E402


def git_text(rev: str, rel: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{rev}:{rel}"],
        capture_output=True,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.decode("utf-8")


def changed_paths(base: str) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--name-only", base, "HEAD"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise SystemExit(proc.stderr.strip() or f"git diff {base} HEAD failed")
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def check(base: str) -> list[str]:
    rel = f"data/{map_log.LOG_NAME}"
    base_text = git_text(base, rel)
    head_path = ROOT / rel
    head_text = head_path.read_text(encoding="utf-8") if head_path.is_file() else ""
    errors = map_log.append_errors(base_text, head_text)
    added = len(map_log.split_lines(head_text)) - len(map_log.split_lines(base_text))
    substantive = [path for path in changed_paths(base) if map_log.watched(path) and path != rel]
    if substantive and added < 1:
        shown = ", ".join(substantive[:12])
        extra = "" if len(substantive) <= 12 else f" and {len(substantive) - 12} more"
        errors.append(
            f"changed {shown}{extra} without appending a line to {rel}"
        )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the append-only map changelog.")
    parser.add_argument("--base", default="origin/main", help="Git revision the pull request merges into.")
    args = parser.parse_args(argv)
    errors = check(args.base)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("changelog ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
