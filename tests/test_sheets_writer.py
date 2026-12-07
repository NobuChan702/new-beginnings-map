#!/usr/bin/env python3
"""Batching, backoff, and checkpoint behaviour for the Sheets writer. No live calls."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import sheets_writer as sheets  # noqa: E402


class FakeClient:
    def __init__(self) -> None:
        self.updates: list[tuple[str, list[dict]]] = []
        self.store: dict[str, list] = {}
        self.fail_updates = 0
        self.reads: list[list] | None = None
        self.calls = 0

    def batch_update(self, spreadsheet_id: str, data: list[dict]) -> None:
        self.calls += 1
        if self.fail_updates:
            self.fail_updates -= 1
            raise sheets.QuotaError(429, "quota exceeded")
        self.updates.append((spreadsheet_id, data))
        for item in data:
            self.store[item["range"]] = item["values"]

    def batch_get(self, spreadsheet_id: str, ranges: list[str]) -> list[list]:
        if self.reads is not None:
            return self.reads
        return [self.store.get(a1, []) for a1 in ranges]


class Boom(Exception):
    pass


class BatchingTests(unittest.TestCase):
    def test_batches_keep_absolute_values_in_order(self) -> None:
        client = FakeClient()
        ranges = [(f"XP!A{i}", [[i, f"row-{i}"]]) for i in range(5)]
        with tempfile.TemporaryDirectory() as tmp:
            writer = sheets.SheetsWriter("sheet", Path(tmp) / "c.json", client, batch_size=2, sleep=lambda _s: None)
            report = writer.write(ranges)
        self.assertEqual([len(batch) for _sid, batch in client.updates], [2, 2, 1])
        sent = [item for _sid, batch in client.updates for item in batch]
        self.assertEqual([(item["range"], item["values"]) for item in sent], ranges)
        self.assertEqual(report.written, [f"XP!A{i}" for i in range(5)])
        self.assertEqual(report.mismatches, [])

    def test_a_second_write_of_the_same_values_is_idempotent(self) -> None:
        client = FakeClient()
        ranges = [("XP!A1:B1", [[1, "a"]])]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            writer = sheets.SheetsWriter("sheet", path, client, sleep=lambda _s: None)
            writer.write(ranges)
            again = sheets.SheetsWriter("sheet", path, client, sleep=lambda _s: None)
            report = again.write(ranges)
        self.assertEqual(len(client.updates), 1)
        self.assertEqual(report.skipped, ["XP!A1:B1"])
        self.assertEqual(client.store["XP!A1:B1"], [[1, "a"]])


class BackoffTests(unittest.TestCase):
    def test_quota_errors_wait_and_then_succeed(self) -> None:
        client = FakeClient()
        client.fail_updates = 2
        sleeps: list[float] = []
        with tempfile.TemporaryDirectory() as tmp:
            writer = sheets.SheetsWriter(
                "sheet",
                Path(tmp) / "c.json",
                client,
                max_attempts=5,
                base_delay=1.0,
                sleep=sleeps.append,
            )
            report = writer.write([("XP!A1", [["ok"]])])
        self.assertEqual(sleeps, [1.0, 2.0])
        self.assertEqual(report.written, ["XP!A1"])
        self.assertEqual(client.store["XP!A1"], [["ok"]])

    def test_quota_gives_up_after_the_attempt_budget(self) -> None:
        client = FakeClient()
        client.fail_updates = 9
        sleeps: list[float] = []
        with tempfile.TemporaryDirectory() as tmp:
            writer = sheets.SheetsWriter(
                "sheet",
                Path(tmp) / "c.json",
                client,
                max_attempts=3,
                base_delay=0.5,
                sleep=sleeps.append,
            )
            with self.assertRaises(sheets.QuotaError):
                writer.write([("XP!A1", [["ok"]])])
            self.assertFalse((Path(tmp) / "c.json").exists())
        self.assertEqual(sleeps, [0.5, 1.0])
        self.assertEqual(client.updates, [])

    def test_other_errors_are_not_retried(self) -> None:
        class Rude(FakeClient):
            def batch_update(self, spreadsheet_id: str, data: list[dict]) -> None:
                raise Boom("nope")

        sleeps: list[float] = []
        with tempfile.TemporaryDirectory() as tmp:
            writer = sheets.SheetsWriter("sheet", Path(tmp) / "c.json", Rude(), sleep=sleeps.append)
            with self.assertRaises(Boom):
                writer.write([("XP!A1", [["ok"]])])
        self.assertEqual(sleeps, [])

    def test_http_429_and_quota_403_are_retryable(self) -> None:
        class Resp:
            def __init__(self, status: int) -> None:
                self.status = status

        class Http(Exception):
            def __init__(self, status: int, message: str) -> None:
                super().__init__(message)
                self.resp = Resp(status)

        self.assertEqual(sheets.as_quota(Http(429, "slow down")).status, 429)
        self.assertEqual(sheets.as_quota(Http(403, "Quota exceeded for quota metric")).status, 403)
        self.assertIsNone(sheets.as_quota(Http(403, "The caller does not have permission")))
        self.assertIsNone(sheets.as_quota(Http(500, "backend")))


class CheckpointTests(unittest.TestCase):
    def test_a_failed_later_batch_resumes_from_the_checkpoint(self) -> None:
        class Flaky(FakeClient):
            def __init__(self) -> None:
                super().__init__()
                self.attempts = 0

            def batch_update(self, spreadsheet_id: str, data: list[dict]) -> None:
                self.attempts += 1
                if self.attempts == 2:
                    raise Boom("stopped")
                self.updates.append((spreadsheet_id, data))
                for item in data:
                    self.store[item["range"]] = item["values"]

        client = Flaky()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            writer = sheets.SheetsWriter("sheet", path, client, batch_size=1, sleep=lambda _s: None)
            with self.assertRaises(Boom):
                writer.write([("XP!A1", [["one"]]), ("XP!A2", [["two"]])])
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("XP!A1", saved["spreadsheets"]["sheet"])
            self.assertNotIn("XP!A2", saved["spreadsheets"]["sheet"])
            nxt = FakeClient()
            nxt.store = dict(client.store)
            report = sheets.SheetsWriter("sheet", path, nxt, batch_size=1, sleep=lambda _s: None).write(
                [("XP!A1", [["one"]]), ("XP!A2", [["two"]])]
            )
        self.assertEqual(report.skipped, ["XP!A1"])
        self.assertEqual(report.written, ["XP!A2"])
        self.assertEqual(len(nxt.updates), 1)
        self.assertEqual(nxt.updates[0][1][0]["values"], [["two"]])

    def test_a_changed_value_is_written_again(self) -> None:
        client = FakeClient()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            sheets.SheetsWriter("sheet", path, client, sleep=lambda _s: None).write([("XP!A1", [["one"]])])
            report = sheets.SheetsWriter("sheet", path, client, sleep=lambda _s: None).write([("XP!A1", [["two"]])])
        self.assertEqual(report.written, ["XP!A1"])
        self.assertEqual(client.store["XP!A1"], [["two"]])

    def test_read_back_mismatch_is_reported_and_not_left_done(self) -> None:
        client = FakeClient()
        client.reads = [[["nope"]]]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            report = sheets.SheetsWriter("sheet", path, client, sleep=lambda _s: None).write([("XP!A1", [["one"]])])
            saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(report.mismatches), 1)
        self.assertIn("XP!A1", report.mismatches[0])
        self.assertNotIn("XP!A1", saved["spreadsheets"]["sheet"])

    def test_numeric_read_back_matches_the_written_number(self) -> None:
        self.assertTrue(sheets.cells_match([[1, "a"]], [["1", "a"]]))
        self.assertFalse(sheets.cells_match([[1]], [[2]]))


class DryRunTests(unittest.TestCase):
    def test_dry_run_does_not_call_the_client_or_write_a_checkpoint(self) -> None:
        class Exploding:
            def batch_update(self, *_args, **_kwargs):
                raise AssertionError("dry-run called the API")

            def batch_get(self, *_args, **_kwargs):
                raise AssertionError("dry-run called the API")

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                report = sheets.SheetsWriter("sheet", path, Exploding(), dry_run=True).write(
                    [("XP!A1:B2", [["a", 1], ["b", 2]]), ("XP!C1", [["c"]])]
                )
            text = buf.getvalue()
            self.assertIn("would write XP!A1:B2 (2 rows)", text)
            self.assertIn("would write XP!C1 (1 rows)", text)
            self.assertEqual(report.written, [])
            self.assertFalse(path.exists())

    def test_cli_dry_run_needs_no_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "xp.json"
            source.write_text(
                json.dumps({"ranges": [{"range": "XP!A1", "values": [["a", 1]]}]}),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = sheets.main(
                    [
                        "--spreadsheet",
                        "sheet",
                        "--input",
                        str(source),
                        "--checkpoint",
                        str(folder / "c.json"),
                        "--dry-run",
                    ]
                )
            self.assertEqual(code, 0)
            self.assertIn("would write XP!A1", buf.getvalue())
            self.assertFalse((folder / "c.json").exists())


class RawUpdateTests(unittest.TestCase):
    def test_the_api_body_uses_raw_absolute_values(self) -> None:
        class Service:
            def __init__(self) -> None:
                self.body = None

            def spreadsheets(self):
                return self

            def values(self):
                return self

            def batchUpdate(self, spreadsheetId, body):
                self.body = (spreadsheetId, body)
                return self

            def execute(self):
                return {}

        service = Service()
        sheets.GoogleSheetsService(service).batch_update("sheet", [{"range": "XP!A1", "values": [[4]]}])
        spreadsheet_id, body = service.body
        self.assertEqual(spreadsheet_id, "sheet")
        self.assertEqual(body["valueInputOption"], "RAW")
        self.assertEqual(body["data"], [{"range": "XP!A1", "values": [[4]]}])


if __name__ == "__main__":
    unittest.main()
