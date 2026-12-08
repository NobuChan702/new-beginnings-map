"""One name normaliser for ledger exports.

Real names are read from the private ledger directory (nation_id_map.csv,
claims.csv, an optional aliases.csv, and an optional name_aliases.csv) or
from a world.json the caller already loaded. A name that does not match is
reported unresolved. Nothing here picks a nearby nation.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

import private_ledger

# Trailing " — ANNEXED", " – ANNEXED", or " - ANNEXED".
_ANNEXED_RE = re.compile(r"\s*[—–-]\s*annexed\s*$", re.IGNORECASE)
# A trailing " (Player)" or " (Name)" suffix. One suffix only.
_PAREN_RE = re.compile(r"\s*\([^)]*\)\s*$")
_THE_RE = re.compile(r"^the\s+", re.IGNORECASE)

NATION_ID_MAP = "nation_id_map.csv"
CLAIMS_NAME = "claims.csv"
ALIASES_NAME = "aliases.csv"
NAME_ALIASES_NAME = "name_aliases.csv"
ECONOMY_NAME = "economy_state.csv"

MAP_HEADER = (
    "nation_name",
    "nation_id",
    "sheet_id",
    "capital_province",
    "tier",
    "provinces",
)
CLAIM_HEADER_PREFIX = ("map_name", "nation_id", "ledger_name", "player")
ALIAS_HEADER = ("alias", "canonical")
NAME_ALIAS_HEADER = ("alias", "nation_name")


def header_key(cell: str) -> str:
    """Loose CSV header: case, punctuation, and extra spaces do not matter."""
    text = str(cell).strip().casefold().replace("%", " ")
    cleaned = []
    for char in text:
        if char.isalnum() or char.isspace():
            cleaned.append(char)
        else:
            cleaned.append(" ")
    return "_".join("".join(cleaned).split())


def read_table(path: Path) -> list[list[str]]:
    """CSV rows. Accepts a UTF-8 BOM, CRLF or LF, and skips blank lines."""
    if not path.is_file():
        raise ValueError(f"file not found: {path}")
    text = path.read_text(encoding="utf-8-sig")
    rows: list[list[str]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parsed = next(csv.reader([line]))
        if not any(cell.strip() for cell in parsed):
            continue
        rows.append(parsed)
    if not rows:
        raise ValueError(f"{path.name} has no rows")
    return rows


def normalize_name(text: str) -> str:
    """Strip a player suffix, a leading 'The', and '— ANNEXED', then casefold.

    'Pelmora (Player)', 'Quelmor (Bran)', 'The Tarmeld', and
    'Quelmor — ANNEXED' all become the same kind of key. Internal words stay.
    """
    raw = str(text).replace("\ufeff", "").strip()
    raw = _ANNEXED_RE.sub("", raw).strip()
    raw = _PAREN_RE.sub("", raw).strip()
    raw = _THE_RE.sub("", raw).strip()
    return " ".join(raw.split()).casefold()


def cleaned_display(text: str) -> str:
    """Same strips as normalize_name, keeping the remaining capitalization."""
    raw = str(text).replace("\ufeff", "").strip()
    raw = _ANNEXED_RE.sub("", raw).strip()
    raw = _PAREN_RE.sub("", raw).strip()
    raw = _THE_RE.sub("", raw).strip()
    return " ".join(raw.split())


@dataclass
class NameHit:
    key: str
    display: str
    tier: str
    nation_id: str
    provinces: int | None
    resolved: bool
    via: str
    ambiguous: tuple[str, ...] = ()
    control: str = ""

    @property
    def label(self) -> str:
        return self.display or self.key


@dataclass
class NameResolver:
    by_id: dict[str, dict] = field(default_factory=dict)
    names: dict[str, list[str]] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)

    def add_record(
        self,
        nation_id: str,
        display: str,
        tier: str = "",
        provinces: int | None = None,
        source: str = "",
        sheet_id: str = "",
        capital_province: str = "",
        control: str = "",
    ) -> dict:
        ident = str(nation_id).strip()
        if not ident:
            raise ValueError("nation id is empty")
        record = self.by_id.get(ident)
        if record is None:
            record = {
                "id": ident,
                "display": cleaned_display(display) or str(display).strip(),
                "tier": tier,
                "provinces": provinces,
                "source": source,
                "sheet_id": sheet_id,
                "capital_province": capital_province,
                "control": control,
            }
            self.by_id[ident] = record
        else:
            if display and not record["display"]:
                record["display"] = cleaned_display(display) or str(display).strip()
            if tier and not record["tier"]:
                record["tier"] = tier
            if provinces is not None and record["provinces"] is None:
                record["provinces"] = provinces
            if sheet_id and not record["sheet_id"]:
                record["sheet_id"] = sheet_id
            if capital_province and not record["capital_province"]:
                record["capital_province"] = capital_province
            if control and not record.get("control"):
                record["control"] = control
        return record

    def add_name(self, raw_name: str, nation_id: str) -> None:
        key = normalize_name(raw_name)
        if not key:
            return
        bucket = self.names.setdefault(key, [])
        ident = str(nation_id).strip()
        if ident and ident not in bucket:
            bucket.append(ident)

    def resolve(self, raw: str, *, _from_alias: bool = False) -> NameHit:
        text = str(raw).replace("\ufeff", "").strip()
        if not text:
            return NameHit("", "", "", "", None, False, "empty")
        if text.isdigit() and text in self.by_id:
            return self._hit(text, "alias" if _from_alias else "id")
        key = normalize_name(text)
        if not _from_alias and key in self.aliases:
            hit = self.resolve(self.aliases[key], _from_alias=True)
            hit.via = "alias"
            return hit
        idents = self.names.get(key, [])
        if len(idents) == 1:
            return self._hit(idents[0], "alias" if _from_alias else "name")
        if len(idents) > 1:
            return NameHit(
                key=key,
                display=cleaned_display(text) or text,
                tier="",
                nation_id="",
                provinces=None,
                resolved=False,
                via="ambiguous",
                ambiguous=tuple(idents),
            )
        return NameHit(
            key=key,
            display=cleaned_display(text) or text,
            tier="",
            nation_id="",
            provinces=None,
            resolved=False,
            via="unresolved",
        )

    def _hit(self, ident: str, via: str) -> NameHit:
        record = self.by_id[ident]
        # Numeric ids stay numeric. An economy-only row is keyed by its normalised name.
        return NameHit(
            key=ident,
            display=str(record.get("display") or ident),
            tier=str(record.get("tier") or ""),
            nation_id=ident if ident.isdigit() else "",
            provinces=record.get("provinces"),
            resolved=True,
            via=via if via == "alias" else str(record.get("source") or via),
            control=str(record.get("control") or ""),
        )

    def npc_records(self) -> list[dict]:
        rows = [record for record in self.by_id.values() if str(record.get("tier") or "").casefold() == "npc"]
        rows.sort(key=lambda record: str(record.get("display") or "").casefold())
        return rows


def hit_is_npc(hit: NameHit) -> bool:
    return bool(hit.resolved and hit.tier and hit.tier.casefold() == "npc")


def canon_control(value: str, where: str) -> str:
    """player or npc. A blank cell is blank. Anything else is an error."""
    text = str(value).strip()
    if not text:
        return ""
    key = text.casefold()
    if key not in {"player", "npc"}:
        raise ValueError(f"{where} control {value!r} must be player or npc")
    return key


def _optional_int(cell: str, where: str) -> int | None:
    text = str(cell).strip()
    if not text:
        return None
    if not text.isdigit():
        raise ValueError(f"{where} must be a whole number, got {cell!r}")
    return int(text)


def _load_nation_id_map(resolver: NameResolver, path: Path) -> None:
    rows = read_table(path)
    header = [header_key(cell) for cell in rows[0]]
    if tuple(header[: len(MAP_HEADER)]) != MAP_HEADER:
        raise ValueError(
            f"{path.name} header must be {','.join(MAP_HEADER)}"
        )
    index = {name: header.index(name) for name in MAP_HEADER}
    control_at = header.index("control") if "control" in header else None
    for number, row in enumerate(rows[1:], start=2):
        if len(row) <= index["nation_id"]:
            raise ValueError(f"{path.name}:{number} is short")
        name = row[index["nation_name"]].strip()
        ident = row[index["nation_id"]].strip()
        if not name or not ident:
            raise ValueError(f"{path.name}:{number} needs a nation name and id")
        tier = row[index["tier"]].strip() if len(row) > index["tier"] else ""
        provinces = _optional_int(row[index["provinces"]] if len(row) > index["provinces"] else "", f"{path.name}:{number} provinces")
        control = ""
        if control_at is not None and len(row) > control_at:
            control = canon_control(row[control_at], f"{path.name}:{number}")
        resolver.add_record(
            ident,
            name,
            tier=tier,
            provinces=provinces,
            source="nation_id_map",
            sheet_id=row[index["sheet_id"]].strip() if len(row) > index["sheet_id"] else "",
            capital_province=row[index["capital_province"]].strip() if len(row) > index["capital_province"] else "",
            control=control,
        )
        resolver.add_name(name, ident)


def _load_claims(resolver: NameResolver, path: Path) -> None:
    rows = read_table(path)
    header = [header_key(cell) for cell in rows[0]]
    if tuple(header[: len(CLAIM_HEADER_PREFIX)]) != CLAIM_HEADER_PREFIX:
        raise ValueError(
            f"{path.name} header must start with {','.join(CLAIM_HEADER_PREFIX)}"
        )
    for number, row in enumerate(rows[1:], start=2):
        if len(row) < 3:
            raise ValueError(f"{path.name}:{number} is short")
        map_name = row[0].strip()
        ident = row[1].strip()
        ledger_name = row[2].strip()
        if not ident:
            raise ValueError(f"{path.name}:{number} needs a nation id")
        display = ledger_name or map_name
        if ident not in resolver.by_id:
            resolver.add_record(ident, display, source="claims")
        if map_name:
            resolver.add_name(map_name, ident)
        if ledger_name:
            resolver.add_name(ledger_name, ident)


def _load_aliases(resolver: NameResolver, path: Path) -> None:
    rows = read_table(path)
    header = tuple(header_key(cell) for cell in rows[0][:2])
    if header != ALIAS_HEADER:
        raise ValueError(f"{path.name} header must be alias,canonical")
    seen: set[str] = set()
    for number, row in enumerate(rows[1:], start=2):
        if len(row) < 2 or not row[0].strip():
            continue
        key = normalize_name(row[0])
        if not key:
            raise ValueError(f"{path.name}:{number} alias is empty")
        if key in seen:
            raise ValueError(f"{path.name}:{number} repeats alias {row[0].strip()}")
        seen.add(key)
        canonical = row[1].strip()
        if not canonical:
            raise ValueError(f"{path.name}:{number} canonical name is empty")
        resolver.aliases[key] = canonical


def load_name_aliases(resolver: NameResolver, path: Path, already: set[str] | None = None) -> set[str]:
    """Optional alias,nation_name rows.

    A repeated alias in this file is an error. An alias already taken from an
    earlier name_aliases.csv is left alone, so the main ledger wins over the
    specials ledger. This file does replace the same alias from aliases.csv.
    """
    taken = set() if already is None else set(already)
    rows = read_table(path)
    header = tuple(header_key(cell) for cell in rows[0][:2])
    if header != NAME_ALIAS_HEADER:
        raise ValueError(f"{path.name} header must be alias,nation_name")
    seen: set[str] = set()
    for number, row in enumerate(rows[1:], start=2):
        if len(row) < 2 or not row[0].strip():
            continue
        key = normalize_name(row[0])
        if not key:
            raise ValueError(f"{path.name}:{number} alias is empty")
        if key in seen:
            raise ValueError(f"{path.name}:{number} repeats alias {row[0].strip()}")
        seen.add(key)
        canonical = row[1].strip()
        if not canonical:
            raise ValueError(f"{path.name}:{number} nation_name is empty")
        if key in taken:
            continue
        resolver.aliases[key] = canonical
        taken.add(key)
    return taken


def read_name_alias_map(paths: list[Path]) -> dict[str, str]:
    """Normalised alias to the nation_name cell. Earlier files win."""
    resolver = NameResolver()
    taken: set[str] = set()
    for path in paths:
        taken = load_name_aliases(resolver, path, taken)
    return dict(resolver.aliases)


def canonical_nation_name(raw: str, aliases: dict[str, str]) -> str:
    """Follow name aliases to the nation_name they name. One spelling, no guess."""
    current = str(raw).strip()
    seen: set[str] = set()
    for _ in range(8):
        key = normalize_name(current)
        if not key or key in seen or key not in aliases:
            return current
        seen.add(key)
        current = str(aliases[key]).strip()
    return current


def _load_world(resolver: NameResolver, world: dict) -> None:
    for nation in world.get("nations") or []:
        if not isinstance(nation, dict):
            continue
        ident = nation.get("id")
        if isinstance(ident, bool) or not isinstance(ident, int):
            continue
        ident_s = str(ident)
        short = str(nation.get("short_name") or "").strip()
        full = str(nation.get("name") or "").strip()
        display = short or cleaned_display(full) or ident_s
        tier = str(nation.get("tier") or "")
        if ident_s not in resolver.by_id:
            resolver.add_record(ident_s, display, tier=tier, source="world")
        else:
            record = resolver.by_id[ident_s]
            if tier and not record["tier"]:
                record["tier"] = tier
        if short:
            resolver.add_name(short, ident_s)
        if full:
            resolver.add_name(full, ident_s)
        resolver.add_name(ident_s, ident_s)


def _canon_tier(value: str, where: str) -> str:
    key = str(value).strip().casefold()
    table = {"minor": "minor", "regional": "regional", "major": "major", "npc": "NPC"}
    if key not in table:
        raise ValueError(f"{where} tier {value!r} must be minor, regional, major, or NPC")
    return table[key]


def _load_economy_names(resolver: NameResolver, path: Path) -> None:
    """Tier and display for nations that are not already on the map.

    The economy file states the tier. It does not invent an id. A name that
    already matches the map keeps the map id.
    """
    rows = read_table(path)
    header = [header_key(cell) for cell in rows[0]]
    if "nation" not in header or "tier" not in header:
        raise ValueError(f"{path.name} needs nation and tier columns")
    nation_at = header.index("nation")
    tier_at = header.index("tier")
    provinces_at = header.index("provinces") if "provinces" in header else None
    for number, row in enumerate(rows[1:], start=2):
        if len(row) <= max(nation_at, tier_at):
            raise ValueError(f"{path.name}:{number} is short")
        raw_name = row[nation_at].strip()
        if not raw_name:
            continue
        tier = _canon_tier(row[tier_at], f"{path.name}:{number}")
        provinces = None
        if provinces_at is not None and len(row) > provinces_at:
            provinces = _optional_int(row[provinces_at], f"{path.name}:{number} provinces")
        hit = resolver.resolve(raw_name)
        if hit.resolved and hit.nation_id and hit.nation_id in resolver.by_id:
            record = resolver.by_id[hit.nation_id]
            if tier and not record["tier"]:
                record["tier"] = tier
            continue
        if hit.via == "ambiguous":
            continue
        key = hit.key or normalize_name(raw_name)
        if not key or key in resolver.by_id:
            continue
        resolver.add_record(
            key,
            hit.display or cleaned_display(raw_name) or raw_name,
            tier=tier,
            provinces=provinces,
            source="economy",
        )
        resolver.add_name(raw_name, key)


def load_resolver(
    ledger: Path,
    data_dir: Path,
    world: dict | None = None,
    economy: Path | None = None,
) -> NameResolver:
    """Load every name source that is present. Missing optional files are skipped."""
    resolver = NameResolver()
    root = Path(ledger)
    map_path = root / NATION_ID_MAP
    claims_path = root / CLAIMS_NAME
    alias_path = root / ALIASES_NAME
    if map_path.is_file():
        _load_nation_id_map(resolver, map_path)
    if claims_path.is_file():
        _load_claims(resolver, claims_path)
    if alias_path.is_file():
        _load_aliases(resolver, alias_path)
    if world is None:
        world = private_ledger.load_world(data_dir)
    _load_world(resolver, world)
    economy_path = economy
    if economy_path is None:
        candidate = root / ECONOMY_NAME
        if candidate.is_file():
            economy_path = candidate
    if economy_path is not None and Path(economy_path).is_file():
        _load_economy_names(resolver, Path(economy_path))
    return resolver
