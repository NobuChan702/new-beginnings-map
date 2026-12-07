#!/usr/bin/env python3
"""Stamp a deploy manifest and check that the live Pages site matches it.

``stamp`` writes ``_site/deploy.txt`` before the artifact upload. ``check``
fetches that file plus the hashed pages and fails if they are not this commit.
GitHub's CDN can lag a successful deploy, so a mismatch is retried. A site
that stays on the previous commit still fails.
"""

from __future__ import annotations

import hashlib
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

LIVE_FILES = ("index.html", "data/claims.json")
MANIFEST_NAME = "deploy.txt"


class LiveMismatch(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest_text(root: Path, sha: str, files: tuple[str, ...] = LIVE_FILES) -> str:
    lines = [f"sha {sha}"]
    for rel in files:
        path = root / rel
        if not path.is_file():
            raise FileNotFoundError(f"missing {rel} under {root}")
        lines.append(f"{file_hash(path)} {rel}")
    return "\n".join(lines) + "\n"


def stamp(site: Path, sha: str) -> None:
    text = manifest_text(site, sha)
    (site / MANIFEST_NAME).write_text(text, encoding="utf-8")
    print(f"Wrote {site / MANIFEST_NAME}")


def parse_manifest(text: str) -> tuple[str, dict[str, str]]:
    sha = ""
    files: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        kind, _, rest = line.partition(" ")
        if kind == "sha":
            sha = rest.strip()
            continue
        digest, _, rel = line.partition(" ")
        if len(digest) != 64 or not rel:
            raise LiveMismatch(f"deploy.txt has an unreadable line: {line}")
        files[rel] = digest
    if not sha:
        raise LiveMismatch("deploy.txt has no sha line")
    return sha, files


def join_url(base: str, rel: str, sha: str) -> str:
    return base.rstrip("/") + "/" + rel.lstrip("/") + "?deploy=" + sha


def urllib_fetch(url: str) -> tuple[int, bytes]:
    request = urllib.request.Request(
        url,
        headers={"Cache-Control": "no-cache", "Pragma": "no-cache", "User-Agent": "nb-pages-check"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as err:
        return int(err.code), err.read()


def compare_once(base: str, sha: str, root: Path, fetch) -> None:
    status, body = fetch(join_url(base, MANIFEST_NAME, sha))
    if status != 200:
        raise LiveMismatch(f"{MANIFEST_NAME} returned HTTP {status} from {base}")
    try:
        live_sha, live_files = parse_manifest(body.decode("utf-8"))
    except UnicodeDecodeError as err:
        raise LiveMismatch(f"{MANIFEST_NAME} is not text") from err
    problems = []
    if live_sha != sha:
        problems.append(f"live sha {live_sha} != {sha}")
    expected = manifest_text(root, sha)
    _expected_sha, expected_files = parse_manifest(expected)
    for rel, digest in expected_files.items():
        if live_files.get(rel) != digest:
            problems.append(f"{MANIFEST_NAME} hash for {rel} does not match this commit")
        file_status, file_body = fetch(join_url(base, rel, sha))
        if file_status != 200:
            problems.append(f"{rel} returned HTTP {file_status}")
            continue
        got = hashlib.sha256(file_body).hexdigest()
        if got != digest:
            problems.append(f"{rel} bytes do not match this commit ({got} != {digest})")
    if problems:
        raise LiveMismatch("; ".join(problems))


def check_live(
    base: str,
    sha: str,
    root: Path,
    fetch=urllib_fetch,
    attempts: int = 6,
    pause: float = 10.0,
    sleep=time.sleep,
) -> None:
    if not base or not base.startswith("http"):
        raise LiveMismatch(f"no Pages URL to check (got {base!r})")
    last = "the live site did not match"
    for attempt in range(1, attempts + 1):
        try:
            compare_once(base, sha, root, fetch)
        except LiveMismatch as err:
            last = err.message
            if attempt == attempts:
                break
            print(f"live check attempt {attempt} did not match yet: {last}", file=sys.stderr)
            sleep(pause)
            continue
        print(f"Live site matches {sha}")
        return
    raise SystemExit(
        "Pages is not serving this commit.\n"
        f"Expected sha {sha}\n"
        f"Site {base}\n"
        f"{last}\n"
        "The deploy was retried once if the github-pages artifact was missing. "
        "The live files still do not match the merged commit."
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 3 and args[0] == "stamp":
        stamp(Path(args[1]), args[2])
        return 0
    if len(args) == 3 and args[0] == "check":
        try:
            check_live(args[1], args[2], Path("."))
        except LiveMismatch as err:
            raise SystemExit(str(err)) from err
        return 0
    print("usage: check_pages_live.py stamp SITE_DIR SHA | check PAGE_URL SHA", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
