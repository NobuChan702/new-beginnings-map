"""Run one NPC sitting by wrapping scripts that live outside this repository.

The repository is public. The config, checkpoints, snapshots, and logs live in
the private ledger directory (NB_LEDGER_DIR or --ledger). A path that resolves
inside the working tree is refused. rolls.jsonl is the only seed source. The
runner does not keep a second counter and does not write a second roll log.

Stage order comes from the JSON config. docs/npc_runner.example.json is a
placeholder. Copy it into the ledger and edit it there.
"""

from __future__ import annotations

import csv
import fcntl
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

import private_ledger
import season_clock

CONFIG_NAME = "npc_runner.json"
ROLLS_NAME = "rolls.jsonl"
FLOOR_NAME = "rolls_floor.json"
ROLL_KEYS = ("type", "cycle", "nation", "target", "basis", "parts", "seed", "roll", "outcome")
# Counter seeds are 10-digit ints. The live series looks like 202611xxxx.
# resolve.py and npc_cycle.py write Roller lines: a 64-bit entropy seed plus a timestamp and a run id.
COUNTER_MIN = 10**9
COUNTER_MAX = 10**10 - 1
STATE_NAME = "state.json"
GATES_NAME = "gates"
CLEARED = "CLEARED TO POST"
NOT_CLEARED = "NOT CLEARED TO POST"
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
TEMPLATE_KEYS = ("cycle", "season", "seed_base", "ledger", "run_dir", "nation")
ROLLS_ENV = "NB_ROLLS_LOG"
SPECIALS_ENV = "NB_SPECIALS_LEDGER_DIR"
TRAITS_ENV = "NB_SPECIALS_TRAITS_PATH"
# Growth, starting armies, and tech live in the specials directory when it is set.
# The traits file has its own path lookup.
SPECIALS_FILES = (
    ("growth", "specials_growth.csv"),
    ("armies", "starting_armies.csv"),
    ("tech", "npc_tech.csv"),
)
WAIVE_CLASSES = ("subject", "integrating")
GROWTH_STAGE_NAMES = ("specials_growth", "specials_growth_tick")
STAGE_FIELDS = (
    "name",
    "modes",
    "kind",
    "argv",
    "cwd",
    "dry_argv",
    "writes",
    "ok_exit_codes",
    "skip_exit_patterns",
    "seeded",
    "seed_rows_from",
    "manual_instructions",
)
KINDS = ("script", "report", "manual")
DONE_STATUSES = ("done", "skipped")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _in_repo(path: Path, root: Path) -> bool:
    resolved = Path(path).expanduser().resolve()
    root_r = Path(root).resolve()
    return resolved == root_r or root_r in resolved.parents


def refuse_outside(path: Path, root: Path, what: str) -> Path:
    """Refuse a file or directory that resolves inside the working tree."""
    resolved = Path(path).expanduser().resolve()
    root_r = Path(root).resolve()
    if resolved == root_r or root_r in resolved.parents:
        raise ValueError(
            f"refusing {what} {resolved}: it is inside the repo working tree {root_r}. "
            "NPC config, seeds, and run files stay outside the clone."
        )
    return resolved


def atomic_write_json(path: Path, payload: dict) -> None:
    """Write JSON with sorted keys, then replace the destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise ValueError(f"{path.name} is not JSON") from err
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must be an object")
    return data


def resolve_config(explicit: str | None, ledger: Path, root: Path) -> Path:
    path = Path(explicit) if explicit else ledger / CONFIG_NAME
    resolved = refuse_outside(path, root, "config path")
    if not resolved.is_file():
        raise ValueError(
            f"runner config not found: {resolved}. "
            f"Copy docs/{CONFIG_NAME.replace('.json', '.example.json')} into the ledger directory "
            "and edit the placeholder paths there. Do not commit that copy."
        )
    return resolved


def _require_list(value, where: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{where} must be a list")
    return value


def load_config(path: Path) -> dict:
    data = _load_json(path)
    stages = data.get("stages")
    if not isinstance(stages, list) or not stages:
        raise ValueError(f"{path.name} needs a non-empty stages list")
    allow = data.get("income_only_allowlist", [])
    if not isinstance(allow, list) or any(not isinstance(item, str) for item in allow):
        raise ValueError("income_only_allowlist must be a list of names")
    rolls = data.get("rolls_log", "{ledger}/" + ROLLS_NAME)
    if not isinstance(rolls, str) or not rolls.strip():
        raise ValueError("rolls_log must be a path template")
    seen: set[str] = set()
    cleaned = []
    for index, raw in enumerate(stages, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"stage {index} must be an object")
        for field in STAGE_FIELDS:
            if field not in raw:
                raise ValueError(f"stage {index} is missing {field}")
        name = str(raw["name"]).strip()
        if not name or name == GATES_NAME:
            raise ValueError(f"stage {index} needs a name other than {GATES_NAME!r}")
        if name in seen:
            raise ValueError(f"stage {name} is listed twice")
        seen.add(name)
        modes = _require_list(raw["modes"], f"{name} modes")
        if not modes or any(not isinstance(item, str) or not item.strip() for item in modes):
            raise ValueError(f"{name} modes must be a list of mode names")
        kind = raw["kind"]
        if kind not in KINDS:
            raise ValueError(f"{name} kind must be script, report, or manual")
        argv = _require_list(raw["argv"], f"{name} argv")
        if any(item is not None and not isinstance(item, str) for item in argv):
            raise ValueError(f"{name} argv must be strings or null")
        if kind != "manual" and not any(isinstance(item, str) and item.strip() for item in argv):
            raise ValueError(f"{name} argv must be a list of strings")
        dry = raw["dry_argv"]
        if dry is not None:
            dry = _require_list(dry, f"{name} dry_argv")
            if any(item is not None and not isinstance(item, str) for item in dry):
                raise ValueError(f"{name} dry_argv must be strings or null")
            if not any(isinstance(item, str) and item.strip() for item in dry):
                raise ValueError(f"{name} dry_argv must be a list of strings, or null")
        writes = _require_list(raw["writes"], f"{name} writes")
        if any(not isinstance(item, str) for item in writes):
            raise ValueError(f"{name} writes must be a list of paths")
        codes = _require_list(raw["ok_exit_codes"], f"{name} ok_exit_codes")
        if any(isinstance(item, bool) or not isinstance(item, int) for item in codes):
            raise ValueError(f"{name} ok_exit_codes must be a list of integers")
        patterns = _require_list(raw["skip_exit_patterns"], f"{name} skip_exit_patterns")
        if any(not isinstance(item, str) for item in patterns):
            raise ValueError(f"{name} skip_exit_patterns must be a list of regular expressions")
        for pattern in patterns:
            try:
                re.compile(pattern)
            except re.error as err:
                raise ValueError(f"{name} skip pattern {pattern!r} is not a regular expression") from err
        if not isinstance(raw["seeded"], bool):
            raise ValueError(f"{name} seeded must be true or false")
        rows_from = raw["seed_rows_from"]
        if rows_from is not None and not isinstance(rows_from, str):
            raise ValueError(f"{name} seed_rows_from must be a path, count_new_rolls, or null")
        if raw["seeded"] and not rows_from:
            raise ValueError(f"{name} is seeded and needs seed_rows_from")
        foreach = _parse_foreach(name, raw.get("foreach"), kind, bool(raw["seeded"]))
        instructions = raw["manual_instructions"]
        if not isinstance(instructions, str):
            raise ValueError(f"{name} manual_instructions must be a string")
        cwd = raw["cwd"]
        if cwd is not None and not isinstance(cwd, str):
            raise ValueError(f"{name} cwd must be a path or null")
        branches = raw.get("exit_branches") or {}
        if not isinstance(branches, dict):
            raise ValueError(f"{name} exit_branches must be an object of exit code to message")
        for key, message in branches.items():
            if not str(key).lstrip("-").isdigit() or not isinstance(message, str) or not message.strip():
                raise ValueError(f"{name} exit_branches keys are exit codes and values are messages")
        cleaned.append(
            {
                "name": name,
                "modes": [item.strip() for item in modes],
                "kind": kind,
                "argv": list(argv),
                "cwd": cwd,
                "dry_argv": None if dry is None else list(dry),
                "writes": list(writes),
                "ok_exit_codes": [int(item) for item in codes],
                "skip_exit_patterns": list(patterns),
                "seeded": raw["seeded"],
                "seed_rows_from": rows_from,
                "manual_instructions": instructions,
                "exit_branches": {str(key): message for key, message in branches.items()},
                "foreach": foreach,
            }
        )
    return {
        "income_only_allowlist": list(allow),
        "gate_waive_classes": _waive_classes_setting(data),
        "reconcile": _reconcile_settings(data),
        "rolls_log": rolls,
        "specials_ledger_dir": _specials_ledger_setting(data),
        "specials_traits_path": _traits_setting(data),
        "vassal_loyalty_csv": _optional_sheet_setting(data, "vassal_loyalty_csv"),
        "unions_csv": _optional_sheet_setting(data, "unions_csv"),
        "name_aliases_csv": _name_aliases_setting(data),
        "player_nations": _player_nations_setting(data),
        "stages": cleaned,
        "note": data.get("note") if isinstance(data.get("note"), str) else "",
    }


def _waive_classes_setting(data: dict) -> list[str]:
    """Absent or null keeps both classes. An empty list turns both off."""
    if "gate_waive_classes" not in data or data.get("gate_waive_classes") is None:
        return list(WAIVE_CLASSES)
    raw = data["gate_waive_classes"]
    if not isinstance(raw, list) or any(not isinstance(item, str) for item in raw):
        raise ValueError("gate_waive_classes must be a list of class names")
    found: list[str] = []
    for item in raw:
        name = item.strip().casefold()
        if name not in WAIVE_CLASSES:
            raise ValueError(f"gate_waive_classes entry {item!r} must be subject or integrating")
        if name not in found:
            found.append(name)
    return [name for name in WAIVE_CLASSES if name in found]


def _traits_setting(data: dict) -> str | None:
    raw = data.get("specials_traits_path", None)
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("specials_traits_path must be a path")
    return raw.strip()


def _optional_sheet_setting(data: dict, key: str) -> str | None:
    """A config path for one CSV. Absent or null keeps the directory search."""
    if key not in data:
        return None
    raw = data.get(key)
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{key} must be a path")
    return raw.strip()


def _name_aliases_setting(data: dict) -> str | None:
    raw = data.get("name_aliases_csv", None)
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("name_aliases_csv must be a path")
    return raw.strip()


def _player_nations_setting(data: dict) -> list[str]:
    raw = data.get("player_nations", [])
    if raw is None:
        return []
    if not isinstance(raw, list) or any(not isinstance(item, str) for item in raw):
        raise ValueError("player_nations must be a list of names")
    return [item.strip() for item in raw if item.strip()]


def read_player_nations(ledger: Path, config_path: Path | None = None) -> list[str]:
    """Names from npc_runner.json. Missing file or key is an empty exclusion set."""
    path = config_path if config_path is not None else Path(ledger) / CONFIG_NAME
    if not path.is_file():
        return []
    return _player_nations_setting(_load_json(path))


def name_alias_paths(ledger: Path, specials: Path | None, root: Path | None, config_path: Path | None = None) -> list[Path]:
    """name_aliases.csv in the main ledger, then the specials ledger.

    ``name_aliases_csv`` in the runner config replaces that search with one path.
    """
    import name_key

    path = config_path if config_path is not None else Path(ledger) / CONFIG_NAME
    explicit = None
    if path.is_file():
        explicit = _name_aliases_setting(_load_json(path))
    if explicit:
        return [_resolve_named_file(explicit, ledger, root, "name aliases")]
    found: list[Path] = []
    main = Path(ledger) / name_key.NAME_ALIASES_NAME
    if main.is_file():
        found.append(main)
    folder = Path(specials) if specials is not None else _specials_folder(ledger, root)
    if folder is not None:
        other = Path(folder) / name_key.NAME_ALIASES_NAME
        if other.is_file() and all(other.resolve() != item.resolve() for item in found):
            found.append(other)
    return found


def _specials_folder(ledger: Path, root: Path | None) -> Path | None:
    if root is None:
        return None
    return resolve_specials_ledger(None, ledger, root, configured_specials_ledger(ledger))


def _explicit_relation_sheets(ledger: Path, root: Path, config_path: Path | None) -> dict[str, Path]:
    """``vassal_loyalty_csv`` and ``unions_csv`` when the config sets them.

    A set path replaces the main-ledger then specials-ledger search and does
    not fall through. Absent or null keeps that search.
    """
    path = config_path if config_path is not None else Path(ledger) / CONFIG_NAME
    if not path.is_file():
        return {}
    data = _load_json(path)
    found: dict[str, Path] = {}
    for kind, key in (("vassal", "vassal_loyalty_csv"), ("union", "unions_csv")):
        raw = _optional_sheet_setting(data, key)
        if raw is None:
            continue
        rendered = raw.replace("{ledger}", str(ledger))
        sheet = Path(rendered).expanduser()
        if not sheet.is_absolute():
            sheet = Path(ledger) / sheet
        found[kind] = refuse_outside(sheet, root, key)
    return found


def _resolve_named_file(raw: str, ledger: Path, root: Path | None, what: str) -> Path:
    rendered = str(raw).replace("{ledger}", str(ledger))
    path = Path(rendered).expanduser()
    if not path.is_absolute():
        path = Path(ledger) / path
    if root is not None:
        path = refuse_outside(path, root, what)
    else:
        path = path.resolve()
    if not path.is_file():
        raise ValueError(f"{what} not found: {path}")
    return path


def _specials_ledger_setting(data: dict) -> str | None:
    raw = data.get("specials_ledger_dir", None)
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("specials_ledger_dir must be a path")
    return raw.strip()


def _parse_exclude(name: str, raw: dict) -> list[str]:
    exclude = raw.get("exclude") or []
    if not isinstance(exclude, list) or any(not isinstance(item, str) for item in exclude):
        raise ValueError(f"{name} foreach exclude must be a list of names")
    return list(exclude)


def _parse_require_in(name: str, raw: dict) -> list[dict]:
    require = raw.get("require_in") or []
    if not isinstance(require, list):
        raise ValueError(f"{name} foreach require_in must be a list")
    cleaned = []
    for index, item in enumerate(require, start=1):
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not isinstance(item.get("column"), str):
            raise ValueError(f"{name} foreach require_in item {index} needs a path and column")
        if not item["path"].strip() or not item["column"].strip():
            raise ValueError(f"{name} foreach require_in item {index} needs a path and column")
        cleaned.append({"path": item["path"].strip(), "column": item["column"].strip()})
    return cleaned


def _parse_foreach(name: str, raw, kind: str, seeded: bool) -> dict | None:
    if raw is None:
        return None
    if kind == "manual":
        raise ValueError(f"{name} foreach is not used on a manual stage")
    if seeded:
        raise ValueError(f"{name} foreach cannot be seeded")
    if not isinstance(raw, dict):
        raise ValueError(f"{name} foreach must be an object")
    source = raw.get("source")
    exclude = _parse_exclude(name, raw)
    if source == "nation_id_map":
        if raw.get("require_in"):
            raise ValueError(f"{name} foreach source nation_id_map uses filter, not require_in")
        key = raw.get("key", "sheet_id")
        if key not in ("sheet_id", "nation_name"):
            raise ValueError(f"{name} foreach key must be sheet_id or nation_name")
        filt = raw.get("filter", "starting_armies")
        if filt != "starting_armies":
            raise ValueError(f"{name} foreach filter must be starting_armies")
        path = raw.get("path") or "{ledger}/nation_id_map.csv"
        if not isinstance(path, str) or not path.strip():
            raise ValueError(f"{name} foreach path must be a csv path")
        return {
            "source": "nation_id_map",
            "path": path.strip(),
            "column": key,
            "key": key,
            "filter": "starting_armies",
            "require_in": [],
            "exclude": exclude,
        }
    if source != "csv":
        raise ValueError(f"{name} foreach source must be csv or nation_id_map")
    path = raw.get("path")
    column = raw.get("column")
    if not isinstance(path, str) or not path.strip() or not isinstance(column, str) or not column.strip():
        raise ValueError(f"{name} foreach needs a csv path and column")
    return {
        "source": "csv",
        "path": path.strip(),
        "column": column.strip(),
        "key": column.strip(),
        "filter": None,
        "require_in": _parse_require_in(name, raw),
        "exclude": exclude,
    }


def _reconcile_settings(data: dict) -> dict:
    """Optional closing gate. Off unless the config turns it on."""
    raw = data.get("reconcile")
    if raw is None and isinstance(data.get("gates"), dict):
        raw = data["gates"].get("reconcile")
    if raw is None or raw is False:
        return {"enabled": False, "threshold": 0, "resource": None}
    if raw is True:
        return {"enabled": True, "threshold": 0, "resource": None}
    if not isinstance(raw, dict):
        raise ValueError("reconcile must be an object or a boolean")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("reconcile.enabled must be true or false")
    threshold = raw.get("threshold", 0)
    if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 0:
        raise ValueError("reconcile.threshold must be a whole number, 0 or more")
    resource = raw.get("resource")
    if resource is not None and not isinstance(resource, str):
        raise ValueError("reconcile.resource must be gold, food, timber, iron, or null")
    if isinstance(resource, str) and resource.strip() and resource.strip().casefold() not in {"gold", "food", "timber", "iron"}:
        raise ValueError("reconcile.resource must be gold, food, timber, iron, or null")
    return {
        "enabled": enabled,
        "threshold": int(threshold),
        "resource": None if resource in (None, "") else resource.strip().casefold(),
    }


def stages_for_mode(config: dict, mode: str) -> list[dict]:
    picked = [stage for stage in config["stages"] if mode in stage["modes"]]
    if not picked:
        known = []
        for stage in config["stages"]:
            for name in stage["modes"]:
                if name not in known:
                    known.append(name)
        raise ValueError(f"mode {mode} has no stages. Config modes: {', '.join(known) or '(none)'}")
    return picked


def floor_beside(rolls: Path) -> Path:
    """The floor sits next to the log the commands and the runner actually read."""
    return Path(rolls).expanduser().resolve().parent / FLOOR_NAME


def is_counter_seed(value: object) -> bool:
    """True for a 10-digit counter seed. Roller entropy seeds are wider than this."""
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return COUNTER_MIN <= value <= COUNTER_MAX


def _whole(value: object, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where} must be an integer")
    return value


def _seed_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _is_roller(obj: dict) -> bool:
    """resolve.py and npc_cycle.py record OS entropy with a timestamp and a run id."""
    keys = {str(key).casefold().replace("-", "_") for key in obj}
    has_time = bool({"timestamp", "ts", "time"} & keys) or any("timestamp" in key for key in keys)
    has_run = any(key in {"run_id", "run", "runid"} or "run_id" in key for key in keys)
    return has_time and has_run


def iter_roll_objects(text: str):
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            yield obj


def counter_seeds(text: str) -> list[int]:
    """Counter seeds on typed lines. Roller lines are not part of the sequence."""
    found = []
    for obj in iter_roll_objects(text):
        if not str(obj.get("type") or "").strip():
            continue
        if _is_roller(obj):
            continue
        seed = _seed_int(obj.get("seed"))
        if seed is not None and is_counter_seed(seed):
            found.append(seed)
    return found


def logged_seeds(text: str) -> set[int]:
    found = set()
    for obj in iter_roll_objects(text):
        seed = _seed_int(obj.get("seed"))
        if seed is not None:
            found.add(seed)
    return found


def read_rolls(path: Path) -> str:
    """Read the log under a shared lock. A missing file is empty and is not created."""
    if not path.exists():
        return ""
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        chunks = []
        while True:
            buf = os.read(fd, 1 << 16)
            if not buf:
                break
            chunks.append(buf)
        return b"".join(chunks).decode("utf-8")
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def load_floor(rolls: Path) -> int | None:
    path = floor_beside(rolls)
    if not path.is_file():
        return None
    data = _load_json(path)
    floor = data.get("floor")
    if not is_counter_seed(floor):
        raise ValueError(f"{FLOOR_NAME} floor must be a 10-digit counter seed")
    return int(floor)


def set_floor(rolls: Path, value: int) -> str:
    if not is_counter_seed(value):
        raise ValueError("--set must be a 10-digit counter seed such as 2026111806")
    current = load_floor(rolls)
    if current is not None and value < current:
        raise ValueError(f"refusing to lower the rolls floor: floor is {current}, --set was {value}")
    if current == value:
        return f"floor {value}"
    atomic_write_json(floor_beside(rolls), {"floor": value})
    return f"floor {value}"


def show_floor(rolls: Path) -> str:
    current = load_floor(rolls)
    if current is None:
        return "floor unset"
    return f"floor {current}"


def next_seed_value(text: str, floor: int | None) -> int:
    seeds = counter_seeds(text)
    highest = max(seeds) if seeds else None
    if highest is None and floor is None:
        raise ValueError(
            "no counter seed in rolls.jsonl and no rolls floor. "
            "Draws made outside the log need rolls floor --set N. "
            "Counter seeds are 10-digit ints (the 202611xxxx series). Roller lines are ignored."
        )
    base = highest if highest is not None else floor
    if floor is not None and base is not None:
        base = max(base, floor)
    assert base is not None
    return base + 1


def peek_seeds(path: Path, count: int) -> list[int]:
    """Return the next seeds. Reads the log and the floor beside it. Writes nothing."""
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("--n must be a positive integer")
    start = next_seed_value(read_rolls(path), load_floor(path))
    return list(range(start, start + count))


def format_seeds(seeds: list[int]) -> str:
    return "\n".join(str(seed) for seed in seeds)


def _order_record(obj: dict) -> dict:
    ordered = {key: obj[key] for key in ROLL_KEYS if key in obj}
    for key, value in obj.items():
        if key not in ordered:
            ordered[key] = value
    return ordered


def _check_seed_allowed(text: str, seed: int, floor: int | None) -> None:
    if seed in logged_seeds(text):
        raise ValueError(f"refusing seed {seed}: it is already in {ROLLS_NAME}")
    if is_counter_seed(seed):
        nxt = next_seed_value(text, floor)
        if seed < nxt:
            raise ValueError(f"refusing seed {seed}: it is below next {nxt}")


def _locked_update(path: Path, build) -> dict:
    """Hold an exclusive lock, build one line from the current log, and write it once."""
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            chunks = []
            while True:
                buf = os.read(fd, 1 << 16)
                if not buf:
                    break
                chunks.append(buf)
            text = b"".join(chunks).decode("utf-8")
            floor = load_floor(path)
            ordered = _order_record(build(text, floor))
            seed = _seed_int(ordered.get("seed"))
            if seed is None:
                raise ValueError("a roll line needs a seed")
            _check_seed_allowed(text, seed, floor)
            data = (json.dumps(ordered, ensure_ascii=False) + "\n").encode("utf-8")
            if text and not text.endswith("\n"):
                data = b"\n" + data
            while data:
                wrote = os.write(fd, data)
                if wrote <= 0:
                    raise OSError(f"short write to {path}")
                data = data[wrote:]
            return ordered
        except Exception:
            if not existed and os.fstat(fd).st_size == 0:
                path.unlink(missing_ok=True)
            raise
    finally:
        if fd >= 0:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


def append_record(path: Path, record: dict) -> dict:
    """Append one JSON line. The lock covers the seed check and the single write."""
    return _locked_update(path, lambda _text, _floor: record)


def roll_and_append(path: Path, *, kind: str, cycle: int, nation: str, basis: int, parts: dict, target: str | None) -> dict:
    """Draw the next counter seed under the lock, roll under, and append one line."""

    def build(text: str, floor: int | None) -> dict:
        seed = next_seed_value(text, floor)
        rolled, outcome = roll_under(seed, basis)
        return build_roll_line(
            kind=kind,
            cycle=cycle,
            nation=nation,
            basis=basis,
            parts=parts,
            seed=seed,
            roll=rolled,
            outcome=outcome,
            target=target,
        )

    return _locked_update(path, build)


def _parts(raw: str | None) -> dict:
    if raw in (None, ""):
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as err:
        raise ValueError("--parts must be a JSON object") from err
    if not isinstance(value, dict):
        raise ValueError("--parts must be a JSON object")
    return value


def build_roll_line(
    *,
    kind: str,
    cycle: int,
    nation: str,
    basis: int,
    parts: dict,
    seed: int,
    roll: int,
    outcome: str,
    target: str | None = None,
) -> dict:
    if not str(kind).strip():
        raise ValueError("--type is required")
    if not str(nation).strip():
        raise ValueError("--nation is required")
    if not str(outcome).strip():
        raise ValueError("--outcome is required")
    line = {
        "type": str(kind).strip(),
        "cycle": _whole(cycle, "--cycle"),
        "nation": str(nation).strip(),
    }
    if target not in (None, ""):
        line["target"] = str(target).strip()
    line["basis"] = _whole(basis, "--basis")
    line["parts"] = parts
    line["seed"] = _whole(seed, "--seed")
    if not is_counter_seed(line["seed"]):
        raise ValueError("--seed must be a 10-digit counter seed (202611xxxx), not a Roller entropy seed")
    line["roll"] = _whole(roll, "--roll")
    line["outcome"] = str(outcome).strip()
    return line


def roll_under(seed: int, basis: int) -> tuple[int, str]:
    """Match the GM scripts: Random(seed).randint(1, 100), pass on roll <= basis."""
    roll = random.Random(_whole(seed, "seed")).randint(1, 100)
    outcome = "pass" if roll <= _whole(basis, "--basis") else "fail"
    return roll, outcome


def parse_from_json(raw: str) -> dict:
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as err:
        raise ValueError("--from-json must be one JSON object") from err
    if not isinstance(obj, dict):
        raise ValueError("--from-json must be one JSON object")
    if not str(obj.get("type") or "").strip():
        raise ValueError("--from-json needs a type")
    if _seed_int(obj.get("seed")) is None:
        raise ValueError("--from-json needs a seed")
    for key in ("cycle", "basis", "seed", "roll"):
        if key not in obj:
            continue
        whole = _seed_int(obj[key]) if key == "seed" else None
        if key == "seed" and whole is not None:
            obj[key] = whole
            continue
        if isinstance(obj[key], str) and obj[key].strip().lstrip("-").isdigit():
            obj[key] = int(obj[key].strip())
    if "parts" in obj and not isinstance(obj["parts"], dict):
        raise ValueError("--from-json parts must be an object")
    return _order_record(obj)


def _blank_stage(name: str) -> dict:
    return {
        "exit_code": None,
        "finished": None,
        "fingerprints": {},
        "message": "",
        "name": name,
        "names": None,
        "seeds": None,
        "snapshots": [],
        "started": None,
        "status": "pending",
        "stderr_log": None,
        "stdout_log": None,
    }


def _run_dir(ledger: Path, run_id: str) -> Path:
    if not RUN_ID_RE.match(run_id):
        raise ValueError(f"run id {run_id!r} is not a ledger run name")
    return ledger / "runs" / run_id


def _state_path(ledger: Path, run_id: str) -> Path:
    return _run_dir(ledger, run_id) / STATE_NAME


def load_state(ledger: Path, run_id: str) -> dict:
    path = _state_path(ledger, run_id)
    if not path.is_file():
        raise ValueError(f"run not found: {run_id}")
    return _load_json(path)


def save_state(ledger: Path, state: dict) -> None:
    state["updated"] = _now()
    atomic_write_json(_state_path(ledger, state["run_id"]), state)


def _stage_row(state: dict, name: str) -> dict:
    for row in state["stages"]:
        if row["name"] == name:
            return row
    raise ValueError(f"no stage {name} in run {state['run_id']}")


def new_run_id(mode: str, cycle: int, season: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    token = uuid.uuid4().hex[:4]
    raw = f"{mode}-c{cycle}-{season}-{stamp}-{token}"
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-")
    return cleaned or f"run-{token}"


def _render(template: str, values: dict[str, str]) -> str:
    text = template
    for key in TEMPLATE_KEYS:
        text = text.replace("{" + key + "}", values.get(key, ""))
    return text


def _values(state: dict, seed_base: str, nation: str = "") -> dict[str, str]:
    return {
        "cycle": str(state["cycle"]),
        "season": str(state["season"]),
        "seed_base": seed_base,
        "ledger": str(state["ledger"]),
        "run_dir": str(state["run_dir"]),
        "nation": nation,
    }


def _looks_like_path(arg: str) -> bool:
    if arg.startswith("-"):
        return False
    return "/" in arg or "\\" in arg


def _check_paths(root: Path, cwd: Path | None, argv: list[str], writes: list[Path], extra: list[Path]) -> None:
    if cwd is not None:
        refuse_outside(cwd, root, "cwd")
    for arg in argv:
        if not _looks_like_path(arg):
            continue
        candidate = Path(arg)
        if not candidate.is_absolute() and cwd is not None:
            candidate = cwd / candidate
        refuse_outside(candidate, root, "path")
    for path in writes:
        refuse_outside(path, root, "writes path")
    for path in extra:
        refuse_outside(path, root, "path")


def count_data_rows(path: Path) -> int:
    """Count non-empty CSV records after the header. One seed per data row."""
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.reader(handle))
    count = 0
    for row in rows[1:]:
        if any(str(cell).strip() for cell in row):
            count += 1
    return count


def new_counter_seeds(before: str, after: str) -> tuple[list[int], bool]:
    """Return (counter seeds on the appended suffix, rewritten).

    The runner does not write rolls.jsonl. A rewritten file is a mismatch.
    """
    if after.startswith(before):
        return counter_seeds(after[len(before):]), False
    return counter_seeds(after), True


def fingerprint(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fingerprints(paths: list[str]) -> dict[str, str | None]:
    return {path: fingerprint(Path(path)) for path in paths}


def _fingerprints_match(row: dict) -> bool:
    recorded = row.get("fingerprints") or {}
    current = _fingerprints(list(recorded))
    return current == recorded


def _resolve_write(template: str, values: dict[str, str], cwd: Path | None) -> Path:
    text = _render(template, values)
    path = Path(text)
    if not path.is_absolute() and cwd is not None:
        path = cwd / path
    return path.expanduser().resolve()


def _is_placeholder(value) -> bool:
    """A null or PLACEHOLDER config value is not passed to the script."""
    if value is None:
        return True
    if not isinstance(value, str):
        return True
    text = value.strip()
    if not text or text.casefold() in {"null", "none", "placeholder"}:
        return True
    return "PLACEHOLDER" in text


def _drop_placeholder_options(argv: list) -> list[str]:
    """Drop ``--flag <placeholder>`` pairs. Positional script paths stay."""
    kept: list[str] = []
    index = 0
    while index < len(argv):
        item = argv[index]
        if isinstance(item, str) and item.startswith("--") and index + 1 < len(argv) and _is_placeholder(argv[index + 1]):
            index += 2
            continue
        if _is_placeholder(item):
            index += 1
            continue
        kept.append(str(item))
        index += 1
    return kept


def _prepare_argv(argv: list, values: dict[str, str]) -> list[str]:
    rendered = []
    for item in argv:
        if item is None:
            rendered.append(None)
        else:
            rendered.append(_render(str(item), values))
    return _drop_placeholder_options(rendered)


def _substitute_argv(argv: list[str], values: dict[str, str]) -> list[str]:
    return _prepare_argv(argv, values)


class _Stop(Exception):
    def __init__(self, outcome: str) -> None:
        super().__init__(outcome)
        self.outcome = outcome


def _snapshot(row: dict, writes: list[Path], run_dir: Path) -> None:
    folder = run_dir / "snapshots" / row["name"]
    folder.mkdir(parents=True, exist_ok=True)
    manifest = []
    for index, src in enumerate(writes):
        existed = src.is_file()
        dest = None
        if existed:
            dest_path = folder / f"{index:02d}-{src.name}"
            shutil.copy2(src, dest_path)
            dest = str(dest_path)
        manifest.append({"existed": existed, "path": str(src), "snapshot": dest})
    row["snapshots"] = manifest
    atomic_write_json(folder / "manifest.json", {"files": manifest})
    print(f"snapshot {len(manifest)} file(s) for {row['name']}")


def _classify(stage: dict, code: int, output: str) -> tuple[str, str]:
    if code in stage["ok_exit_codes"]:
        return "done", ""
    branch = stage["exit_branches"].get(str(code))
    if branch:
        return "failed", f"exit {code}: {branch}"
    for pattern in stage["skip_exit_patterns"]:
        if re.search(pattern, output):
            return "skipped", f"exit {code} matched skip pattern {pattern!r}"
    return "failed", f"exit {code}"


def _tail(text: str, limit: int = 30) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    shown = lines[-limit:]
    return "\n".join(shown)


def _run_argv(argv: list[str], cwd: Path | None, stdout_path: Path, stderr_path: Path) -> int:
    proc = subprocess.run(
        argv,
        cwd=None if cwd is None else str(cwd),
        capture_output=True,
        text=True,
        errors="replace",
    )
    stdout_path.write_text(proc.stdout or "", encoding="utf-8")
    stderr_path.write_text(proc.stderr or "", encoding="utf-8")
    return int(proc.returncode)


def _rolls_file(state: dict) -> Path:
    return Path(state["rolls_log"])


def _seed_source_path(state: dict, source: str) -> Path:
    path = Path(source).expanduser()
    if not path.is_absolute():
        path = Path(state["ledger"]) / path
    return path.resolve()


def _prepare_seed(stage: dict, state: dict, ledger: Path, dry_run: bool) -> tuple[str, int | None, str]:
    """Return seed_base text, expected row count (None when counted from new lines), and the log text before."""
    chosen = stage["argv"] if not dry_run else (stage["dry_argv"] or [])
    joined = " ".join("" if item is None else str(item) for item in chosen)
    needs_token = "{seed_base}" in joined
    if dry_run and not needs_token:
        return "", None, ""
    if not stage["seeded"] and not needs_token:
        return "", None, ""
    rolls_path = _rolls_file(state)
    before = read_rolls(rolls_path)
    seed_base = str(next_seed_value(before, load_floor(rolls_path)))
    if dry_run or not stage["seeded"]:
        return seed_base, None, before
    source = _render(str(stage["seed_rows_from"]), _values(state, seed_base))
    if source == "count_new_rolls":
        return seed_base, None, before
    path = _seed_source_path(state, source)
    refuse_outside(path, Path(state["root"]), "seed_rows_from")
    if not path.is_file():
        raise ValueError(f"{stage['name']} seed file not found: {path}")
    return seed_base, count_data_rows(path), before


def _seed_list(seeds: list[int]) -> str:
    if not seeds:
        return "none"
    return ", ".join(str(seed) for seed in seeds)


def _finish_seeds(stage: dict, state: dict, row: dict, ledger: Path, *, seed_base: str, expected: int | None, before: str, status: str) -> str:
    """The new counter seeds must be exactly the seeds handed out. The log is not rewritten."""
    del ledger
    if not stage["seeded"] or state["dry_run"]:
        return status
    after = read_rolls(_rolls_file(state))
    found, rewritten = new_counter_seeds(before, after)
    base = int(seed_base)
    source = _render(str(stage["seed_rows_from"]), _values(state, seed_base))
    if source == "count_new_rolls":
        wanted = list(range(base, base + len(found)))
    else:
        wanted = [] if expected is None else list(range(base, base + expected))
    row["seeds"] = {"actual": found, "expected": wanted, "seed_base": base}
    if rewritten:
        row["message"] = (
            f"SEED MISMATCH {stage['name']}: {ROLLS_NAME} was rewritten. It is append-only and was not rolled back."
        )
        print(row["message"])
        return "failed"
    if status != "done":
        if found:
            extra = (
                f"{stage['name']} appended counter seeds {_seed_list(found)} before it stopped. "
                f"{ROLLS_NAME} was not rolled back."
            )
            row["message"] = (row["message"] + " " + extra).strip()
            print(extra)
        return status
    if sorted(found) != sorted(wanted) or len(found) != len(wanted):
        row["message"] = (
            f"SEED MISMATCH {stage['name']}: expected seeds {_seed_list(wanted)}. "
            f"{ROLLS_NAME} has {_seed_list(found)}. "
            "The log is the seed source and was not rolled back."
        )
        print(row["message"])
        return "failed"
    return status


def _csv_column(path: Path, column: str) -> list[str]:
    import name_key

    if not path.is_file():
        raise ValueError(f"foreach file not found: {path}")
    rows = name_key.read_table(path)
    if not rows:
        raise ValueError(f"{path.name} is empty")
    header = [name_key.header_key(cell) for cell in rows[0]]
    key = name_key.header_key(column)
    if key not in header:
        raise ValueError(f"{path.name} is missing {column}")
    index = header.index(key)
    found = []
    seen: set[str] = set()
    for row in rows[1:]:
        if index >= len(row):
            continue
        value = row[index].strip()
        if not value or value.casefold() in seen:
            continue
        seen.add(value.casefold())
        found.append(value)
    return found


def _name_labels(value: str) -> set[str]:
    import name_key

    text = str(value).strip()
    return {text.casefold(), name_key.normalize_name(text)}


def _nation_slug(name: str, index: int) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-") or "nation"
    return f"{index:02d}-{cleaned}"[:80]


def _write_combined(folder: Path, order: list[str], records: dict) -> Path:
    parts = []
    for nation in order:
        record = records.get(nation) or {}
        header = f"## {nation}"
        if record.get("status") == "skipped":
            parts.append(header + "\n" + str(record.get("message") or "") + "\n")
            continue
        text = ""
        log = record.get("stdout_log")
        if log and Path(log).is_file():
            text = Path(log).read_text(encoding="utf-8")
        parts.append(header + "\n" + text)
        if text and not text.endswith("\n"):
            parts.append("\n")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "combined.txt"
    path.write_text("".join(parts), encoding="utf-8")
    return path


def _fail_foreach(stage: dict, row: dict, err: ValueError) -> None:
    row["status"] = "failed"
    row["started"] = row["started"] or _now()
    row["finished"] = _now()
    row["message"] = str(err)
    print(f"stage {stage['name']}: failed")
    print(row["message"])
    raise _Stop("failed") from err


def _csv_header(path: Path) -> list[str]:
    import name_key

    if not path.is_file():
        return []
    rows = name_key.read_table(path)
    if not rows:
        return []
    return [name_key.header_key(cell) for cell in rows[0]]


def _csv_is_nation_map(path: Path) -> bool:
    header = _csv_header(path)
    return "nation_name" in header and "sheet_id" in header


def _table_dicts(path: Path) -> list[dict]:
    import name_key

    if not path.is_file():
        raise ValueError(f"foreach file not found: {path}")
    rows = name_key.read_table(path)
    if not rows:
        raise ValueError(f"{path.name} is empty")
    header = [name_key.header_key(cell) for cell in rows[0]]
    if "nation_name" not in header or "sheet_id" not in header:
        raise ValueError(f"{path.name} needs nation_name and sheet_id")
    found = []
    for record in rows[1:]:
        item = {key: (record[index].strip() if index < len(record) else "") for index, key in enumerate(header)}
        if any(item.values()):
            found.append(item)
    return found


def _column_keys(path: Path, column: str) -> set[str]:
    keys: set[str] = set()
    for cell in _csv_column(path, column):
        keys |= _name_labels(cell)
    return keys


def _expand_alias_keys(keys: set[str], aliases: dict[str, str]) -> set[str]:
    """A starting_armies cell that is an alias also counts as the nation it names."""
    import name_key

    expanded = set(keys)
    for alias_key, canonical in aliases.items():
        if alias_key not in expanded:
            continue
        target = name_key.canonical_nation_name(canonical, aliases)
        expanded |= _name_labels(canonical)
        expanded |= _name_labels(target)
    return expanded


def _plan_map_nations(
    rows: list[dict],
    key: str,
    required: list,
    excluded: set[str],
    aliases: dict[str, str] | None = None,
) -> list[dict]:
    """Keep a map row when its nation_name, sheet_id, or alias is in each required column.

    sheet_id passes that cell. nation_name passes the canonical nation name,
    which is the map cell unless name_aliases.csv renames it.
    """
    import name_key

    aliases = aliases or {}
    planned = []
    seen: set[str] = set()
    for record in rows:
        labels: set[str] = set()
        if record.get("nation_name"):
            labels |= _name_labels(record["nation_name"])
        if record.get("sheet_id"):
            labels |= _name_labels(record["sheet_id"])
        if labels & excluded:
            continue
        raw = str(record.get(key) or "").strip()
        if key == "nation_name" and raw:
            raw = name_key.canonical_nation_name(raw, aliases)
        token = raw or str(record.get("nation_name") or "").strip() or str(record.get("sheet_id") or "").strip()
        if key == "nation_name" and token:
            token = name_key.canonical_nation_name(token, aliases)
        if not token:
            continue
        fold = token.casefold()
        if fold in seen:
            continue
        seen.add(fold)
        missing = next((filename for filename, keys in required if not (labels & keys)), None)
        if missing:
            planned.append({"name": token, "skip": f"skipped: no {missing} row"})
        elif not raw:
            planned.append({"name": token, "skip": f"skipped: no {key}"})
        else:
            passed = raw
            if key == "nation_name":
                passed = name_key.canonical_nation_name(raw, aliases)
            planned.append({"name": passed, "skip": None})
    return planned


def _execute_foreach(stage: dict, state: dict, row: dict, root: Path, argv_template: list, dry_run: bool) -> None:
    """Run argv once per name. Failures are collected. Resume repeats failed and unrun names."""
    spec = stage["foreach"]
    values = _values(state, "")
    source = _seed_source_path(state, _render(spec["path"], values))
    refuse_outside(source, root, "foreach path")
    excluded: set[str] = set()
    for item in spec["exclude"]:
        excluded |= _name_labels(item)
    required = []
    try:
        import name_key

        config_path = Path(state["config_path"]) if state.get("config_path") else None
        alias_paths = name_alias_paths(
            Path(state["ledger"]),
            Path(state.get("specials_ledger") or state["ledger"]),
            root,
            config_path,
        )
        alias_map = name_key.read_name_alias_map(alias_paths)

        def _required_keys(path: Path, column: str) -> set[str]:
            keys = _column_keys(path, column)
            if path.name == "starting_armies.csv":
                return _expand_alias_keys(keys, alias_map)
            return keys

        if spec.get("source") == "nation_id_map":
            armies = Path(state.get("specials_ledger") or state["ledger"]) / "starting_armies.csv"
            refuse_outside(armies, root, "foreach path")
            required.append((armies.name, _required_keys(armies, "nation")))
        else:
            for item in spec["require_in"]:
                path = _seed_source_path(state, _render(item["path"], values))
                refuse_outside(path, root, "foreach path")
                required.append((path.name, _required_keys(path, item["column"])))
        use_map = spec.get("source") == "nation_id_map" or bool(spec.get("require_in") and _csv_is_nation_map(source))
        if use_map:
            key = spec.get("key") or spec.get("column") or "sheet_id"
            planned = _plan_map_nations(_table_dicts(source), key, required, excluded, alias_map)
            if dry_run:
                matched = sum(1 for item in planned if not item["skip"])
                print(f"dry-run: {matched} nations matched")
            names = [item["name"] for item in planned]
            skip_for = {item["name"]: item["skip"] for item in planned if item["skip"]}
        else:
            names = _csv_column(source, spec["column"])
            skip_for = {}
    except ValueError as err:
        _fail_foreach(stage, row, err)
    records = row.get("names") if isinstance(row.get("names"), dict) else {}
    folder = Path(state["run_dir"]) / "reports" / stage["name"]
    folder.mkdir(parents=True, exist_ok=True)
    cwd_text = stage["cwd"]
    cwd = Path(_render(cwd_text, values)).expanduser() if cwd_text else Path(state["ledger"])
    if not cwd.is_absolute():
        cwd = Path(state["ledger"]) / cwd
    cwd = cwd.resolve()
    refuse_outside(cwd, root, "cwd")
    if not dry_run and stage["writes"] and not row.get("snapshots"):
        write_paths = [_resolve_write(item, values, cwd) for item in stage["writes"]]
        for path in write_paths:
            refuse_outside(path, root, "writes path")
        _snapshot(row, write_paths, Path(state["run_dir"]))
        row["fingerprints"] = _fingerprints([str(path) for path in write_paths])
    if not cwd.is_dir():
        row["status"] = "failed"
        row["started"] = row["started"] or _now()
        row["finished"] = _now()
        row["message"] = f"cwd does not exist: {cwd}"
        print(f"stage {stage['name']}: failed")
        print(row["message"])
        raise _Stop("failed")
    row["started"] = row["started"] or _now()
    failed: list[str] = []
    considered: list[str] = []
    for index, nation in enumerate(names):
        if not use_map and _name_labels(nation) & excluded:
            continue
        considered.append(nation)
        if use_map:
            message = skip_for.get(nation)
        else:
            missing = next((filename for filename, keys in required if not (_name_labels(nation) & keys)), None)
            message = f"skipped: no {missing} row" if missing else None
        if message:
            records[nation] = {"exit_code": None, "message": message, "status": "skipped", "stderr_log": None, "stdout_log": None}
            print(f"{stage['name']} {nation}: {message}")
            continue
        prior = records.get(nation) or {}
        if prior.get("status") == "done":
            print(f"{stage['name']} {nation}: skip (done)")
            continue
        nation_values = _values(state, "", nation)
        argv = _prepare_argv(argv_template, nation_values)
        slug = _nation_slug(nation, index)
        stdout_path = Path(prior["stdout_log"]) if prior.get("stdout_log") else folder / f"{slug}.stdout"
        stderr_path = Path(prior["stderr_log"]) if prior.get("stderr_log") else folder / f"{slug}.stderr"
        stdout_path.parent.mkdir(parents=True, exist_ok=True)
        code = _run_argv(argv, cwd, stdout_path, stderr_path)
        output = stdout_path.read_text(encoding="utf-8") + "\n" + stderr_path.read_text(encoding="utf-8")
        status, message = _classify(stage, code, output)
        records[nation] = {
            "exit_code": code,
            "message": message,
            "status": "done" if status == "done" else "failed",
            "stderr_log": str(stderr_path),
            "stdout_log": str(stdout_path),
        }
        if status == "skipped":
            records[nation]["status"] = "skipped"
            print(f"{stage['name']} {nation}: skipped")
            if message:
                print(message)
            continue
        if status != "done":
            failed.append(nation)
            print(f"{stage['name']} {nation}: failed" + (f" (exit {code})" if code is not None else ""))
            if message:
                print(message)
            continue
        print(f"{stage['name']} {nation}: done (exit {code})")
        if stage["kind"] == "report":
            report_text = stdout_path.read_text(encoding="utf-8").rstrip()
            if report_text:
                print(report_text)
    row["names"] = records
    combined = _write_combined(folder, considered, records)
    row["stdout_log"] = str(combined)
    row["finished"] = _now()
    if failed:
        detail = []
        for nation in failed:
            item = records[nation]
            bit = f"{nation} (exit {item['exit_code']}"
            if item.get("message"):
                bit += f": {item['message']}"
            detail.append(bit + ")")
        row["status"] = "failed"
        row["exit_code"] = records[failed[0]].get("exit_code")
        row["message"] = "failed nations: " + ", ".join(detail)
        print(f"stage {stage['name']}: failed")
        print(row["message"])
        raise _Stop("failed")
    row["status"] = "done"
    row["exit_code"] = 0
    skipped = [nation for nation in considered if (records.get(nation) or {}).get("status") == "skipped"]
    row["message"] = "" if not skipped else "skipped nations: " + ", ".join(skipped)
    _record_stage_output(row, combined.read_text(encoding="utf-8"), [], state["run_dir"], int(state["cycle"]))
    print(f"stage {stage['name']}: done")
    if row["message"]:
        print(row["message"])


def _execute_stage(stage: dict, state: dict, ledger: Path, root: Path, confirm: str | None) -> None:
    row = _stage_row(state, stage["name"])
    if row["status"] in DONE_STATUSES:
        if row["status"] == "done" and not _fingerprints_match(row):
            print(f"WARNING stage {stage['name']} writes changed since it was marked done. Re-running it.")
            row["status"] = "pending"
            if stage.get("foreach"):
                row["names"] = {}
        else:
            print(f"stage {stage['name']}: skip ({row['status']}, fingerprints match)" if row["status"] == "done" else f"stage {stage['name']}: skip ({row['status']})")
            return
    if stage["kind"] == "manual":
        values = _values(state, "")
        instructions = _render(stage["manual_instructions"], values).strip() or "(no instructions)"
        if state["dry_run"]:
            row["status"] = "skipped"
            row["started"] = row["started"] or _now()
            row["finished"] = _now()
            row["message"] = "dry-run: manual stage not run. " + instructions
            print(f"stage {stage['name']}: skipped")
            print(row["message"])
            return
        if confirm == stage["name"] and row["status"] == "waiting_manual":
            row["status"] = "done"
            row["finished"] = _now()
            row["message"] = "confirmed by GM"
            print(f"stage {stage['name']}: done (confirmed)")
            return
        row["status"] = "waiting_manual"
        row["started"] = row["started"] or _now()
        row["finished"] = _now()
        row["message"] = instructions
        print(f"stage {stage['name']}: waiting_manual")
        print(instructions)
        print(f"resume: python3 tools/nb.py npc run --resume {state['run_id']} --confirm {stage['name']}")
        raise _Stop("waiting_manual")

    dry_run = bool(state["dry_run"])
    if dry_run:
        argv_template = stage["dry_argv"]
        if not argv_template:
            row["status"] = "skipped"
            row["started"] = _now()
            row["finished"] = _now()
            row["message"] = "dry-run: no dry-run and no read-only alternative; skipped"
            print(f"stage {stage['name']}: skipped")
            print(row["message"])
            return
    else:
        argv_template = stage["argv"]

    if stage.get("foreach"):
        _execute_foreach(stage, state, row, root, argv_template, dry_run)
        return

    try:
        seed_base, expected, before = _prepare_seed(stage, state, ledger, dry_run)
    except ValueError as err:
        row["status"] = "failed"
        row["started"] = _now()
        row["finished"] = _now()
        row["message"] = str(err)
        print(f"stage {stage['name']}: failed")
        print(row["message"])
        raise _Stop("failed") from err

    values = _values(state, seed_base)
    cwd_text = stage["cwd"]
    cwd = Path(_render(cwd_text, values)).expanduser() if cwd_text else Path(state["ledger"])
    if not cwd.is_absolute():
        cwd = Path(state["ledger"]) / cwd
    cwd = cwd.resolve()
    argv = _substitute_argv(argv_template, values)
    writes = [_resolve_write(item, values, cwd) for item in stage["writes"]]
    extras = [Path(state["rolls_log"])]
    source = stage["seed_rows_from"]
    if stage["seeded"] and source and _render(str(source), values) != "count_new_rolls":
        extras.append(_seed_source_path(state, _render(str(source), values)))
    _check_paths(root, cwd, argv, writes, extras)
    if not cwd.is_dir():
        row["status"] = "failed"
        row["started"] = _now()
        row["finished"] = _now()
        row["message"] = f"cwd does not exist: {cwd}"
        print(f"stage {stage['name']}: failed")
        print(row["message"])
        raise _Stop("failed")

    row["started"] = _now()
    if not dry_run and writes and not row.get("snapshots"):
        _snapshot(row, writes, Path(state["run_dir"]))
    log_dir = Path(state["run_dir"]) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = log_dir / f"{stage['name']}.stdout"
    stderr_path = log_dir / f"{stage['name']}.stderr"
    code = _run_argv(argv, cwd, stdout_path, stderr_path)
    output = stdout_path.read_text(encoding="utf-8") + "\n" + stderr_path.read_text(encoding="utf-8")
    status, message = _classify(stage, code, output)
    row["exit_code"] = code
    row["stdout_log"] = str(stdout_path)
    row["stderr_log"] = str(stderr_path)
    row["message"] = message
    status = _finish_seeds(
        stage,
        state,
        row,
        ledger,
        seed_base=seed_base or "0",
        expected=expected,
        before=before,
        status=status,
    )
    row["status"] = status
    row["finished"] = _now()
    row["fingerprints"] = _fingerprints([str(path) for path in writes])
    _record_stage_output(row, stdout_path.read_text(encoding="utf-8"), argv, state["run_dir"], int(state["cycle"]))
    print(f"stage {stage['name']}: {status}" + (f" (exit {code})" if code is not None else ""))
    if message:
        print(message)
    if stage["kind"] == "report":
        report_text = stdout_path.read_text(encoding="utf-8").rstrip()
        if report_text:
            print(report_text)
    if status == "failed":
        tail = _tail(stderr_path.read_text(encoding="utf-8"))
        if tail and tail not in message:
            print(tail)
        raise _Stop("failed")


def _is_economy_stage(name: str) -> bool:
    folded = str(name).casefold()
    return folded in {"npc_economy_step", "economy"} or folded.endswith("_economy_step") or "economy_step" in folded


def _is_growth_stage(name: str) -> bool:
    folded = str(name).casefold()
    return folded in GROWTH_STAGE_NAMES or folded.endswith("_growth")


def _blank_output() -> dict:
    return {"activity": [], "growth": [], "growth_mentioned": False}


def _truthy_flag(value) -> bool:
    if value is True or value == 1:
        return True
    if isinstance(value, str):
        return value.strip().casefold() in {"1", "y", "yes", "true", "t"}
    return False


def _activity_flags(value) -> dict[str, bool]:
    flags = {"spend": False, "research": False, "builds": False}
    if value is True or value == 1 or (isinstance(value, str) and value.strip().casefold() in {"1", "true", "yes", "y", "active"}):
        flags["spend"] = True
        return flags
    parts: list[str] = []
    if isinstance(value, str):
        parts = [part.strip().casefold() for part in re.split(r"[,/\s]+", value) if part.strip()]
    elif isinstance(value, list):
        parts = [str(part).strip().casefold() for part in value]
    for part in parts:
        if part == "active":
            flags["spend"] = True
        elif part in flags:
            flags[part] = True
    return flags


def _named_activity(obj: dict) -> dict | None:
    name = obj.get("name") if isinstance(obj.get("name"), str) else obj.get("nation")
    if not isinstance(name, str) or not name.strip():
        return None
    flags = {"spend": False, "research": False, "builds": False}
    for key in flags:
        if key in obj and _truthy_flag(obj[key]):
            flags[key] = True
    if "activity" in obj:
        extra = _activity_flags(obj["activity"])
        for key in flags:
            flags[key] = flags[key] or extra[key]
    if _truthy_flag(obj.get("active")):
        flags["spend"] = True
    if not any(flags.values()):
        return None
    return {"name": name.strip(), "spend": flags["spend"], "research": flags["research"], "builds": flags["builds"]}


def _absorb_object(payload: dict, obj: dict, cycle: int) -> None:
    if not isinstance(obj, dict):
        return
    if "cycle" in obj and obj["cycle"] not in (None, ""):
        try:
            if int(obj["cycle"]) != int(cycle):
                return
        except (TypeError, ValueError):
            return
    if "nations" in obj and isinstance(obj["nations"], list):
        for item in obj["nations"]:
            if not isinstance(item, dict):
                continue
            activity = _named_activity(item)
            if activity:
                payload["activity"].append(activity)
            if _truthy_flag(item.get("growth")):
                name = item.get("name") if isinstance(item.get("name"), str) else item.get("nation")
                if isinstance(name, str) and name.strip():
                    payload["growth"].append(name.strip())
                    payload["growth_mentioned"] = True
    activity = _named_activity(obj)
    if activity and "nations" not in obj:
        payload["activity"].append(activity)
    if "growth" in obj:
        payload["growth_mentioned"] = True
        growth = obj["growth"]
        if isinstance(growth, str) and growth.strip():
            payload["growth"].append(growth.strip())
        elif isinstance(growth, list):
            for item in growth:
                if isinstance(item, str) and item.strip():
                    payload["growth"].append(item.strip())
                elif isinstance(item, dict):
                    name = item.get("name") if isinstance(item.get("name"), str) else item.get("nation")
                    if isinstance(name, str) and name.strip():
                        payload["growth"].append(name.strip())


def _json_objects(text: str) -> list[dict]:
    stripped = text.strip()
    if stripped:
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict):
            return [obj]
    found = []
    for line in text.splitlines():
        piece = line.strip()
        if not (piece.startswith("{") and piece.endswith("}")):
            continue
        try:
            obj = json.loads(piece)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            found.append(obj)
    if found:
        return found
    start = text.find("{")
    end = text.rfind("}")
    if 0 <= start < end:
        try:
            obj = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict):
            return [obj]
    return []


def _split_activity_line(body: str) -> tuple[str, dict[str, bool]] | None:
    parts = body.strip().split()
    kinds: list[str] = []
    while parts:
        token = parts[-1].strip(",").casefold()
        if token in {"spend", "research", "builds", "active"}:
            kinds.append(token)
            parts.pop()
            continue
        break
    if not kinds or not parts:
        return None
    name = " ".join(parts).strip().strip(",")
    if not name:
        return None
    flags = {"spend": False, "research": False, "builds": False}
    for kind in kinds:
        if kind == "active":
            flags["spend"] = True
        else:
            flags[kind] = True
    return name, flags


def _absorb_text(payload: dict, text: str, cycle: int) -> None:
    for obj in _json_objects(text):
        _absorb_object(payload, obj, cycle)
    for line in text.splitlines():
        piece = line.strip()
        activity = re.match(r"(?i)^activity\s*:\s*(.+)$", piece)
        if activity:
            parsed = _split_activity_line(activity.group(1))
            if parsed:
                name, flags = parsed
                payload["activity"].append({"name": name, **flags})
            continue
        growth = re.match(r"(?i)^growth(?:\s+(?:planned|applied))?\s*:\s*(.*)$", piece)
        if growth:
            payload["growth_mentioned"] = True
            name = growth.group(1).strip()
            if name:
                payload["growth"].append(name)


def _record_stage_output(row: dict, text: str, argv: list[str], run_dir: str, cycle: int) -> None:
    """Keep the stage's planned or applied activity for the closing gates."""
    payload = _blank_output()
    _absorb_text(payload, text or "", cycle)
    run_root = Path(run_dir).resolve()
    seen: set[Path] = set()
    for arg in argv:
        path = Path(str(arg)).expanduser()
        if path.suffix.lower() != ".json":
            continue
        try:
            resolved = path.resolve()
            resolved.relative_to(run_root)
        except ValueError:
            continue
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        try:
            obj = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        _absorb_object(payload, obj, cycle)
    row["recorded_output"] = payload


def _names_match(left: str, right: str) -> bool:
    import name_key

    if left.casefold().strip() == right.casefold().strip():
        return True
    return name_key.normalize_name(left) == name_key.normalize_name(right)


def _covered(name: str, others: list[str]) -> bool:
    return any(_names_match(name, other) for other in others)


def _allowlisted(name: str, allowlist: list[str]) -> bool:
    import name_key

    folded = {item.casefold().strip() for item in allowlist}
    normalised = {name_key.normalize_name(item) for item in allowlist}
    return name.casefold().strip() in folded or name_key.normalize_name(name) in normalised


def _specials_findings(report: dict) -> list[str]:
    """Every gap is a GM action. A missing file is not a reason to skip a special."""
    import npc_relations

    found: list[str] = []
    for name in report.get("missing_files") or []:
        found.append(f"missing file: {name}")
    for row in report.get("unknown") or []:
        found.append(f"unresolved name: {row.get('name')} ({row.get('where')})")
    for row in report.get("specials") or []:
        label = row["name"]
        if row.get("growth_due"):
            found.append(f"{label}: growth pass due")
        info = row.get("traits") or {}
        if info.get("sheet_missing"):
            found.append(f"{label}: trait sheet missing")
        elif info.get("sections") == 0:
            found.append(f"{label}: missing trait section")
        else:
            if info.get("wrong_class"):
                found.append(f"{label}: trait section is under {info['wrong_class']}")
            if info.get("duplicate"):
                found.append(f"{label}: trait section appears twice")
            trait_count = info.get("trait_count")
            weaknesses = info.get("weaknesses")
            if trait_count != npc_relations.TRAIT_COUNT or weaknesses != 1:
                found.append(
                    f"{label}: traits {trait_count}/{npc_relations.TRAIT_COUNT}, weakness {weaknesses}/1"
                )
            if info.get("unnamed"):
                found.append(f"{label}: a trait line has no name")
        armies = str(row.get("armies_line") or "")
        if row.get("armies_missing") or armies.startswith("Missing") or armies.startswith("starting_armies.csv missing"):
            found.append(f"{label}: {armies}")
        tech = str(row.get("tech_line") or "")
        if row.get("tech_missing") or tech.startswith("Missing") or tech.startswith("npc_tech.csv missing"):
            found.append(f"{label}: {tech}")
    return found


def _optional_file(ledger: Path, name: str) -> Path | None:
    candidate = ledger / name
    if candidate.is_file():
        return candidate
    return None


def _files_in(directory: Path, specs: tuple[tuple[str, str], ...]) -> tuple[dict[str, Path | None], list[str]]:
    paths: dict[str, Path | None] = {}
    missing: list[str] = []
    for key, filename in specs:
        candidate = directory / filename
        if candidate.is_file():
            paths[key] = candidate
        else:
            paths[key] = None
            missing.append(filename)
    return paths, missing


def _governing_economy(ledger: Path, state: dict | None) -> Path | None:
    """economy_state.csv opened at gate time.

    A finished live economy stage's writes path is the governing file. A dry
    run keeps the ledger copy and uses recorded stage output instead.
    """
    if state and not state.get("dry_run"):
        for definition in state.get("definitions") or []:
            if not _is_economy_stage(definition["name"]):
                continue
            try:
                row = _stage_row(state, definition["name"])
            except ValueError:
                continue
            if row.get("status") != "done":
                continue
            values = _values(state, "")
            cwd = None
            if definition.get("cwd"):
                cwd = Path(_render(str(definition["cwd"]), values)).expanduser()
                if not cwd.is_absolute():
                    cwd = Path(state["ledger"]) / cwd
            for item in definition.get("writes") or []:
                path = _resolve_write(str(item), values, cwd)
                if path.name == "economy_state.csv" and path.is_file():
                    return path
    candidate = Path(ledger) / "economy_state.csv"
    if candidate.is_file():
        return candidate
    return None


def _recorded_activity(state: dict | None) -> list[str]:
    if not state:
        return []
    names: list[str] = []
    for row in state.get("stages") or []:
        if row.get("status") != "done" or not _is_economy_stage(row.get("name") or ""):
            continue
        for item in (row.get("recorded_output") or {}).get("activity") or []:
            if item.get("spend") or item.get("research") or item.get("builds"):
                names.append(str(item["name"]))
    return names


def _growth_confirmation(state: dict | None) -> tuple[bool, list[str]]:
    """(confirm every due pass, named passes). A done growth stage is the plan."""
    if not state:
        return False, []
    done = [
        row
        for row in state.get("stages") or []
        if row.get("status") == "done" and _is_growth_stage(row.get("name") or "")
    ]
    if not done:
        return False, []
    if any(not (row.get("recorded_output") or {}).get("growth_mentioned") for row in done):
        return True, []
    names: list[str] = []
    for row in done:
        for item in (row.get("recorded_output") or {}).get("growth") or []:
            if isinstance(item, str) and item.strip():
                names.append(item.strip())
            elif isinstance(item, dict) and str(item.get("name") or "").strip():
                names.append(str(item["name"]).strip())
    return False, names


def _without_confirmed_growth(findings: list[str], confirm_all: bool, names: list[str]) -> tuple[list[str], list[str]]:
    confirmed: list[str] = []
    kept: list[str] = []
    for item in findings:
        if item.endswith(": growth pass due"):
            label = item[: -len(": growth pass due")]
            if confirm_all or _covered(label, names):
                confirmed.append(label)
                continue
        kept.append(item)
    return kept, confirmed


def _economy_activity_names(rows: list[dict], cycle: int) -> list[str]:
    names: list[str] = []
    for row in rows:
        row_cycle = row.get("cycle")
        if row_cycle is not None and int(row_cycle) != int(cycle):
            continue
        activity = row.get("activity") or {}
        if activity.get("spend") or activity.get("research") or activity.get("builds"):
            names.append(str(row["nation"]))
    return names


def evaluate_gates(
    ledger: Path,
    data_dir: Path,
    root: Path,
    cycle: int,
    season: str,
    allowlist: list[str],
    reconcile: dict | None = None,
    specials_dir: Path | None = None,
    config_path: Path | None = None,
    state: dict | None = None,
    traits_flag: str | None = None,
    waive_classes: list[str] | None = None,
) -> dict:
    import name_key
    import npc_ledger
    import npc_relations
    import private_ledger

    specials_root = specials_dir or ledger
    economy = _governing_economy(ledger, state)
    summary = npc_ledger.build_npc_report(
        ledger,
        data_dir,
        cycle,
        season,
        resources=_optional_file(ledger, "resources.csv"),
        tech=_optional_file(ledger, "npc_tech.csv"),
        economy=economy,
        buildings=_optional_file(ledger, "buildings-current.csv"),
        wars=_optional_file(ledger, "wars.csv"),
        root=root,
        specials=specials_root,
        config=config_path,
    )
    economy_rows = npc_ledger.parse_economy(economy) if economy is not None else []
    world = private_ledger.load_world(data_dir)
    resolver = name_key.load_resolver(ledger, data_dir, world=world, economy=economy)
    npc_ledger._attach_name_aliases(resolver, ledger, root, specials_root, config_path)
    classes = list(WAIVE_CLASSES if waive_classes is None else waive_classes)
    explicit = _explicit_relation_sheets(ledger, root, config_path)
    waiver = npc_relations.waiver_membership(
        ledger,
        resolver,
        specials_root,
        economy,
        economy_rows,
        explicit,
    )
    active = _economy_activity_names(economy_rows, int(cycle)) + _recorded_activity(state)
    detected = list(summary["summary"]["income_only"])
    post_step = [name for name in detected if _covered(name, active)]
    income_only = [name for name in detected if name not in post_step]
    class_waived = {"subject": [], "integrating": []}
    blocked = []
    for name in income_only:
        if _allowlisted(name, allowlist):
            continue
        matched = [
            klass
            for klass in WAIVE_CLASSES
            if klass in classes and npc_relations.membership_contains(waiver, klass, name, resolver)
        ]
        if matched:
            for klass in matched:
                class_waived[klass].append(name)
            continue
        blocked.append(name)
    personality_path, personality_note = npc_relations.personality_file(None, specials_root, ledger)
    missing = [] if personality_path is not None else [npc_relations.PERSONALITY_NAME]
    specials_paths, specials_missing = _files_in(specials_root, SPECIALS_FILES)
    missing.extend(specials_missing)
    traits_config = None
    if config_path is not None and Path(config_path).is_file():
        traits_config = configured_traits_path(ledger, Path(config_path))
    traits_path = resolve_traits_path(traits_flag, specials_root, ledger, root, traits_config)
    if traits_path is None:
        missing.append(npc_relations.TRAITS_NAME)
    specials = npc_relations.build_specials_report(
        ledger,
        data_dir,
        root,
        cycle,
        season,
        personalities=personality_path,
        growth=specials_paths["growth"],
        armies=specials_paths["armies"],
        tech=specials_paths["tech"],
        traits=traits_path,
        missing_files=missing,
        specials_ledger=str(specials_root),
        personality_note=personality_note,
    )
    confirm_all, growth_names = _growth_confirmation(state)
    findings, growth_confirmed = _without_confirmed_growth(_specials_findings(specials), confirm_all, growth_names)
    settings = reconcile or {"enabled": False, "threshold": 0, "resource": None}
    reconcile_blocked: list[str] = []
    if settings.get("enabled"):
        import ledger_checks

        resources = _optional_file(ledger, "resources.csv")
        missing_files = [name for name, path in (("resources.csv", resources), ("economy_state.csv", economy)) if path is None]
        if missing_files:
            reconcile_text = "Reconcile: missing " + ", ".join(missing_files) + "."
            reconcile_blocked = [f"reconcile needs {name}" for name in missing_files]
        else:
            report = ledger_checks.reconcile(
                ledger,
                data_dir,
                resources,
                economy,
                resource=settings.get("resource"),
                threshold=int(settings.get("threshold") or 0),
                root=root,
                specials=specials_root,
                config=config_path,
            )
            reconcile_text = ledger_checks.format_reconcile(report)
            if report["failed"]:
                reconcile_blocked = ["resource reconcile"]
    else:
        reconcile_text = "Reconcile: off."
    used_recorded = bool(_recorded_activity(state)) or bool(
        [row for row in (state or {}).get("stages") or [] if row.get("status") == "done" and _is_growth_stage(row.get("name") or "")]
    )
    return {
        "allowlist": list(allowlist),
        "blocked_income": blocked,
        "class_waived": class_waived,
        "growth_confirmed": growth_confirmed,
        "income_only": income_only,
        "post_step_activity": post_step,
        "reconcile_blocked": reconcile_blocked,
        "reconcile_text": reconcile_text,
        "specials_findings": findings,
        "summary_text": npc_ledger.format_npc_summary(summary),
        "specials_text": npc_relations.format_specials(specials),
        "traits_path": "" if traits_path is None else str(traits_path),
        "used_recorded_output": used_recorded,
        "waive_classes": list(classes),
        "waiver": waiver,
    }


def _read_reconcile(state: dict, root: Path) -> dict:
    path = Path(state["config_path"])
    stored = state.get("reconcile") or {"enabled": False, "threshold": 0, "resource": None}
    if not path.is_file():
        return dict(stored)
    refuse_outside(path, root, "config path")
    return dict(load_config(path)["reconcile"])


def _read_allowlist(state: dict, root: Path) -> list[str]:
    path = Path(state["config_path"])
    if not path.is_file():
        print(f"WARNING runner config is missing ({path}). Using the allowlist stored on the run.")
        return list(state.get("income_only_allowlist") or [])
    refuse_outside(path, root, "config path")
    config = load_config(path)
    return list(config["income_only_allowlist"])


def _read_waive_classes(state: dict, root: Path) -> list[str]:
    path = Path(state["config_path"])
    if not path.is_file():
        stored = state.get("gate_waive_classes")
        if isinstance(stored, list):
            return [name for name in WAIVE_CLASSES if name in stored]
        return list(WAIVE_CLASSES)
    refuse_outside(path, root, "config path")
    return list(load_config(path)["gate_waive_classes"])


def _open_stages(state: dict) -> list[str]:
    return [row["name"] for row in state["stages"] if row["status"] not in DONE_STATUSES]


def _print_waiver_sources(waiver: dict) -> None:
    """Paths, subject rows, and integrating-status rows. A missing file is a WARNING."""
    for source in waiver.get("sources") or []:
        if source["kind"] == "economy" or not source["found"]:
            continue
        print(f"{source['file']}: {source['path']}")
    for source in waiver.get("sources") or []:
        if source["kind"] == "economy" or not source["found"]:
            continue
        print(f"Subject rows in {source['path']}: {source['subject_rows']}")
    for source in waiver.get("sources") or []:
        if not source["found"]:
            continue
        if source["status_column"]:
            print(
                f"Integrating rows in {source['path']}: {source['integrating_rows']} "
                "(integrating or annexed)"
            )
        elif source["status_column"] is False:
            print(f"Integrating rows in {source['path']}: status column not in this file")
    for warning in waiver.get("warnings") or []:
        print(warning)


def _apply_gates(
    state: dict,
    ledger: Path,
    data_dir: Path,
    root: Path,
    confirm: str | None,
    traits_flag: str | None = None,
) -> None:
    if confirm == GATES_NAME and _open_stages(state):
        raise ValueError(
            "gates run after every stage is done or skipped. Still open: " + ", ".join(_open_stages(state))
        )
    allowlist = _read_allowlist(state, root)
    reconcile = _read_reconcile(state, root)
    waive_classes = _read_waive_classes(state, root)
    specials_dir = Path(state["specials_ledger"]) if state.get("specials_ledger") else ledger
    config_path = Path(state["config_path"]) if state.get("config_path") else None
    result = evaluate_gates(
        ledger,
        data_dir,
        root,
        int(state["cycle"]),
        state["season"],
        allowlist,
        reconcile,
        specials_dir,
        config_path,
        state,
        traits_flag,
        waive_classes,
    )
    previous = state.get("gates") or {}
    confirmed = bool(previous.get("confirmed")) and previous.get("specials_findings") == result["specials_findings"]
    if confirm == GATES_NAME:
        confirmed = True
    findings = result["specials_findings"]
    blocked = result["blocked_income"]
    reconcile_blocked = result["reconcile_blocked"]
    if findings and not confirmed:
        status = "failed"
    elif blocked or reconcile_blocked:
        status = "failed"
    elif state.get("dry_run"):
        status = "provisional"
    elif findings and confirmed:
        status = "confirmed"
    else:
        status = "passed"
    state["gates"] = {
        "allowlist": result["allowlist"],
        "blocked_income": blocked,
        "class_waived": result["class_waived"],
        "confirmed": confirmed,
        "finished": _now(),
        "growth_confirmed": result["growth_confirmed"],
        "income_only": result["income_only"],
        "post_step_activity": result["post_step_activity"],
        "reconcile_blocked": reconcile_blocked,
        "specials_findings": findings,
        "status": status,
        "traits_path": result["traits_path"],
        "used_recorded_output": result["used_recorded_output"],
        "waive_classes": result["waive_classes"],
    }
    log_dir = Path(state["run_dir"]) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "gates-summary.txt").write_text(result["summary_text"] + "\n", encoding="utf-8")
    (log_dir / "gates-specials.txt").write_text(result["specials_text"] + "\n", encoding="utf-8")
    (log_dir / "gates-reconcile.txt").write_text(result["reconcile_text"] + "\n", encoding="utf-8")
    print("Closing gates")
    print(f"Specials ledger: {specials_dir}")
    if result["traits_path"]:
        print(f"Traits: {result['traits_path']}")
    else:
        print("Traits: missing")
    print(result["summary_text"])
    print(result["reconcile_text"])
    if result["post_step_activity"]:
        print("Post-step activity: " + ", ".join(result["post_step_activity"]))
    else:
        print("Post-step activity: (none)")
    if reconcile_blocked:
        print("Reconcile blocks posting. --confirm gates does not waive it. Fix the stocks or turn the gate off.")
    if result["allowlist"]:
        print("Allowlist: " + ", ".join(result["allowlist"]))
    else:
        print("Allowlist: (none)")
    print(f"Allowlist count: {len(result['allowlist'])}")
    _print_waiver_sources(result.get("waiver") or {})
    print("Class waivers:")
    waiver = result.get("waiver") or {}
    inactive = waiver.get("inactive") or {}
    for klass in WAIVE_CLASSES:
        if klass not in result["waive_classes"]:
            print(f"Class waivers ({klass}): off")
            continue
        if inactive.get(klass):
            print(f"Class waivers ({klass}): inactive")
            continue
        names = result["class_waived"][klass]
        print(f"Class waivers ({klass}): {len(names)}")
        for name in names:
            print(name)
    if result["growth_confirmed"]:
        verb = "planned" if state.get("dry_run") else "applied"
        print(f"Growth passes {verb} by this run: " + ", ".join(result["growth_confirmed"]))
    if blocked:
        print("Blocked income-only nations: " + ", ".join(blocked))
        print("An allowlist entry or a class waiver clears an income-only nation. --confirm gates does not.")
    if findings:
        print("GM action items:")
        for item in findings:
            print(f"- {item}")
        if confirmed:
            print("GM confirmed these action items.")
        else:
            print("A missing file does not skip or park a special. Resolve it, or confirm the list.")
            print(f"resume: python3 tools/nb.py npc run --resume {state['run_id']} --confirm gates")
    else:
        print("GM action items: None.")


def _outcome(state: dict) -> str:
    statuses = [row["status"] for row in state["stages"]]
    if any(status == "failed" for status in statuses):
        return "failed"
    if any(status == "waiting_manual" for status in statuses):
        return "waiting_manual"
    if any(status not in DONE_STATUSES for status in statuses):
        return "running"
    gates = state.get("gates") or {}
    if gates.get("blocked_income"):
        return "not_cleared"
    if gates.get("reconcile_blocked"):
        return "not_cleared"
    if gates.get("specials_findings") and not gates.get("confirmed"):
        return "not_cleared"
    if gates.get("status") in ("passed", "confirmed", "provisional"):
        if state.get("dry_run"):
            return "provisional"
        return "cleared"
    return "not_cleared"


def _provisional_phrase(state: dict) -> str:
    gates = state.get("gates") or {}
    if not gates:
        return "gates did not run"
    if gates.get("used_recorded_output"):
        return "post-step state from this run's recorded stage output"
    return "pre-step exports; this dry run recorded no economy or growth plan"


def _print_banner(state: dict) -> int:
    outcome = state["outcome"]
    dry = bool(state.get("dry_run"))
    if dry:
        print("PROVISIONAL (dry run): " + _provisional_phrase(state))
        print("Only a live run can clear.")
    if outcome in ("cleared", "provisional"):
        if dry:
            print("dry-run finished")
        else:
            print(CLEARED)
        return 0
    print(NOT_CLEARED)
    if outcome == "waiting_manual":
        waiting = [row["name"] for row in state["stages"] if row["status"] == "waiting_manual"]
        print("manual stage unconfirmed: " + ", ".join(waiting))
    failed = [row["name"] for row in state["stages"] if row["status"] == "failed"]
    if failed:
        print("failed stage: " + ", ".join(failed))
    gates = state.get("gates") or {}
    if gates.get("blocked_income"):
        print("income with no spend, research, or builds: " + ", ".join(gates["blocked_income"]))
    if gates.get("reconcile_blocked"):
        print("resource reconcile failed")
    if gates.get("specials_findings") and not gates.get("confirmed"):
        print("specials-due action items are unconfirmed")
    return 1


def _check_definitions(state: dict, root: Path) -> None:
    for stage in state["definitions"]:
        values = _values(state, "0")
        cwd = None
        if stage["cwd"]:
            cwd = Path(_render(stage["cwd"], values)).expanduser()
            if not cwd.is_absolute():
                cwd = Path(state["ledger"]) / cwd
            cwd = cwd.resolve()
        argv = _substitute_argv(stage["argv"], values)
        if stage["dry_argv"]:
            argv = argv + _substitute_argv(stage["dry_argv"], values)
        writes = [_resolve_write(item, values, cwd) for item in stage["writes"]]
        extras = [Path(state["rolls_log"])]
        source = stage["seed_rows_from"]
        if stage["seeded"] and source and _render(str(source), values) != "count_new_rolls":
            seed_path = Path(_render(str(source), values)).expanduser()
            if not seed_path.is_absolute():
                seed_path = Path(state["ledger"]) / seed_path
            extras.append(seed_path)
        foreach = stage.get("foreach")
        if foreach:
            extras.append(_seed_source_path(state, _render(foreach["path"], values)))
            for item in foreach["require_in"]:
                extras.append(_seed_source_path(state, _render(item["path"], values)))
            if foreach.get("source") == "nation_id_map":
                extras.append(Path(state.get("specials_ledger") or state["ledger"]) / "starting_armies.csv")
        _check_paths(root, cwd, argv, writes, extras)


def execute(
    state: dict,
    ledger: Path,
    data_dir: Path,
    root: Path,
    confirm: str | None,
    specials_flag: str | None = None,
    traits_flag: str | None = None,
) -> int:
    state["specials_ledger"] = str(
        resolve_specials_ledger(specials_flag, ledger, root, _specials_setting(state, root))
    )
    if confirm and confirm != GATES_NAME:
        row = _stage_row(state, confirm)
        if row["status"] != "waiting_manual":
            raise ValueError(f"{confirm} is {row['status']}, not waiting for confirmation")
    try:
        for stage in state["definitions"]:
            _execute_stage(stage, state, ledger, root, confirm)
            save_state(ledger, state)
        _apply_gates(state, ledger, data_dir, root, confirm, traits_flag)
    except _Stop:
        pass
    state["outcome"] = _outcome(state)
    save_state(ledger, state)
    return _print_banner(state)


def _canonical(data_dir: Path, cycle: int, season: str) -> tuple[int, str]:
    clock = season_clock.load_clock(data_dir / "season_clock.json")
    if int(cycle) < 1:
        raise ValueError(f"cycle {cycle} is before cycle 1")
    return int(cycle), season_clock.canonical_season(clock, season)


def start_run(
    ledger: Path,
    root: Path,
    data_dir: Path,
    config_path: Path,
    mode: str,
    cycle: int,
    season: str,
    dry_run: bool,
    specials_flag: str | None = None,
    traits_flag: str | None = None,
) -> int:
    config = load_config(config_path)
    cycle_n, season_name = _canonical(data_dir, cycle, season)
    definitions = stages_for_mode(config, mode)
    run_id = new_run_id(mode, cycle_n, season_name)
    run_dir = _run_dir(ledger, run_id)
    rolls = _render(config["rolls_log"], {"cycle": str(cycle_n), "season": season_name, "seed_base": "", "ledger": str(ledger), "run_dir": str(run_dir)})
    rolls_path = Path(rolls).expanduser()
    if not rolls_path.is_absolute():
        rolls_path = ledger / rolls_path
    state = {
        "config_path": str(config_path),
        "created": _now(),
        "cycle": cycle_n,
        "definitions": definitions,
        "dry_run": bool(dry_run),
        "gates": None,
        "gate_waive_classes": list(config["gate_waive_classes"]),
        "income_only_allowlist": list(config["income_only_allowlist"]),
        "reconcile": dict(config.get("reconcile") or {"enabled": False, "threshold": 0, "resource": None}),
        "ledger": str(ledger),
        "mode": mode,
        "outcome": "running",
        "rolls_log": str(rolls_path.resolve()),
        "root": str(Path(root).resolve()),
        "run_dir": str(run_dir),
        "run_id": run_id,
        "season": season_name,
        "specials_ledger": str(resolve_specials_ledger(specials_flag, ledger, root, config.get("specials_ledger_dir"))),
        "stages": [_blank_stage(stage["name"]) for stage in definitions],
        "updated": _now(),
        "version": 1,
    }
    refuse_outside(Path(state["rolls_log"]), root, "rolls log")
    _check_definitions(state, root)
    run_dir.mkdir(parents=True, exist_ok=True)
    print(f"run {run_id}" + (" dry-run" if dry_run else ""))
    print(f"{mode} cycle {cycle_n} {season_name}")
    save_state(ledger, state)
    return execute(state, ledger, data_dir, root, None, specials_flag, traits_flag)


def resume_run(
    ledger: Path,
    root: Path,
    data_dir: Path,
    run_id: str,
    confirm: str | None,
    dry_run: bool,
    specials_flag: str | None = None,
    traits_flag: str | None = None,
) -> int:
    state = load_state(ledger, run_id)
    if dry_run and not state.get("dry_run"):
        raise ValueError(f"{run_id} is not a dry run. Start a new run with --dry-run.")
    if state.get("dry_run"):
        print(f"run {run_id} dry-run")
        print("resuming a dry run. It still will not write ledger files.")
    else:
        print(f"run {run_id}")
    state["root"] = str(Path(root).resolve())
    return execute(state, ledger, data_dir, root, confirm, specials_flag, traits_flag)


def rollback(ledger: Path, run_id: str, stage_name: str) -> str:
    state = load_state(ledger, run_id)
    row = _stage_row(state, stage_name)
    snaps = row.get("snapshots") or []
    if not snaps:
        raise ValueError(f"{stage_name} has no snapshot. A stage with no writes files was not snapshotted.")
    lines = [f"WARNING {ROLLS_NAME} is append-only and is never rolled back."]
    for item in snaps:
        src = Path(item["path"])
        if src.name == ROLLS_NAME:
            lines.append(f"skipped {src}")
            continue
        if item.get("existed"):
            shot = item.get("snapshot")
            if not shot or not Path(shot).is_file():
                raise ValueError(f"snapshot missing for {src}")
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(shot, src)
            lines.append(f"restored {src}")
        elif src.exists():
            src.unlink()
            lines.append(f"removed {src}")
        else:
            lines.append(f"absent {src}")
    row["status"] = "rolled_back"
    row["finished"] = _now()
    row["message"] = "rolled back from snapshot"
    row["fingerprints"] = _fingerprints([item["path"] for item in snaps if Path(item["path"]).name != ROLLS_NAME])
    state["outcome"] = "rolled_back"
    save_state(ledger, state)
    return "\n".join(lines)


def format_status(state: dict) -> str:
    lines = [f"{state['run_id']}\t{state['mode']}\tcycle {state['cycle']} {state['season']}\t{state['outcome']}"]
    if state.get("dry_run"):
        lines.append("dry-run")
    for row in state["stages"]:
        exit_code = row.get("exit_code")
        extra = "" if exit_code is None else f"\texit {exit_code}"
        lines.append(f"{row['name']}\t{row['status']}{extra}")
        if row.get("message") and row["status"] in ("failed", "waiting_manual", "skipped", "rolled_back"):
            lines.append(f"  {row['message']}")
    gates = state.get("gates")
    if gates:
        lines.append(f"gates\t{gates.get('status')}")
    return "\n".join(lines)


def format_list(ledger: Path) -> str:
    runs = ledger / "runs"
    if not runs.is_dir():
        return "None."
    lines = []
    for path in sorted(runs.iterdir()):
        state_file = path / STATE_NAME
        if not state_file.is_file():
            continue
        try:
            state = _load_json(state_file)
        except ValueError:
            continue
        if "run_id" not in state:
            continue
        lines.append(
            f"{state.get('run_id')}\t{state.get('mode')}\tcycle {state.get('cycle')} {state.get('season')}\t{state.get('outcome')}"
        )
    return "\n".join(lines) if lines else "None."


def run_from_args(args, root: Path, data_dir: Path) -> int:
    ledger = private_ledger.resolve_ledger_dir(getattr(args, "ledger", None), root)
    dry_run = bool(getattr(args, "dry_run", False))
    if getattr(args, "list_runs", False):
        print(format_list(ledger))
        return 0
    if getattr(args, "status", None):
        print(format_status(load_state(ledger, args.status)))
        return 0
    if getattr(args, "rollback", None):
        if not getattr(args, "stage", None):
            raise ValueError("--rollback needs --stage")
        print(rollback(ledger, args.rollback, args.stage))
        return 0
    if getattr(args, "stage", None):
        raise ValueError("--stage is used with --rollback")
    if getattr(args, "resume", None):
        return resume_run(
            ledger,
            root,
            data_dir,
            args.resume,
            getattr(args, "confirm", None),
            dry_run,
            getattr(args, "specials_ledger", None),
            getattr(args, "traits", None),
        )
    if getattr(args, "confirm", None):
        raise ValueError("--confirm is used with --resume")
    mode = getattr(args, "mode", None)
    cycle = getattr(args, "cycle", None)
    season = getattr(args, "season", None)
    if not mode or cycle is None or not season:
        raise ValueError("npc run needs --mode, --cycle, and --season")
    config_path = resolve_config(getattr(args, "config", None), ledger, root)
    return start_run(
        ledger,
        root,
        data_dir,
        config_path,
        mode,
        int(cycle),
        season,
        dry_run,
        getattr(args, "specials_ledger", None),
        getattr(args, "traits", None),
    )


def configured_specials_ledger(ledger: Path, config_path: Path | None = None) -> str | None:
    """The specials_ledger_dir string from npc_runner.json, or None when the file or key is absent."""
    path = config_path if config_path is not None else ledger / CONFIG_NAME
    if not path.is_file():
        if config_path is not None:
            raise ValueError(f"runner config not found: {path}")
        return None
    return _specials_ledger_setting(_load_json(path))


def _specials_setting(state: dict, root: Path) -> str | None:
    raw = state.get("config_path")
    if not raw:
        return None
    path = Path(raw)
    if not path.is_file():
        return None
    refuse_outside(path, root, "config path")
    return configured_specials_ledger(Path(state["ledger"]), path)


def configured_traits_path(ledger: Path, config_path: Path | None = None) -> str | None:
    """The specials_traits_path string from npc_runner.json, or None when the file or key is absent."""
    path = config_path if config_path is not None else ledger / CONFIG_NAME
    if not path.is_file():
        if config_path is not None:
            raise ValueError(f"runner config not found: {path}")
        return None
    return _traits_setting(_load_json(path))


def resolve_traits_path(
    explicit: str | None,
    specials: Path,
    ledger: Path,
    root: Path,
    config_value: str | None = None,
) -> Path | None:
    """special-npc-traits-GM-ONLY.md.

    Lookup is the flag, then NB_SPECIALS_TRAITS_PATH, then specials_traits_path,
    then the file in the specials ledger, then the file in the main ledger.
    A set flag, env var, or config path does not fall through to the directories.
    """
    import npc_relations

    env = os.environ.get(TRAITS_ENV, "").strip()
    raw = None
    if explicit not in (None, ""):
        raw = str(explicit).strip()
    elif env:
        raw = env
    elif config_value not in (None, ""):
        raw = str(config_value).strip()
    if raw:
        rendered = raw.replace("{ledger}", str(ledger))
        path = Path(rendered).expanduser()
        if not path.is_absolute():
            path = Path(ledger) / path
        resolved = refuse_outside(path, root, "traits path")
        if resolved.is_file():
            return resolved
        if explicit not in (None, ""):
            raise ValueError(f"traits file not found: {resolved}")
        return None
    specials_path = Path(specials) / npc_relations.TRAITS_NAME
    main_path = Path(ledger) / npc_relations.TRAITS_NAME
    if specials_path.is_file():
        return specials_path
    if main_path.is_file():
        return main_path
    return None


def resolve_specials_ledger(explicit: str | None, ledger: Path, root: Path, config_value: str | None = None) -> Path:
    """Directory for growth, armies, and tech. Traits fall back here, then the main ledger.

    Lookup is the flag, then NB_SPECIALS_LEDGER_DIR, then specials_ledger_dir, then the ledger directory.
    """
    env = os.environ.get(SPECIALS_ENV, "").strip()
    if explicit not in (None, ""):
        raw = str(explicit).strip()
    elif env:
        raw = env
    elif config_value:
        raw = str(config_value).strip()
    else:
        raw = str(ledger)
    rendered = raw.replace("{ledger}", str(ledger))
    path = Path(rendered).expanduser()
    if not path.is_absolute():
        path = Path(ledger) / path
    resolved = refuse_outside(path, root, "specials ledger")
    if resolved.exists() and not resolved.is_dir():
        raise ValueError(f"specials ledger is not a directory: {resolved}")
    return resolved


def _config_rolls_template(ledger: Path) -> str | None:
    path = ledger / CONFIG_NAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise ValueError(f"{CONFIG_NAME} is not JSON") from err
    if not isinstance(data, dict):
        raise ValueError(f"{CONFIG_NAME} must be an object")
    raw = data.get("rolls_log")
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("rolls_log must be a path")
    return raw.strip()


def resolve_rolls_path(explicit: str | None, ledger: Path, root: Path, *, init: bool = False) -> Path:
    """Resolve the log: --rolls, then NB_ROLLS_LOG, then config rolls_log, then the ledger default.

    A missing file is an error. ``--init`` creates an empty log and does not truncate one that exists.
    """
    env = os.environ.get(ROLLS_ENV, "").strip()
    if explicit:
        raw, source = explicit, "--rolls"
    elif env:
        raw, source = env, ROLLS_ENV
    else:
        template = _config_rolls_template(ledger)
        if template:
            raw = _render(
                template,
                {"cycle": "", "season": "", "seed_base": "", "ledger": str(ledger), "run_dir": "", "nation": ""},
            )
            source = f"{CONFIG_NAME} rolls_log"
        else:
            raw, source = str(ledger / ROLLS_NAME), "ledger default"
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = ledger / path
    path = refuse_outside(path, root, "rolls path")
    if path.is_file():
        return path
    if not init:
        raise ValueError(
            f"rolls log not found: {path} (from {source}). "
            "Pass --init to create an empty log. An empty stand-in is not used as the seed source."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return path


def rolls_from_args(args, root: Path) -> None:
    ledger = private_ledger.resolve_ledger_dir(getattr(args, "ledger", None), root)
    command = getattr(args, "rolls_cmd", None)
    rolls = resolve_rolls_path(getattr(args, "rolls", None), ledger, root, init=bool(getattr(args, "init_log", False)))
    if command == "next":
        count = getattr(args, "n", 1)
        print(format_seeds(peek_seeds(rolls, count)))
        return
    if command == "floor":
        if getattr(args, "set_floor", None) is None:
            print(show_floor(rolls))
        else:
            print(set_floor(rolls, args.set_floor))
        return
    if command == "append":
        raw = getattr(args, "from_json", None)
        if raw:
            if any(
                getattr(args, name, None) not in (None, "")
                for name in ("kind", "nation", "target", "parts", "outcome")
            ) or args.cycle is not None or args.basis is not None or args.seed is not None or args.roll is not None:
                raise ValueError("--from-json replaces the other append fields")
            record = parse_from_json(raw)
        else:
            if args.kind is None or args.cycle is None or args.nation is None or args.basis is None:
                raise ValueError("rolls append needs --type, --cycle, --nation, and --basis")
            if args.seed is None or args.roll is None or not args.outcome:
                raise ValueError("rolls append needs --seed, --roll, and --outcome (or use rolls roll)")
            record = build_roll_line(
                kind=args.kind,
                cycle=args.cycle,
                nation=args.nation,
                basis=args.basis,
                parts=_parts(args.parts),
                seed=args.seed,
                roll=args.roll,
                outcome=args.outcome,
                target=args.target,
            )
        written = append_record(rolls, record)
        print(f"appended {written['type']} seed {written['seed']}")
        return
    if command == "roll":
        if args.kind is None or args.cycle is None or args.nation is None or args.basis is None:
            raise ValueError("rolls roll needs --type, --cycle, --nation, and --basis")
        written = roll_and_append(
            rolls,
            kind=args.kind,
            cycle=args.cycle,
            nation=args.nation,
            basis=args.basis,
            parts=_parts(args.parts),
            target=args.target,
        )
        print(f"appended {written['type']} seed {written['seed']} roll {written['roll']} {written['outcome']}")
        return
    raise ValueError("rolls needs next, floor, append, or roll")
