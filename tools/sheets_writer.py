#!/usr/bin/env python3
"""Write absolute values to a Google Sheet, with batching, backoff, and a checkpoint.

Credentials are a service-account JSON file or an authorized-user token JSON
(``refresh_token``, ``client_id``, ``client_secret``). Pass the path with
``--credentials`` (the type is detected) or ``--token`` (authorized user only),
or set ``SHEETS_CREDENTIALS`` / ``GOOGLE_APPLICATION_CREDENTIALS``. An
authorized-user token is refreshed when the access token is missing or expired.
Never commit that file. Tests inject a fake client and do not call Google.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

SCOPES = ("https://www.googleapis.com/auth/spreadsheets",)


class QuotaError(Exception):
    """HTTP 429 or a Sheets quota response. Safe to retry."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class WriteReport:
    def __init__(self, written: list[str], skipped: list[str], mismatches: list[str]) -> None:
        self.written = written
        self.skipped = skipped
        self.mismatches = mismatches


def as_quota(exc: BaseException) -> QuotaError | None:
    """Return a retryable quota error, or None when ``exc`` should propagate."""
    if isinstance(exc, QuotaError):
        return exc
    status = getattr(getattr(exc, "resp", None), "status", None)
    text = str(exc).lower()
    quota = "quota" in text or "rate limit" in text or "ratelimit" in text
    if status == 429 or (status == 403 and quota):
        return QuotaError(int(status), str(exc))
    return None


def _cell(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise ValueError(f"cell must be a string, number, bool, or null, not {type(value).__name__}")


def _grid(values: Any) -> list[list[Any]]:
    if not isinstance(values, list) or not values:
        raise ValueError("values must be a non-empty list of rows")
    grid = []
    for row in values:
        if not isinstance(row, list):
            raise ValueError("each row must be a list of cells")
        grid.append([_cell(cell) for cell in row])
    return grid


def fingerprint(grid: list[list[Any]]) -> str:
    payload = json.dumps(grid, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _trim(grid: list[list[Any]] | None) -> list[list[Any]]:
    """Drop trailing empty rows and trailing empty cells. Sheets omits them on read."""
    rows = []
    for row in grid or []:
        cells = list(row)
        while cells and cells[-1] in (None, ""):
            cells.pop()
        rows.append(cells)
    while rows and not rows[-1]:
        rows.pop()
    return rows


def _norm_cell(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if text and _is_number(text):
            return float(text)
        return value
    return str(value)


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def cells_match(written: list[list[Any]], read: list[list[Any]] | None) -> bool:
    left = [[_norm_cell(cell) for cell in row] for row in _trim(written)]
    right = [[_norm_cell(cell) for cell in row] for row in _trim(read)]
    return left == right


def load_checkpoint(path: Path) -> dict[str, dict[str, str]]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"checkpoint {path} must be a JSON object")
    books = data.get("spreadsheets")
    if books is None:
        return {}
    if not isinstance(books, dict):
        raise ValueError(f"checkpoint {path} spreadsheets must be an object")
    return books


def save_checkpoint(path: Path, books: dict[str, dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"spreadsheets": books}
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def chunks(items: list, size: int) -> list[list]:
    if size < 1:
        raise ValueError("batch size must be at least 1")
    return [items[index : index + size] for index in range(0, len(items), size)]


class SheetsWriter:
    """Batch absolute updates, retry quota errors, and resume from a checkpoint."""

    def __init__(
        self,
        spreadsheet_id: str,
        checkpoint_path: Path,
        client: Any = None,
        *,
        dry_run: bool = False,
        batch_size: int = 50,
        max_attempts: int = 5,
        base_delay: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not spreadsheet_id:
            raise ValueError("spreadsheet id is required")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self.spreadsheet_id = spreadsheet_id
        self.checkpoint_path = Path(checkpoint_path)
        self.client = client
        self.dry_run = dry_run
        self.batch_size = batch_size
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.sleep = sleep

    def write(self, ranges: list[tuple[str, list[list[Any]]]]) -> WriteReport:
        dedup: dict[str, list[list[Any]]] = {}
        order: list[str] = []
        for raw_range, raw_values in ranges:
            a1 = str(raw_range).strip()
            if not a1:
                raise ValueError("range is empty")
            grid = _grid(raw_values)
            if a1 not in dedup:
                order.append(a1)
            dedup[a1] = grid
        plan = [(a1, dedup[a1], fingerprint(dedup[a1])) for a1 in order]
        books = load_checkpoint(self.checkpoint_path)
        book = books.setdefault(self.spreadsheet_id, {})
        pending = []
        skipped = []
        for a1, grid, digest in plan:
            if book.get(a1) == digest:
                skipped.append(a1)
            else:
                pending.append((a1, grid, digest))
        if self.dry_run:
            for a1, grid, _digest in pending:
                print(f"would write {a1} ({len(grid)} rows)")
            for a1 in skipped:
                print(f"would skip {a1} (checkpoint)")
            return WriteReport([], skipped, [])
        if self.client is None:
            raise ValueError("a Sheets client is required unless --dry-run is set")
        written: list[str] = []
        for batch in chunks(pending, self.batch_size):
            data = [{"range": a1, "values": grid} for a1, grid, _digest in batch]
            self._call(lambda data=data: self.client.batch_update(self.spreadsheet_id, data))
            for a1, _rows, digest in batch:
                book[a1] = digest
                written.append(a1)
            save_checkpoint(self.checkpoint_path, books)
        mismatches = self._read_back(plan, book)
        if mismatches:
            save_checkpoint(self.checkpoint_path, books)
        return WriteReport(written, skipped, mismatches)

    def _call(self, fn: Callable[[], Any]) -> Any:
        for attempt in range(1, self.max_attempts + 1):
            try:
                return fn()
            except Exception as err:
                quota = as_quota(err)
                if quota is None or attempt == self.max_attempts:
                    if quota is not None and not isinstance(err, QuotaError):
                        raise quota from err
                    raise
                self.sleep(self.base_delay * (2 ** (attempt - 1)))
        raise RuntimeError("retry loop ended without a result")

    def _read_back(self, plan: list[tuple[str, list[list[Any]], str]], book: dict[str, str]) -> list[str]:
        ranges = [a1 for a1, _rows, _digest in plan]
        got = self._call(lambda: self.client.batch_get(self.spreadsheet_id, ranges))
        if len(got) != len(ranges):
            raise RuntimeError(
                f"read-back returned {len(got)} ranges, expected {len(ranges)}"
            )
        mismatches = []
        for (a1, grid, _digest), read in zip(plan, got):
            if cells_match(grid, read):
                continue
            mismatches.append(f"{a1} read back {read!r}, expected {grid!r}")
            book.pop(a1, None)
        return mismatches


class GoogleSheetsService:
    """Thin Sheets v4 client. ``batch_update`` sends RAW values, which are absolute."""

    def __init__(self, service: Any) -> None:
        self._service = service

    def batch_update(self, spreadsheet_id: str, data: list[dict[str, Any]]) -> None:
        try:
            self._service.spreadsheets().values().batchUpdate(
                spreadsheetId=spreadsheet_id,
                body={"valueInputOption": "RAW", "data": data},
            ).execute()
        except Exception as err:
            quota = as_quota(err)
            if quota is not None:
                raise quota from err
            raise

    def batch_get(self, spreadsheet_id: str, ranges: list[str]) -> list[list[list[Any]]]:
        try:
            response = (
                self._service.spreadsheets()
                .values()
                .batchGet(spreadsheetId=spreadsheet_id, ranges=ranges)
                .execute()
            )
        except Exception as err:
            quota = as_quota(err)
            if quota is not None:
                raise quota from err
            raise
        items = response.get("valueRanges") or []
        if len(items) != len(ranges):
            raise RuntimeError(f"batchGet returned {len(items)} ranges, expected {len(ranges)}")
        return [item.get("values") or [] for item in items]


def credential_kind(data: dict, *, force_token: bool = False) -> str:
    """``service_account`` or ``authorized_user``.

    ``--token`` forces the authorized-user shape and refuses a service-account file.
    """
    if not isinstance(data, dict):
        raise ValueError("credentials file must be a JSON object")
    typ = str(data.get("type") or "").strip()
    has_key = bool(data.get("private_key"))
    has_refresh = bool(data.get("refresh_token"))
    if force_token:
        if typ == "service_account" or (has_key and not has_refresh):
            raise ValueError("--token expects an authorized-user file with refresh_token, client_id, and client_secret")
        if typ not in {"", "authorized_user"} or not has_refresh:
            raise ValueError("--token expects an authorized-user file with refresh_token, client_id, and client_secret")
        return "authorized_user"
    if typ == "service_account" or (has_key and not has_refresh):
        return "service_account"
    if typ == "authorized_user" or has_refresh:
        return "authorized_user"
    raise ValueError(
        "credentials JSON must be a service account or an authorized-user token "
        "(type service_account, or type authorized_user with refresh_token)"
    )


def user_info(data: dict) -> dict:
    missing = [key for key in ("refresh_token", "client_id", "client_secret") if not str(data.get(key) or "").strip()]
    if missing:
        raise ValueError("authorized-user token is missing " + ", ".join(missing))
    info = {
        "type": "authorized_user",
        "refresh_token": data["refresh_token"],
        "client_id": data["client_id"],
        "client_secret": data["client_secret"],
        "token_uri": str(data.get("token_uri") or "https://oauth2.googleapis.com/token"),
    }
    if data.get("token"):
        info["token"] = data["token"]
    if data.get("expiry"):
        info["expiry"] = data["expiry"]
    return info


def user_credentials_need_refresh(creds: Any) -> bool:
    """Refresh when the access token is missing or expired and a refresh token is present."""
    if not getattr(creds, "refresh_token", None):
        return False
    if getattr(creds, "valid", None) is False:
        return True
    if getattr(creds, "expired", None) is True:
        return True
    token = getattr(creds, "token", None)
    return not token


def prepare_user_credentials(creds: Any, refresher: Callable[[Any], None] | None = None) -> Any:
    if not user_credentials_need_refresh(creds):
        return creds
    if refresher is not None:
        refresher(creds)
        return creds
    from google.auth.transport.requests import Request

    creds.refresh(Request())
    return creds


def resolve_credentials_path(explicit: str | None) -> Path:
    raw = explicit or os.environ.get("SHEETS_CREDENTIALS") or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not raw:
        raise ValueError("Pass --credentials or set SHEETS_CREDENTIALS or GOOGLE_APPLICATION_CREDENTIALS.")
    path = Path(raw)
    if not path.is_file():
        raise ValueError(f"credentials file not found: {path}")
    return path


def load_credentials(credentials_path: Path, *, force_token: bool = False) -> Any:
    data = json.loads(credentials_path.read_text(encoding="utf-8"))
    kind = credential_kind(data, force_token=force_token)
    if kind == "service_account":
        from google.oauth2 import service_account

        return service_account.Credentials.from_service_account_file(str(credentials_path), scopes=list(SCOPES))
    from google.oauth2.credentials import Credentials

    return prepare_user_credentials(Credentials.from_authorized_user_info(user_info(data), scopes=list(SCOPES)))


def build_client(credentials_path: Path, *, force_token: bool = False) -> GoogleSheetsService:
    creds = load_credentials(credentials_path, force_token=force_token)
    from googleapiclient.discovery import build

    service = build("sheets", "v4", credentials=creds, cache_discovery=False)
    return GoogleSheetsService(service)


def load_input(path: Path) -> list[tuple[str, list[list[Any]]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("ranges") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("input JSON must be {\"ranges\": [{\"range\": ..., \"values\": [...]}, ...]}")
    loaded = []
    for row in rows:
        if not isinstance(row, dict) or "range" not in row or "values" not in row:
            raise ValueError("each range needs \"range\" and \"values\"")
        loaded.append((str(row["range"]), row["values"]))
    return loaded


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except ValueError as err:
        print(str(err), file=sys.stderr)
        return 2


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write absolute values to a Google Sheet.")
    parser.add_argument("--spreadsheet", required=True, help="Spreadsheet id.")
    parser.add_argument("--input", required=True, help="JSON file of ranges and values.")
    parser.add_argument("--checkpoint", required=True, help="Checkpoint JSON. A re-run skips ranges already there.")
    parser.add_argument(
        "--credentials",
        default=None,
        help="Service-account JSON or an authorized-user token JSON. The type is detected. Or set SHEETS_CREDENTIALS.",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="Authorized-user token JSON (refresh_token, client_id, client_secret). Refreshed when expired. Not with --credentials.",
    )
    parser.add_argument("--batch-size", type=int, default=50, help="Ranges per batchUpdate (default 50).")
    parser.add_argument("--dry-run", action="store_true", help="Print the ranges and do not call the API.")
    args = parser.parse_args(argv)
    if args.token and args.credentials:
        raise ValueError("pass --credentials or --token, not both")
    ranges = load_input(Path(args.input))
    client = None
    if not args.dry_run:
        client = build_client(resolve_credentials_path(args.token or args.credentials), force_token=bool(args.token))
    writer = SheetsWriter(
        args.spreadsheet,
        Path(args.checkpoint),
        client,
        dry_run=args.dry_run,
        batch_size=args.batch_size,
    )
    report = writer.write(ranges)
    print(f"wrote {len(report.written)}, skipped {len(report.skipped)}, mismatches {len(report.mismatches)}")
    for line in report.mismatches:
        print(line)
    if report.mismatches:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
