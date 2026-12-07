#!/usr/bin/env python3
"""The Pages live check compares fetched files to this commit. No network."""

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_pages_live as live  # noqa: E402


def site(root: Path) -> None:
    (root / "index.html").write_text("<p>map</p>\n", encoding="utf-8")
    (root / "data").mkdir()
    (root / "data" / "claims.json").write_text("{}\n", encoding="utf-8")


class ManifestTests(unittest.TestCase):
    def test_stamp_and_a_matching_fetch_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site(root)
            text = live.manifest_text(root, "abc123")
            live.stamp(root, "abc123")
            self.assertEqual((root / "deploy.txt").read_text(encoding="utf-8"), text)

            def fetch(url: str):
                if url.startswith("https://example.test/deploy.txt"):
                    return 200, text.encode("utf-8")
                rel = url.split("https://example.test/", 1)[1].split("?", 1)[0]
                body = (root / rel).read_bytes()
                return 200, body

            live.check_live("https://example.test/", "abc123", root, fetch=fetch, attempts=2, pause=0, sleep=lambda _s: None)

    def test_an_old_sha_fails_loudly_after_retries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site(root)
            stale = live.manifest_text(root, "oldsha")
            sleeps: list[float] = []

            def fetch(url: str):
                if "deploy.txt" in url:
                    return 200, stale.encode("utf-8")
                rel = url.split("https://example.test/", 1)[1].split("?", 1)[0]
                return 200, (root / rel).read_bytes()

            with self.assertRaises(SystemExit) as caught:
                live.check_live(
                    "https://example.test",
                    "abc123",
                    root,
                    fetch=fetch,
                    attempts=2,
                    pause=10,
                    sleep=sleeps.append,
                )
        message = str(caught.exception)
        self.assertIn("abc123", message)
        self.assertIn("oldsha", message)
        self.assertIn("not serving this commit", message)
        self.assertEqual(sleeps, [10])

    def test_changed_bytes_fail_even_when_the_manifest_sha_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site(root)
            text = live.manifest_text(root, "abc123")

            def fetch(url: str):
                if "deploy.txt" in url:
                    return 200, text.encode("utf-8")
                if "claims.json" in url:
                    return 200, b'{"stale": true}\n'
                return 200, (root / "index.html").read_bytes()

            with self.assertRaises(SystemExit) as caught:
                live.check_live("https://example.test", "abc123", root, fetch=fetch, attempts=1, sleep=lambda _s: None)
        self.assertIn("claims.json", str(caught.exception))
        self.assertNotEqual(hashlib.sha256(b'{"stale": true}\n').hexdigest(), hashlib.sha256(b"{}\n").hexdigest())


if __name__ == "__main__":
    unittest.main()
