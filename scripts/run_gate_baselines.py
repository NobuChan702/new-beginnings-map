#!/usr/bin/env python3
"""Run the political-fill and road-ends gates with the known baselines.

The workflow passes the same names this file lists. A new failure, a renamed
case, or a baseline that starts passing all exit non-zero. The political-fill
file also checks that each nation's displayed province count matches the
history fold used for borders, not the static list in world.json.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXPECT_FAIL = (
    "known baseline: province 2118 flat board expects a recolor plate",
    "known baseline: province 2118 is plated on every cycle",
)
EXPECT_ROADS = (
    "road-281-3",
    "road-281-4",
    "road-281-6",
    "road-23-69",
)

_TAP = re.compile(r"^(ok|not ok) \d+ - (.*)$")


def parse_tap(text: str) -> list[tuple[str, str, bool]]:
    """Return (status, name, todo) for each TAP test line."""
    found = []
    for line in text.splitlines():
        match = _TAP.match(line.strip())
        if not match:
            continue
        status, rest = match.group(1), match.group(2)
        todo = False
        name = rest
        marker = " # TODO"
        if marker in rest:
            name = rest.split(marker, 1)[0]
            todo = True
        found.append((status, name.strip(), todo))
    return found


def check_political_fill(expect_fail: list[str]) -> str | None:
    proc = subprocess.run(
        ["node", "--test", "--test-reporter=tap", "tests/political_fill.test.js"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    report = (proc.stdout or "") + (proc.stderr or "")
    cases = parse_tap(report)
    if not cases:
        return "political fill produced no TAP results:\n" + report[-2000:]
    expected = set(expect_fail)
    seen_fail: set[str] = set()
    problems: list[str] = []
    for status, name, todo in cases:
        if status == "not ok":
            if name not in expected or not todo:
                problems.append(f"unexpected failure: {name}")
            else:
                seen_fail.add(name)
            continue
        if name in expected:
            problems.append(f"baseline now passes and should be removed from the list: {name}")
    appeared = {name for _status, name, _todo in cases}
    for name in expected:
        if name not in appeared:
            problems.append(f"missing expected failure: {name}")
    if problems:
        return "political fill baselines:\n" + "\n".join(problems) + "\n" + report[-2000:]
    if proc.returncode != 0:
        return f"political fill exited {proc.returncode} with no unexpected case:\n" + report[-2000:]
    return None


def check_roads(expect_roads: list[str]) -> str | None:
    sys.path.insert(0, str(ROOT / "tests"))
    import test_road_ends  # noqa: E402

    got = set(test_road_ends.KNOWN_FOREIGN_ROADS)
    expected = set(expect_roads)
    if got != expected:
        return (
            "road baselines drifted.\n"
            f"test has {sorted(got)}\n"
            f"gate has {sorted(expected)}"
        )
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "tests.test_road_ends"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return "road-ends failed:\n" + (proc.stderr or proc.stdout or "")[-4000:]
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run political-fill and road-ends with known baselines.")
    parser.add_argument(
        "--expect-fail",
        action="append",
        default=None,
        help="Political-fill test name that must still fail. Repeat for each case.",
    )
    parser.add_argument(
        "--expect-road",
        action="append",
        default=None,
        help="Road id recorded as leaving its nation. Repeat for each road.",
    )
    args = parser.parse_args(argv)
    expect_fail = args.expect_fail if args.expect_fail is not None else list(EXPECT_FAIL)
    expect_roads = args.expect_road if args.expect_road is not None else list(EXPECT_ROADS)
    errors = [item for item in (check_political_fill(expect_fail), check_roads(expect_roads)) if item]
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(
        f"gate baselines ok ({len(expect_fail)} political-fill cases, {len(expect_roads)} roads)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
