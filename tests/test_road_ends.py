#!/usr/bin/env python3
"""Road endpoints sit on the settlement markers they connect."""

import json
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import road_ends as roads  # noqa: E402


# These four roads leave the nation that owned the land at the road's own
# cycle. The geometry is canon, so the gate records them and still fails if
# a different road does the same. See docs/known-failures.md.
KNOWN_FOREIGN_ROADS = frozenset({"road-281-3", "road-281-4", "road-281-6", "road-23-69"})


def _endpoint_gap(land, grouped, road) -> float:
    points = roads._as_points(road)
    nation = road.get("nation") if isinstance(road.get("nation"), int) else None
    gap = 0.0
    for point in (points[0], points[-1]):
        marker = roads.match_end(land, grouped, point[0], point[1], nation)
        if marker is None:
            return 9999.0
        gap = max(gap, math.hypot(marker["x"] - point[0], marker["y"] - point[1]))
    return gap


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.land = roads.Land(ROOT)
        cls.markers = roads.load_markers(ROOT)
        cls.grouped = roads.markers_by_province(cls.markers)
        cls.infra = json.loads((ROOT / "data" / "infrastructure.json").read_text(encoding="utf-8"))
        cls.world = json.loads((ROOT / "data" / "world.json").read_text(encoding="utf-8"))
        index = json.loads((ROOT / "data" / "history" / "index.json").read_text(encoding="utf-8"))
        cls.snaps = [
            json.loads((ROOT / "data" / "history" / name).read_text(encoding="utf-8")) for name in index
        ]
        cls.owners_at: dict[int, dict[int, int | None]] = {}

    def _owners(self, cycle: int) -> dict[int, int | None]:
        cached = self.owners_at.get(cycle)
        if cached is not None:
            return cached
        owners: dict[int, int | None] = {}
        for snap in self.snaps:
            if int(snap.get("cycle", 0)) > cycle:
                break
            for row in snap.get("transfers") or []:
                if not isinstance(row, dict):
                    continue
                pid = row.get("province")
                if isinstance(pid, bool) or not isinstance(pid, int):
                    continue
                owner = row.get("owner")
                owners[pid] = None if owner in (None, "") else int(owner)
        self.owners_at[cycle] = owners
        return owners

    def _point_in_nation(self, x: float, y: float, nation: int | None, cycle: int | None) -> bool:
        if x < self.land.west:
            return False
        pid = self.land.province_at(x, y)
        if pid <= 0:
            return False
        if cycle is None:
            owner = self.land.nation_of.get(pid)
        else:
            owners = self._owners(cycle)
            if pid in owners:
                owner = owners[pid]
            else:
                prov = self.world["provinces"].get(str(pid)) or {}
                raw = prov.get("nation_id")
                owner = None if raw is None else int(raw)
        return owner == nation

    def _segment_in_nation(self, start, end, nation: int | None, cycle: int | None) -> bool:
        dist = math.hypot(end[0] - start[0], end[1] - start[1])
        if dist < 0.5:
            return self._point_in_nation(start[0], start[1], nation, cycle)
        steps = max(1, int(math.ceil(dist / 2)))
        for i in range(steps + 1):
            t = i / steps
            if not self._point_in_nation(
                start[0] + (end[0] - start[0]) * t,
                start[1] + (end[1] - start[1]) * t,
                nation,
                cycle,
            ):
                return False
        return True

    def test_every_road_ends_on_a_marker(self) -> None:
        self.assertGreater(len(self.infra["roads"]), 1000)
        for road in self.infra["roads"]:
            gap = _endpoint_gap(self.land, self.grouped, road)
            self.assertLess(gap, 0.02, road.get("id"))

    def test_roads_stay_inside_their_nation(self) -> None:
        """A road stays on the nation that owned the land at the road's cycle.

        world.json is the latest owner. A cycle-0 road on land annexed later
        still belongs to the nation that held it then. road-210-0 is one of
        those: Kavoter held provinces 2230 and 2252 at cycle 0.
        """
        unexpected: list[str] = []
        cleared: list[str] = []
        seen: list[str] = []
        for road in self.infra["roads"]:
            points = roads._as_points(road)
            nation = road.get("nation") if isinstance(road.get("nation"), int) else None
            cycle = road.get("cycle")
            if isinstance(cycle, bool) or not isinstance(cycle, int):
                cycle = None
            ok = all(
                self._segment_in_nation(start, end, nation, cycle) for start, end in zip(points, points[1:])
            )
            rid = str(road.get("id"))
            if rid in KNOWN_FOREIGN_ROADS:
                seen.append(rid)
                if ok:
                    cleared.append(rid)
                continue
            if not ok:
                unexpected.append(rid)
        self.assertEqual(unexpected, [])
        self.assertEqual(cleared, [])
        self.assertEqual(sorted(seen), sorted(KNOWN_FOREIGN_ROADS))

    def test_snap_is_idempotent(self) -> None:
        sample = json.loads(json.dumps(self.infra))
        changed = roads.snap_catalog(sample, self.land, self.markers)
        self.assertEqual(changed, 0)


class ShiftTests(unittest.TestCase):
    def test_moving_a_marker_pulls_its_road_end(self) -> None:
        land = roads.Land(ROOT)
        infra = json.loads((ROOT / "data" / "infrastructure.json").read_text(encoding="utf-8"))
        road = next(row for row in infra["roads"] if len(row["points"]) >= 2 and row["points"][0] != row["points"][-1])
        old = (float(road["points"][0][0]), float(road["points"][0][1]))
        nation = road["nation"]
        # Step a few pixels and keep the sample inside the same nation cell when possible.
        scale = land.scale
        lx = int(math.floor(old[0])) // scale
        ly = int(math.floor(old[1])) // scale
        new = (lx * scale + scale / 2, ly * scale + scale / 2)
        if math.hypot(new[0] - old[0], new[1] - old[1]) < 0.2:
            new = (old[0] + 1.0, old[1])
        moved = roads.shift_marker(infra, old, new, nation, land)
        self.assertGreaterEqual(moved, 1)
        self.assertEqual(road["points"][0][0], roads.quant(new[0]))
        self.assertEqual(road["points"][0][1], roads.quant(new[1]))
        points = roads._as_points(road)
        self.assertTrue(land.segment_ok(points[0], points[1], nation))


if __name__ == "__main__":
    unittest.main()
