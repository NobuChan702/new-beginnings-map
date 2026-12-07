#!/usr/bin/env python3
"""The map changelog is append-only and can be read from a date or a commit."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from io import StringIO
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "scripts"))

import map_log  # noqa: E402
import nb  # noqa: E402
import check_changelog  # noqa: E402


def line(date: str, summary: str, commit: str | None = None) -> str:
    return json.dumps(
        {"date": date, "pr": 1, "commit": commit, "files": ["data/world.json"], "summary": summary},
        separators=(",", ":"),
    )


class AppendTests(unittest.TestCase):
    def test_new_lines_may_be_added_and_old_lines_may_not_change(self) -> None:
        base = line("2026-12-01", "First") + "\n"
        head = base + line("2026-12-02", "Second") + "\n"
        self.assertEqual(map_log.append_errors(base, head), [])
        edited = line("2026-12-01", "Changed") + "\n" + line("2026-12-02", "Second") + "\n"
        self.assertTrue(map_log.append_errors(base, edited))
        self.assertTrue(map_log.append_errors(base, ""))
        self.assertTrue(any("needs a date" in err for err in map_log.append_errors(base, base + "{}\n")))

    def test_changes_since_a_date_or_commit(self) -> None:
        entries = [
            {"date": "2026-12-01", "pr": 1, "commit": "aaa111", "files": [], "summary": "One"},
            {"date": "2026-12-05", "pr": 2, "commit": "bbb222", "files": ["js/map.js"], "summary": "Two"},
        ]
        self.assertEqual(len(map_log.filter_entries(entries, "2026-12-05")), 1)
        self.assertEqual(map_log.filter_entries(entries, "bbb222")[0]["summary"], "Two")
        self.assertEqual(map_log.filter_entries(entries, "bbb")[0]["pr"], 2)


class CommandTests(unittest.TestCase):
    def test_cli_reads_the_log_and_writes_nothing(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        data = tmp / "data"
        data.mkdir()
        path = data / "map_changelog.jsonl"
        path.write_text(line("2026-12-01", "Kept", "abc1234") + "\n" + line("2026-12-08", "New", "def5678") + "\n", encoding="utf-8")
        saved = (nb.ROOT, nb.DATA, nb.BACKUP_DIR, nb.CHECK_HISTORY)
        nb.set_root(tmp)
        try:
            before = path.read_bytes()
            buf = StringIO()
            with redirect_stdout(buf):
                nb.main(["changes", "--since", "2026-12-08"])
            self.assertIn("New", buf.getvalue())
            self.assertNotIn("Kept", buf.getvalue())
            self.assertEqual(path.read_bytes(), before)
        finally:
            nb.ROOT, nb.DATA, nb.BACKUP_DIR, nb.CHECK_HISTORY = saved
            shutil.rmtree(tmp)


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr or proc.stdout)
    return proc.stdout


class GitCheckTests(unittest.TestCase):
    def test_a_data_edit_without_a_new_line_fails(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        try:
            git(tmp, "init", "-b", "main")
            git(tmp, "config", "user.email", "nb-test@example.com")
            git(tmp, "config", "user.name", "nb test")
            data = tmp / "data"
            data.mkdir()
            log = data / "map_changelog.jsonl"
            log.write_text(line("2026-12-01", "Start") + "\n", encoding="utf-8")
            (data / "world.json").write_text("{}\n", encoding="utf-8")
            (tmp / "README.md").write_text("hi\n", encoding="utf-8")
            git(tmp, "add", "-A")
            git(tmp, "commit", "-m", "init")
            base = git(tmp, "rev-parse", "HEAD").strip()
            (data / "world.json").write_text('{"nations":[]}\n', encoding="utf-8")
            git(tmp, "add", "data/world.json")
            git(tmp, "commit", "-m", "edit world")
            saved = check_changelog.ROOT
            check_changelog.ROOT = tmp
            try:
                errors = check_changelog.check(base)
                self.assertTrue(any("world.json" in err for err in errors))
                with log.open("a", encoding="utf-8") as handle:
                    handle.write(line("2026-12-07", "Recorded the world edit") + "\n")
                git(tmp, "add", "data/map_changelog.jsonl")
                git(tmp, "commit", "-m", "log it")
                self.assertEqual(check_changelog.check(base), [])
                text = log.read_text(encoding="utf-8").replace("Start", "Rewritten")
                log.write_text(text, encoding="utf-8")
                git(tmp, "add", "data/map_changelog.jsonl")
                git(tmp, "commit", "-m", "rewrite")
                self.assertTrue(any("append-only" in err for err in check_changelog.check(base)))
            finally:
                check_changelog.ROOT = saved
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
