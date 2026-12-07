"""Weekly season clock for the live game.

Cycle 1 starts at the configured local instant. Each cycle is ``period_days``
calendar days long and ends at the same local time, so a Wednesday 12:00
boundary stays on the wall clock across daylight-saving changes. One cycle is
one in-game year. Cycle 1 is the configured year.

Day 0 of a cycle is the start date. Seasons are half-open local windows
``[start, end)``. Wednesday 11:59 is still Winter of the cycle that ends at
noon. Wednesday 12:00 is the next cycle. The hours from that noon until
Thursday are Opening: the new cycle has begun, and Spring resolves Thursday
and Friday.
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def load_clock(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("season clock config must be an object")
    required = ("timezone", "cycle_1_start", "cycle_1_year", "period_days", "seasons")
    missing = [key for key in required if key not in data]
    if missing:
        raise ValueError(f"season clock config missing {', '.join(missing)}")
    if int(data["period_days"]) < 1:
        raise ValueError("period_days must be at least 1")
    if not data["seasons"]:
        raise ValueError("season clock config has no seasons")
    return data


def zone_of(clock: dict) -> ZoneInfo:
    return ZoneInfo(str(clock["timezone"]))


def _parse_hhmm(value: str) -> time:
    hour, minute = str(value).split(":")
    return time(int(hour), int(minute))


def cycle_1_start(clock: dict) -> datetime:
    raw = str(clock["cycle_1_start"])
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is not None:
        return parsed.astimezone(zone_of(clock))
    return parsed.replace(tzinfo=zone_of(clock))


def parse_when(text: str | None, clock: dict, now: datetime | None = None) -> datetime:
    """Parse a date or datetime. A bare date is local midnight. No zone means the clock zone."""
    zone = zone_of(clock)
    if text is None or str(text).strip() == "":
        current = now if now is not None else datetime.now(zone)
        if current.tzinfo is None:
            return current.replace(tzinfo=zone)
        return current.astimezone(zone)
    raw = str(text).strip()
    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        day = datetime.fromisoformat(raw).date()
        return datetime.combine(day, time(0, 0), tzinfo=zone)
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=zone)
    return parsed.astimezone(zone)


def _wall(start_date, day_offset: int, hhmm: str, zone: ZoneInfo) -> datetime:
    day = start_date + timedelta(days=int(day_offset))
    return datetime.combine(day, _parse_hhmm(hhmm), tzinfo=zone)


def cycle_bounds(moment: datetime, clock: dict) -> tuple[int, datetime, datetime] | None:
    """Return cycle number, start, and end for ``moment``. None before cycle 1."""
    start = cycle_1_start(clock)
    local = moment.astimezone(start.tzinfo)
    period = int(clock["period_days"])
    days = (local.date() - start.date()).days
    if days < 0:
        return None
    index = days // period
    start_date = start.date() + timedelta(days=period * index)
    cycle_start = datetime.combine(start_date, start.timetz().replace(tzinfo=None), tzinfo=start.tzinfo)
    if local < cycle_start:
        index -= 1
        if index < 0:
            return None
        start_date = start.date() + timedelta(days=period * index)
        cycle_start = datetime.combine(start_date, start.timetz().replace(tzinfo=None), tzinfo=start.tzinfo)
    end_date = start_date + timedelta(days=period)
    cycle_end = datetime.combine(end_date, start.timetz().replace(tzinfo=None), tzinfo=start.tzinfo)
    return index + 1, cycle_start, cycle_end


def season_at(moment: datetime, cycle_start: datetime, clock: dict) -> tuple[str, datetime, datetime]:
    local = moment.astimezone(cycle_start.tzinfo)
    zone = cycle_start.tzinfo
    matched = []
    for row in clock["seasons"]:
        begin = _wall(cycle_start.date(), row["start_day"], row["start"], zone)
        end = _wall(cycle_start.date(), row["end_day"], row["end"], zone)
        if begin <= local < end:
            matched.append((str(row["name"]), begin, end))
    if len(matched) != 1:
        raise ValueError(f"season clock does not cover {local.isoformat()} with exactly one season")
    return matched[0]


def describe(moment: datetime, clock: dict) -> dict:
    found = cycle_bounds(moment, clock)
    local = moment.astimezone(zone_of(clock))
    if found is None:
        return {
            "cycle": None,
            "year": None,
            "season": None,
            "timezone": str(clock["timezone"]),
            "at": local.isoformat(),
            "before_cycle_1": True,
            "window": None,
        }
    number, cycle_start, cycle_end = found
    name, begin, end = season_at(local, cycle_start, clock)
    year = int(clock["cycle_1_year"]) + number - 1
    return {
        "cycle": number,
        "year": year,
        "season": name,
        "timezone": str(clock["timezone"]),
        "at": local.isoformat(),
        "before_cycle_1": False,
        "cycle_window": {"start": cycle_start.isoformat(), "end": cycle_end.isoformat()},
        "window": {"start": begin.isoformat(), "end": end.isoformat()},
    }


def format_report(row: dict) -> str:
    if row.get("before_cycle_1"):
        return f"Before Cycle 1 ({row['at']}, {row['timezone']})."
    window = row["window"]
    return (
        f"Cycle {row['cycle']}\n"
        f"Year {row['year']}\n"
        f"Season {row['season']}\n"
        f"Window {window['start']} – {window['end']} ({row['timezone']})"
    )


def weekday_name(moment: datetime) -> str:
    return WEEKDAYS[moment.weekday()]


def year_of(clock: dict, cycle: int) -> int:
    return int(clock["cycle_1_year"]) + int(cycle) - 1


def season_names(clock: dict) -> list[str]:
    return [str(row["name"]) for row in clock["seasons"]]


def canonical_season(clock: dict, name: str) -> str:
    wanted = str(name).strip().casefold()
    for row in clock["seasons"]:
        if str(row["name"]).strip().casefold() == wanted:
            return str(row["name"])
    known = ", ".join(season_names(clock))
    raise ValueError(f"unknown season {name!r} (expected {known})")


def season_index(clock: dict, name: str) -> int:
    return season_names(clock).index(canonical_season(clock, name))


def cycle_start_at(clock: dict, cycle: int) -> datetime:
    """Local start of a cycle. Cycle 1 is ``cycle_1_start``. Later cycles step by ``period_days``."""
    number = int(cycle)
    if number < 1:
        raise ValueError(f"cycle {cycle} is before cycle 1")
    start = cycle_1_start(clock)
    start_date = start.date() + timedelta(days=int(clock["period_days"]) * (number - 1))
    zone = start.tzinfo
    return datetime.combine(start_date, start.timetz().replace(tzinfo=None), tzinfo=zone)


def season_window(clock: dict, cycle: int, name: str) -> tuple[datetime, datetime]:
    """Half-open local window of one named season inside a cycle."""
    begin = cycle_start_at(clock, cycle)
    zone = begin.tzinfo
    canon = canonical_season(clock, name)
    for row in clock["seasons"]:
        if str(row["name"]) != canon:
            continue
        start = _wall(begin.date(), row["start_day"], row["start"], zone)
        end = _wall(begin.date(), row["end_day"], row["end"], zone)
        return start, end
    known = ", ".join(season_names(clock))
    raise ValueError(f"unknown season {name!r} (expected {known})")
