# New Beginnings – World Map

Static map for the New Beginnings map roleplay. Players open one link on a phone or a computer. There is no account.

The game host is Blake. The public address is [https://nobuchan702.github.io/new-beginnings-map/](https://nobuchan702.github.io/new-beginnings-map/).

## Preview locally

From the repository root, after a build:

```bash
python3 -m http.server 8000
```

Open http://localhost:8000/

## Update the map

Raw inputs live in `source/` on your machine. That folder is gitignored. It holds the full rasters, including the hidden west, so it stays out of git.

Put these files in `source/`:

| File | What it is |
| --- | --- |
| `political.png` | Fogged political map: nation colors, borders, ocean depth, Terra Incognita |
| `terrain.png` | Fogged terrain map with borders |
| `province_ids.png` | Province id raster. Each province's `rgb` in `provinces.json` is the pixel color |
| `depth_zones.png` | `0` land, `80` shallow, `160` mid, `240` deep |
| `provinces.json` | Province metadata |
| `nations.yaml` | Nations: id, name, tier (`type`), color, capital, province list |
| `terrain_by_province.json` | Terrain, mix, river, coast, area |

Every raster must be the same pixel size. Scale is read from the data (5.5 km per pixel).

Install the build tools once:

```bash
pip install -r scripts/requirements.txt
```

Regenerate tiles and filtered data:

```bash
python3 scripts/build_map.py
```

Commit the regenerated files:

- `tiles/`
- `data/world.json`
- `data/lookup.png`
- `data/meta.json`
- `data/flat.geojson`
- `assets/overview.webp`
- `assets/empty.webp` and `assets/blank.webp`

Leave `source/` untracked. Push to `main` (or open a pull request). GitHub Actions deploys the site. The workflow does not rebuild tiles, because the source rasters are not in the repository.

`nations.yaml` may contain a `removed_americas` section and a spare `palette`. The build ignores both and does not write them.

## Search

The header box finds a nation by name. Type a province id, such as `1459`, to fly to that province and open its popup (`Province 1459`). Only provinces on the published side of the map resolve. A hidden id produces no result.

A nation may list old names in `former_names`. Search and a `#nation=` link still find those, and the map shows the current `short_name`. Holy Empire of Sanbreque (nation 23) is still found by Haltor. Verillian Empire (nation 21) is still found by Selmira. Its capital is Verillia: that name is the capital row in `data/settlements.csv`, and the capital star, its popup, and search use it. Basileia Rhomania (nation 25) is still found by Haldortel. Its capital is Constantinople, the city formerly named Dortelhal, in province 499. Province 562 is a city named Haldortel again. Kingdom of Foxglade (nation 128) is still found by Galzan. Holy Order of Eternea (nation 75) is still found by Liitham. Atlantis (nation 154) is still found by Ulselryn. The Sevarian League (nation 30) is still found by Arkas. Its capital is Batrade, the coastal city formerly named Kasarkasarkas, in province 116. Province 109 is a city named Arkas again. Great Yuan (nation 156) is still found by Kasli. Empire of Tolvarra (nation 113) is still found by Ithgal. Its capital is Aurdun, in the same province as before. Quaethmor (nation 66) is claimed by Duy. Terra Dominuram Equus (nation 13) is still found by Ethar. The Verillian Empire's settlements were renamed on 27 Oct 2026, and those names are kept in `data/settlement_name_overrides.csv`.

Layers → Province IDs draws those same ids on the map once you are zoomed in. The zoom cutoff is `provinceLabelMinZoom` in `js/config.js`.

## Province hover

Moving the pointer over a published province opens a tooltip. It names the province and two building lines, read from that province's `mix` shares in `data/world.json` (the same pairs the click popup lists as Terrain).

Hills and mountains are added together. Forest and jungle are added together. The cutoffs are named constants in `js/building_yields.js`: `MINE_HILLS_MOUNTAINS_MIN_PERCENT` and `LUMBER_FOREST_JUNGLE_MIN_PERCENT`, both 20. Exactly 20% qualifies.

- `Mine: +2 iron (hills/mountains)` when hills plus mountains is at least 20%.
- `Mine: +1 iron (bog iron)` otherwise. A mine can sit on any terrain.
- `Lumber Camp: allowed (forest/jungle X%)` when forest plus jungle is at least 20%. X is that combined share.
- `Lumber Camp: not allowed (needs 20% forest/jungle)` otherwise.

`data/province_slots.json` states the same rule in `meta.rules`. `python3 tools/nb.py limits check` only compares each built count with that province's max. It does not score iron or lumber, so the tooltip does not call it. The click popup repeats the same two lines under the terrain shares.

```bash
node --test tests/building_yields.test.js
```

## Claims

Edit `data/claims.json`. Keys are nation ids as strings. `{}` means nothing is taken. `player` is the full name, shown as “Claimed by …” in the popup. `short` is the name in brackets after the nation on the map label, in the popup title, and in search. If `short` is left off, the page uses `player`, dropping a trailing parenthesis such as `(Grand Albion)`. A plain string still works and is treated as `player`.

```json
{
  "25": { "player": "Tom (Grand Albion)", "short": "Tom" },
  "23": { "player": "Sofia", "short": "Sofia" }
}
```

A taken nation is labeled like `Basileia Rhomania (Tom)` at its capital and in search. An unclaimed nation stays plain. The nation also gets a red hatch. Commit and push that file. A rebuild is not required. The fogged west is unchanged: these names are published nations, and the claim markers still drop out on a concealed province.

### `tools/nb.py` (routine data edits)

From the repository root, `python3 tools/nb.py` edits a few `data/` files with validation, a timestamped backup under `data/.nb-backups/`, a diff summary, and `python3 scripts/check_history.py` before the write sticks (failed checks restore the backup). Pass `--dry-run` immediately after `nb.py` to preview only.

Claims use **nation ids** (same keys as `claims.json`), not province ids:

```bash
python3 tools/nb.py --dry-run claim assign 25 "Tom (Grand Albion)" --short Tom
python3 tools/nb.py claim unassign 66
python3 tools/nb.py rename province 894 "Province of Khanbaliq (Hebei)"
python3 tools/nb.py rename settlement 2201-A Aldrillia
python3 tools/nb.py --dry-run transfer --from 26 --to 25 1201 1202
python3 tools/nb.py limits check
python3 tools/nb.py limits check --default-max 3 --type Fort
python3 tools/nb.py --dry-run flag set 8 ./zaneth.png
python3 tools/nb.py flag set 8 ./zaneth.png
python3 tools/nb.py --dry-run capital set 8 "Zaneth Hold"
python3 tools/nb.py capital set 25 "Constantinople"
python3 tools/nb.py --dry-run export
python3 tools/nb.py export --out ./sync/out
python3 tools/nb.py export --dry-run --out ./sync/out
```

`transfer` updates `data/world.json` (`nation_id` and nation `provinces` lists), matching rows in `data/province_slots.json`, and sector controllers in `data/sector_control.csv` for `<province>-A/B/C`. Provinces must currently belong to `--from`. For timeline-only ownership changes without retargeting the cycle-0 baseline, use history `transfers` in a snapshot instead.

#### Flags

`data/flags.json` maps a nation id string to a path under `assets/flags/`. The flags already in the repo are:

| Nation | Name in `data/world.json` | File |
| --- | --- | --- |
| 23 | Holy Empire of Sanbreque (major) | `assets/flags/holy-empire-of-sanbreque.png` |
| 21 | Verillian Empire (major) | `assets/flags/verillian-empire.png` |
| 30 | The Sevarian League (minor) | `assets/flags/the-sevarian-league.png` |

The page loads that JSON and shows the image on the nation popup, the search row, and the corner flag card. `scripts/check_history.py` requires each key to be a published nation and each path to be a file inside the repo.

`flag set` checks the file is a real PNG (signature, IHDR, per-chunk CRC, and IEND), copies it to `assets/flags/<slug>.png`, and sets that path in `data/flags.json`. The slug is the nation `name` with the trailing tier parenthesis removed, then lowercased, with every other run of non-letters and non-digits turned into a hyphen. For every nation in the current data that remainder is the same as `short_name`, which is why the three files above match. `--dry-run` prints the diff and does not copy. A real write backs up the previous JSON and, when replacing a PNG, the previous image, then runs the secrecy check and restores those backups if the check fails.

#### Capitals

The capital's place name is not stored on the nation.

- `data/world.json` stores where the capital sits: `capital_province` and `capital_xy` (map pixels). The star is drawn at `capital_xy`. A claimed nation's map label, such as `Basileia Rhomania (Tom)`, is `short_name` plus the claim short, anchored on that point. It is not the city name. `capital set` does not move the province or the point.
- The city name is the `type=capital` row in `data/settlements.csv` (`nation,province,name,type,port,sector_id`) whose province is that `capital_province`. On a capital province the row's sector is `<province>-A`. `js/map.js` `loadCapitalNames` maps the province id to that name. The capital star's title, the popup line `Capital: …` (when the name differs from `short_name`), and search all use it. If the row is missing, the page falls back to `short_name`.
- `data/infrastructure.json` does not list capital markers. `"capitals": true` makes the page synthesize them from the nation record and the settlements name.
- `data/settlement_name_overrides.csv` is not read by the page. `scripts/build_settlements.py` applies it after its built-in capital names, keyed by sector id, so a later rebuild keeps a hand-set name.

`capital set` renames that settlements row and writes the same name on `<capital_province>-A` in the overrides file. `settlements.csv` stays on its current newlines, so the edit is that one row. If a public trade route in `data/trade_routes.json` or a history snapshot names the old capital as `settlement` for this nation id, that string is updated too so the route still names the capital. The same backup and secrecy check apply. Names cannot contain commas or quotes, because the page splits `settlements.csv` on commas.

`capital move` moves the capital to another province that nation already owns. The old `type=capital` row becomes a city, and the target province's sector A (its city, or a new row copied from that province's city or main settlement) becomes `type=capital`. `capital_province` and `capital_xy` in `data/world.json` follow it. `capital_xy` is that settlement's marker in `data/infrastructure.json`, and the former capital gets a city place at the old point so the marker does not disappear. The province ledger (`capital` and sector A `map_label` in `data/province_slots.json`) is updated. Claims do not store a capital, so `data/claims.json` is left as it is unless a claim object already has a `capital` field. `--name` writes the place name on the new capital row and in `data/settlement_name_overrides.csv`. A move that changes nothing is not written, and CSV line endings and row order stay as they are. `--dry-run` prints every change and writes nothing.

```bash
python3 tools/nb.py --dry-run capital move 75 1333 --name "Lighthollow"
```

#### Season batch

`apply-batch` reads one CSV or JSON file and applies a season's province transfers, war start/end, capital moves, religion sets, and province renames. It uses the same checks as those commands. The whole file is validated first. Unknown ids, bad nations, and duplicate or conflicting rows are listed together, and nothing is written. `--dry-run` prints a JSON summary of the changes and the files they would touch. It works in either position: `nb.py --dry-run apply-batch FILE` or `nb.py apply-batch FILE --dry-run`.

A file is left untouched when the only difference would be a trailing newline. `data/wars.csv` is the list of active wars (`nation_a`, `nation_b`, `state`). The map does not draw it. The file format, with CSV and JSON examples, is in [docs/apply-batch.md](docs/apply-batch.md). Sample files are `examples/apply-batch.csv` and `examples/apply-batch.json`. Those samples show the shape only. They are not a season order.

```bash
python3 tools/nb.py --dry-run apply-batch season.json
python3 tools/nb.py apply-batch season.json --dry-run
```

#### Export

`export` does not commit or push. It runs `scripts/check_history.py` and `limits check` (built count against each province max, with no `--default-max`). If either check fails, it writes nothing. Otherwise it zips every file that differs from `HEAD`, plus untracked files under `data/` and `assets/`, into `DIR/map-<UTC stamp>.zip`. The default directory is `D:\NewBeginnings\sync\out` on Windows and `./sync/out` otherwise (`sync/` is gitignored).

`manifest.json` inside the zip has the base commit and one entry per path: `path`, `sha256`, and `status` (`added`, `modified`, or `deleted`). Added and modified hashes are the working-tree bytes, and those files are stored in the zip. A deleted path is listed with the SHA256 of the blob at `HEAD` and is not stored as file bytes. `--dry-run` (before `export`, or after it) runs the checks and prints that manifest, and does not create the zip.

#### Settlement markers

Settlement markers are the rows in `data/settlements.csv`. A city, town, or village is drawn at the `x`,`y` of the matching place in `data/infrastructure.json`. A capital is drawn at that nation's `capital_xy` in `data/world.json`. Each of those points is the inland spot farthest from the sector edge, the province edge, and the water. The page uses the stored point. It does not recompute a centroid.

`check markers` reports a marker that is outside its sector or province, in the water, or closer than `--min-px` to one of those borders. The default is 2 pixels. A sector whose land is thinner than that stays flagged, because the point is already as far inland as the land allows.

```bash
python3 tools/nb.py check markers
python3 tools/nb.py check markers --min-px 1
python3 tools/nb.py --dry-run settlement move 878-B --auto
python3 tools/nb.py settlement move 878-B --xy 5405.5 1682.5
python3 tools/nb.py settlement move --all --auto
```

Run tests: `python3 -m unittest tests/test_nb.py tests/test_marker_placement.py` and `node --test tests/building_yields.test.js`.

## Infrastructure

Edit `data/infrastructure.json`. The layer is Layers → Infrastructure, on by default. It is vector, so the icons and roads stay sharp past the raster. `"capitals": true` draws a star at every published nation capital, using the capital already stored on the nation.

Cycle 0 is already filled in. Every published province has a major city and a medium town. On a capital province the major city is the capital star, not a second marker. Each nation has roads between its own settlements, and each coastal nation has one port. Nothing crosses a border or the sea. Names and coordinates are stored in the file so they stay fixed. `python3 scripts/build_settlements.py` regenerates that catalog and writes `data/settlements.csv`. Regenerating replaces the cycle-0 places and roads, and drops the sector column, so run `python3 scripts/build_villages.py` afterwards.

A place is a `city`, `town`, `fort`, `port`, `shipyard`, `market`, `farm`, `mine`, or `lumber` camp. Give it a `province` id and the marker sits on that province's center, or give it `x` and `y` in map pixels. `nation` is the nation id. The popup shows the place name, its type, and that nation, with the player's short name in brackets when the nation is claimed. A road is a polyline through province centers: list those ids in `provinces`, in order. `points` is the same line written out as coordinates when it does not follow province centers. A road needs two provinces or two points. Cycle-0 roads are `points` that follow land, and each end is the city, town, or capital marker that end connects. The dashed line meets that icon. A marker move keeps any road end that sat on the old point.

```json
{
  "capitals": true,
  "places": [
    { "id": "fort-span", "type": "fort", "name": "Span Fort", "province": 1202, "cycle": 1 }
  ],
  "roads": [
    { "id": "coast-road", "name": "Coast road", "provinces": [562, 1201], "cycle": 1, "round": 2 }
  ]
}
```

`cycle` and `round` hold a feature until the history slider reaches that date. Leave both off and it is on the map from the start. A feature dated Cycle 1 appears for the whole of Cycle 1 and stays afterward. Add `round` when it should wait for that round inside the cycle. Cycle 0 treats a missing round as round 0, so a round 2 road is hidden on Start.

What appears depends on zoom. Markers and roads outside the current view are not drawn, so the full catalog does not have to sit in the page at once.

- Capitals from zoom 4.
- Major cities from zoom 5. Forts and shipyards, when a later cycle adds them, from zoom 5.
- Towns, ports, roads, markets, farms, mines, and lumber camps from zoom 6.

Forts that belong to a sector live in `data/buildings.csv`, not in the place list. The file ships with a header and no rows. A fort is drawn on this same Infrastructure layer from zoom 6, a small tower set just beside that sector's settlement so it does not cover the marker. It appears when the history slider reaches `cycle_built` and stays afterward. `status` is `done` or `building`. A fort that is still `building` is a faded scaffold instead of the finished tower. The popup reads Fort, the nation (with the player's short name in brackets when the nation is claimed), and the sector id. Concealed provinces and anything west of x = 3592 are left off.

```csv
nation,province,sector_id,building,cycle_built,status
Basileia Rhomania,562,562-A,fort,1,done
```

`nation` is the nation's short name, the same form as `data/settlements.csv`. `building` is `fort`. `province` and `sector_id` have to name a published sector that already has a settlement.

Roads are thin dashed tan lines. The other marks are small medieval icons in the map's navy, silver, and tan. Nothing in this layer is drawn in the fog: a concealed province, an unrevealed sea, or anything west of x = 3592 is left off, including a road that would only cross that ground. Commit and push after editing. A rebuild is not required.

A snapshot can add works for its own date. See History. Those entries follow the same types, the same zoom, and the same fog rule.

## Trade routes

Edit `data/trade_routes.json`. The layer is Layers → Trade routes, on by default. Cycle 0 ships with an empty list. A route appears when the history slider reaches its `cycle`, and its `round` when that is set, the same way a road does. Leave both off and it is on the map from the start. The lines are drawn at every zoom. Routes outside the current view are skipped.

Only a route with `"public": true` is published. `python3 scripts/check_history.py` fails the build if a route in this file, or in a snapshot, omits that flag or sets it to false. The page also drops a route that is not public.

`from` and `to` each name a nation id and a settlement. The settlement is a capital, city, town, or port already on the map. `kind` is `land` or `sea`. `goods` is the cargo text. `status` is `active` or `disrupted`.

A land route follows the roads between its two settlements. Where those roads do not meet, it crosses the land between the nearest road ends, and if that is not possible it follows a land path instead. It does not cross the sea. A sea route runs from port to port and stays on the water. When the named settlement is not itself a port, the nation's port is used. A route with no path, or one that would enter the fog, is left off the map.

Land routes are thin gold lines. Sea routes are thin blue lines. Each has a soft glow and no arrow. A disrupted route is red and dashed. The popup names the two settlements, the kind of route, the two nations with the player's short name in brackets when the nation is claimed, the goods, and the status.

```json
{
  "routes": [
    {
      "id": "grain-run",
      "public": true,
      "kind": "land",
      "status": "active",
      "goods": "Grain and wool",
      "from": { "nation": 25, "settlement": "Constantinople" },
      "to": { "nation": 26, "settlement": "Qua" },
      "cycle": 1
    }
  ]
}
```

Commit and push after editing. A rebuild is not required. A snapshot can add or remove routes for its own date. See History.

## Sectors

Every published province is split into sectors so a war can take part of it. The shapes are in `data/sectors.geojson`. Who holds them is in `data/sector_control.csv`. The layer is Layers → Sectors, on by default.

`python3 scripts/build_sectors.py` cuts each province with a Voronoi diagram. The seeds are the province's city (the capital, on a capital province), its town, and one interior point. The cells are clipped to the province. A province under 80,000 km² keeps the city and the town, so two sectors. A province under 20,000 km² stays one piece. Ids are stable: `<province>-A` is the city, `B` the town, and `C` the interior. If `data/sector_control.csv` already has rows, the script stops and does not write. Rebuilding the shapes would reset every holder to the province owner at cycle 0.

The control file is three columns:

```csv
sector_id,controller,cycle
562-A,25,0
562-B,26,1
```

`controller` is a nation id. Leave it empty for unclaimed. `cycle` is the history date. There is no round column. A row applies when the slider reaches that cycle and stays in force. A later cycle for the same sector replaces it. With no row yet, the sector stays with the province owner.

Record one sector for a cycle, or several in one call. This adds a row, or updates the row that is already on that cycle. Older rows stay, so the time slider can still show the earlier holder. The sector id has to exist, and the nation has to be on the published map. A concealed province, or one that is only sighted or charted, is refused: naming the holder would publish a front through the fog. If any row in the call is refused, nothing is written.

```bash
python3 tools/nb.py --dry-run sector set 562-B 26 6
python3 tools/nb.py sector set 562-B 26 6
python3 tools/nb.py --dry-run sector set 562-B 26 6 562-C 25 6
python3 tools/nb.py sector set --file front.csv
```

`562-B` is the sector, `26` is the nation id, `6` is the cycle. Repeat those three values for another sector. `--dry-run` prints one line per row it would write, then the diff, and does not change the file. `--file` is a CSV of the same three columns. A header row (`sector,nation,cycle` or `sector_id,controller,cycle`) is optional. Blank lines and lines starting with `#` are skipped.

```csv
sector,nation,cycle
562-B,26,6
562-C,25,6
```

List provinces whose every sector is held by someone other than the official owner. This only prints. It does not change owners. `--partial` adds the provinces whose sectors are split between holders, after that list.

```bash
python3 tools/nb.py sector warn
python3 tools/nb.py sector warn --partial
```

From zoom 6, each sector has a faint outline. A sector held by its province's owner keeps the owner's existing colour. A sector held by someone else uses the same occupation style as an occupied province: the owner's wash, the holder's diagonal stripe, and the holder's outline. Clicking a sector at that zoom, while Layers → Sectors is on, lights that sector only and names its place and its holder. A town, fort, or other place icon still takes the click. Below zoom 6, or with Sectors turned off, a click is the province again. Below zoom 6 those split sectors are drawn as one province in that same occupation style, using the holder who has the most sectors. Layers → Occupied territory is unchanged, and a whole-province occupation still draws exactly as it does today, on top of the sectors. Claimed-nations stripes are also unchanged. Turn Layers → Sectors off and the outlines, the sector occupation, and the villages all go away. The provinces then draw as they did before sectors.

Every sector has a settlement. Sector A keeps the province's major city, which is the capital star on a capital province. The town stays in the sector its marker already falls in. A sector with neither gets a village. `data/settlements.csv` is `nation,province,name,type,port,sector_id`. Village rows use type `village`. The names are built from the owning nation's syllables, the same way the cities and towns are. `python3 scripts/build_villages.py` fills `sector_id` and appends the villages. It does not move the cities, towns, or roads.

Villages are drawn only while Layers → Sectors is on, and only from zoom 7, so they do not crowd the towns at zoom 6. The marker is a smaller house. The popup shows the name, Village, and the nation, with the player's short name in brackets when that nation is claimed. A concealed province or a point west of x = 3592 is left off.

Sector control does not change the province owner. Taking every sector still shows occupation, not a transfer. A transfer stays a history `transfers` entry. Concealed provinces, and anything west of x = 3592, are left off the layer.

## Alliances

Layers → Alliances colours each bloc in one shared colour. It is off until you turn it on. Occupation stripes, claimed-nation hatch, and the nation colours underneath stay as they are: the wash is an overlay, and turning it off removes only that wash.

Membership is `data/alliances.csv`. The file ships with a header and no rows.

```csv
bloc,nation,role
Northern Crown,Basileia Rhomania,leader
Northern Crown,Atlantis,ally
Fox Pact,Kingdom of Foxglade,vassal
```

`bloc` is the shared name. `nation` is the nation's current short name, the same form as `data/settlements.csv`. `role` is `leader`, `ally`, or `vassal`. Every nation in a bloc uses that bloc's colour, including vassals. A nation can be in only one bloc. The colour follows the province owner on the history slider. A concealed province, and anything west of x = 3592, is left off. The popup names the bloc and the role while the nation is listed.

## Religion

Layers → Religion is off until you turn it on. It colours each province by the religion in `data/religions.csv`. The file ships with a header and no rows, so nothing is coloured until a religion is chosen.

```csv
target,id,religion,color
nation,25,Example,#2f6fbe
province,878,Example,
```

`target` is `nation` or `province`. `id` is that nation or province id. A province row overrides the religion of the nation that owns the province on the history slider. `color` is an optional hex colour. Leave it blank and the page picks a stable colour from the religion name. Concealed provinces are left off.

```bash
python3 tools/nb.py --dry-run religion set 25 "Example"
python3 tools/nb.py religion set province:878 "Example" --color #2f6fbe
```

A bare id is a nation when that number is a nation, or a province when it is only a province. When the number is both, use `nation:25` or `province:878`. The same `--dry-run`, backup, and secrecy check as the other edits apply. A rebuild is not required. `python3 tools/nb.py export` includes `data/religions.csv` when it has changed, because export packs changes under `data/`.

## History

The bar at the bottom of the map is the timeline. Dates live in `data/history/`. `index.json` is the slider order, earliest first. The page opens on the last file.

```json
["cycle-0.json", "cycle-1.json"]
```

`cycle-0.json` is the start of the slider. A transfer there is the painted original owner of a province a later snapshot gives away, not the current owner. Later files are one date each and list only what changes. Copy the pattern, add the file name to `index.json`, commit, and push. Do not rebuild the political tiles to the latest owner. The checklist is `docs/history-maintenance.md`.

```json
{
  "id": "cycle-1-round-2",
  "cycle": 1,
  "round": 2,
  "label": "Cycle 1 · Round 2",
  "war": "War of the Example",
  "transfers": [{ "province": 1201, "owner": 25 }],
  "occupations": [{ "province": 1202, "occupier": 25, "war": "War of the Example" }],
  "colonies": [{ "province": 1236, "owner": 25, "stage": "outpost" }],
  "reveals": { "provinces": [1147], "seas": ["test-reach"] },
  "fog": { "provinces": [1148] },
  "markers": [
    { "kind": "battle", "x": 6500, "y": 2500, "name": "Battle of the Span", "text": "Fought on the bridge." }
  ],
  "works": [],
  "seas": [],
  "infrastructure": {
    "places": [{ "id": "fort-span", "type": "fort", "name": "Span Fort", "province": 1202 }],
    "roads": [{ "id": "coast-road", "name": "Coast road", "provinces": [562, 1201] }],
    "remove": []
  },
  "trade": {
    "routes": [
      {
        "id": "grain-run",
        "public": true,
        "kind": "land",
        "status": "active",
        "goods": "Grain and wool",
        "from": { "nation": 25, "settlement": "Constantinople" },
        "to": { "nation": 26, "settlement": "Qua" }
      }
    ],
    "remove": []
  }
}
```

`label` is the slider text. Without it the map writes `Cycle 1 · Round 2`, or `Start (Cycle 0)` for cycle 0.

These fields accumulate as the slider moves forward:

- `transfers` change who owns a province. `owner` is a nation id. `null` makes it unclaimed. Ownership accumulates until a later transfer. The page falls back to `world.json` for a province that has never been listed, and that file is the latest owner, so the first change has to be paired with a Cycle 0 row for the owner painted in `data/flat.geojson`. `python3 scripts/check_history.py` rejects a missing or current-owner baseline. Occupation does not change the owner.
- `reveals.provinces` and `reveals.seas` lift fog. Once revealed, a province or sea stays revealed.
- `works` add man-made land. A later snapshot can update the same id. `"status": "removed"` takes it off the map.
- `infrastructure.places` and `infrastructure.roads` add forts, ports, roads, and the other works from Infrastructure. An entry with no `cycle` starts on this snapshot's date. The same `id` in a later snapshot updates it. `infrastructure.remove` lists ids to take off the map from that date on, including a capital star (`capital-25` is Basileia Rhomania's).
- `trade.routes` add routes for that date. The fields match Trade routes, and `"public": true` is required. An entry with no `cycle` starts on this snapshot's date. The same `id` in a later snapshot updates it. `trade.remove` lists ids to take off the map from that date on.
- `seas` add a named sea zone. The rings are the zone. It stays fogged until `reveals.seas` lists its id.
- `colonies` update one province at a time. A province you leave out keeps its previous stage.

These fields replace the active list when the snapshot includes the key, and stay as they were when the key is absent. Use `[]` to clear them.

- `occupations` are provinces held in a war. The owner does not change. Players can hide the stripes with Layers → Occupied territory. The popup reads `Owned by X, occupied by Y (war: name)`. A snapshot that includes this key replaces the whole list, so occupations that continue have to be copied forward. Leave the key out to keep the previous list.
- `markers` are battles and armies. `kind` is `battle` or `army`. `x` and `y` are map pixels. `text` is the popup. Layers → Battles & armies toggles them.

A colony `stage` is `outpost`, `colony`, `integrated`, or `abandoned`. An outpost is a light tint and a dotted outline in the colonizer's color. A colony is the same treatment, a little stronger. `integrated` becomes normal ownership and keeps that owner. `abandoned` removes the colony.

`fog.provinces` hides published provinces until a later snapshot reveals them. Cycle 0 leaves this empty, so the eastern map the site already shows stays visible. A hidden province draws in the fog color. Clicking it says Unexplored, and search will not find it. Revealing an id lifts that fog from that date onward.

The slider also filters `data/infrastructure.json`, `data/trade_routes.json`, and `data/sector_control.csv`. A place, road, or route with `cycle` and `round` appears once the slider reaches that date and stays afterward. A sector row applies from its `cycle` the same way, and a later row for that sector replaces it. Sector control does not transfer the province.

### Man-made land

Works are new land drawn on top of the sea. The painted tiles do not change. Use province ids from 9000 up. `type` is `land_bridge` or `reclaimed`. `status` is `done` or `building` (`under construction` also works). `building` draws a dashed outline. `owner` is a nation id.

`rings` is one polygon in map pixels, `[x, y]`, the same coordinates as infrastructure. The first ring is the outline. Further rings are holes. The shape has to sit entirely at x ≥ 3592. A point on the wrong side of that line drops the whole work.

```json
{
  "id": 9001,
  "name": "Constantinople Span",
  "type": "land_bridge",
  "status": "building",
  "owner": 25,
  "rings": [[[6472, 2368], [6488, 2368], [6488, 2648], [6472, 2648], [6472, 2368]]]
}
```

The polygon is drawn at every zoom. Close up, it is the real outline. Zoomed out, a thin bridge keeps a stroke about 3.5 screen pixels wide so it does not disappear, and a very small work also gets a dot at its center. Search the id, for example `9001`. If that land does not exist on the current date, the slider moves to the date it was built and the map opens it. Province IDs, once you are zoomed in, labels these the same way as other provinces.

### What must stay off the map

Snapshot files, `data/infrastructure.json`, `data/trade_routes.json`, `data/sectors.geojson`, `data/sector_control.csv`, `data/settlements.csv`, `data/buildings.csv`, and `data/alliances.csv` are public. Do not put a hidden province id, a hidden name, a hidden nation, or a coordinate inside a hidden province in them. Until the reveal rebuild, that hidden area is still every point with x < 3592. The page drops geometry that crosses the fog line, and a click west of it only says that the western lands are unexplored. `python3 scripts/check_history.py` checks the history files, the infrastructure catalog, the trade routes, the sectors, the settlements, the buildings, and the alliances before deploy. A trade route that is not `"public": true` fails that check. So does a sector whose controller is not a published nation, a sector with no settlement, a village that is not inside its sector, a fort in a sector that has no settlement, or an alliance nation that is not on the published map.

## Zoom

Thresholds live in `js/config.js`.

- Below `politicalOpaqueUntil` the political map is solid.
- By `politicalFadeEnd` it has faded to `politicalTintOpacity` over the terrain, and province borders have faded in. That fade finishes before native zoom, while the picture is still sharp.
- Province id labels start at `provinceLabelMinZoom` and stay available through the closest zoom.
- `overzoomLevels` is how many steps past native resolution the map allows. Native resolution is `native_zoom` in `data/meta.json` (6 for the current 12000×5600 sheet). The source art is 5.5 km per pixel, so the raster cannot get sharper than that. In Auto, Political, and Depth, zoom 7 through 9 crossfades, across `flatFadeStartOffset` to `flatFadeEndOffset` past native zoom, to a flat board: solid nation colors, crisp province and nation outlines, and a flat opaque fog over uncharted water. Known sea keeps the depth-shaded tiles in Auto and Depth (Political paints the flat sea colour). Terrain does not make that crossfade. The terrain painting stays on at every zoom, including the closest, still using the fogged terrain artwork. Infrastructure stays vector on top: capitals from zoom 4, major cities from zoom 5, and towns, ports, and roads from zoom 6.

Reload the page after editing the numbers. A rebuild is not required unless the image size or the province borders change. Borders live in `data/flat.geojson`, which the build writes. Each shared border is simplified and smoothed once, so the two neighbors use the same line and the fill matches the outline. Do not draw the hidden west into that file; the fog feature is a plain rectangle.

The view control can force Political, Terrain, or Depth. Past native zoom, land becomes the same flat board in Auto, Political, and Depth. Known sea stays on the depth-shaded tiles in Auto and Depth, and on the flat sea colour in Political. Uncharted water stays under the fog. Terrain stays on the terrain painting.

## Minimap

The corner overview is `assets/overview.webp`, a low-resolution copy of the fogged political map. The build refreshes it. A red rectangle shows the current view. Click or drag the overview to move the main map. The control collapses, and it starts collapsed on narrow screens.

## Publish

`.github/workflows/pages.yml` deploys with GitHub Actions whenever `main` changes. The build job uploads the site. The deploy job publishes it, and if GitHub has not indexed the `github-pages` artifact yet it waits and tries the deploy once more. After a successful deploy it fetches `deploy.txt`, `index.html`, and `data/claims.json` from the live site and fails if they are not this commit.

In the repository settings, open **Settings → Pages → Build and deployment** and set **Source** to **GitHub Actions**.

The site is https://nobuchan702.github.io/new-beginnings-map/

## Round world

The next rebuild reads width and height from the source rasters. The canvas those rasters describe is 22400×5600 pixels at 5.5 km per pixel. The known world stays at x 0–12000. The new eastern strip is x 12000–22400. x = 22400 is the same meridian as x = 0, and both edges are open sea.

`data/meta.json` gains `"wrap_x": true` when the build runs. Until that rebuild, the committed meta has no `wrap_x`, and the page keeps today's bounds, tiles, and click behaviour. With `wrap_x` on, the map scrolls east-west without a wall. Tile columns wrap with `((x % n) + n) % n`. Clicks and the province lookup use x modulo the map width. Routes, claims, infrastructure, and the highlight images are drawn on the copy nearest the view. The overview rectangle splits in two when the view crosses the seam.

Native zoom, the tile pyramid, `lookup.png` (still scale 4), and `lookup_width` all follow the raster. Nothing in the client hardcodes 12000 or 22400.

## Fog states and reveal bundle

Fog is per province. The order is **hidden < sighted < charted < explored**. The GM writes `source/reveal/fog.json` as `{"<id>": "<state>"}`. An id that is not listed is hidden, except a province that already sits entirely east of x = 3592 on the base map: that one stays explored, so an empty bundle publishes the known world and nothing else.

`hidden_west_of` remains. Land west of that line stays hidden unless the bundle names it. The build still refuses to publish a hidden id, a coordinate inside a hidden province, or artwork that is not the parchment fog on hidden land.

| State | What the player gets |
| --- | --- |
| hidden | Fog art only. Lookup id 0. Absent from `world.json`, search, and outlines. A fog shape in `flat.geojson` may cover the area. |
| sighted | Coastline silhouette, a flat sighted tint, and a world.json record `{id, state, coastal, xy, deposits}` with coastal deposits only. |
| charted | Terrain art, terrain and mix, surface deposits, the native power's name, and landmarks marked `charted`. |
| explored | Everything the bundle holds for that id. |

The bundle lives in `source/reveal/` and is gitignored with the rest of `source/`. The GM generates it. The build merges it into the base rasters. It does not invent eastern geometry.

| File | Role |
| --- | --- |
| `fog.json` | Id to state for every revealed id |
| `provinces.json` | Revealed provinces only, fields already limited to the state |
| `province_ids.png` | Full-size id raster; only revealed ids are painted |
| `political.png`, `terrain.png`, `depth_zones.png` | Full-size, fogged where hidden; sighted coasts are silhouettes |
| `deposits.json` | Revealed deposits: province, code, name, luxury, worked_by, effect |
| `landmarks.json`, `natives.json`, `winds_currents.json`, `hazards.json` | Revealed items only |

A leak fails the build with `SystemExit`. That includes a published id missing from `fog.json` when it is not legacy east, a deposit or landmark or native record above that province's state, a hidden id in a raster or JSON file, and a coordinate inside a hidden province. `python3 scripts/check_history.py` uses the same rule on the public files: x < 3592 still fails, and so does a point inside a fog polygon, unless it sits in a province the bundle has revealed.

Clicking fog says **Uncharted waters/lands**.

## Resources layer

After `wrap_x` is on, Layers gains Resources, Winds & currents, Hazards, and Landmarks. They read `data/deposits.json`, `data/winds_currents.json`, `data/hazards.json`, and `data/landmarks.json`. The build writes those from the bundle. With nothing newly revealed they are empty arrays (or empty wind and hazard objects). They are not baked into the tiles.

Deposit marks sit on the province centroid from two zoom steps below native resolution. The fourteen codes are Fe, Ag, Gm, S, Gt, Na, Sp, Dy, Hw, Hr, Fu, Pe, Wh, and Sf. The tooltip shows the name, the effect, who works it, and a luxury note. Winds are arrows along a band. Currents are polylines with a mark at the end, and they are dropped where they cross land. Hazards are tinted areas. Chokepoints are X marks. Landmarks are diamonds. All of them follow the east-west wrap.

The legend is the collapsible box `#map-legend`. It lists terrain classes, those resource marks, winds and currents, hazards, and the four fog states. Steppe, savanna, taiga, dunes, and volcanic appear only once a revealed province uses them. Their colours are `#AAAA70`, `#B8AA62`, `#346244`, `#EED698`, and `#5C504C`.

## Income helper

`scripts/deposit_income.py` is a public-data calculator. It does not open a sheet or the reveal bundle.

```bash
python3 scripts/deposit_income.py data/deposits.json owners.csv data/buildings.csv data/trade_routes.json
```

`owners.csv` is `province,nation,status`. Status is `none`, `outpost`, `colony`, or `integrated`. `none` and `integrated` pay the full deposit. A colony pays half of each number, rounded down. An outpost pays nothing. The buildings file is the existing `data/buildings.csv` shape. A deposit pays only when that province has the building the rule names.

| Code | Building | Income |
| --- | --- | --- |
| Fe | Mine | +2 iron |
| Ag | Mine | +5 gold and no iron |
| Ag | Market | +1 gold |
| Gm | Mine | +3 gold (luxury) |
| S | Mine | +1 iron and +1 powder |
| Gt | Farm | +2 food and +50 manpower |
| Na | Farm or Market | +2 food, +1 gold, and +1 powder |
| Sp | Market | +5 gold (luxury) |
| Dy | Lumber Camp or Market | +2 gold (luxury) |
| Hw | Lumber Camp | +2 timber |
| Hr | Farm | +1 food and +1 horses |
| Fu | Lumber Camp or Port | +3 gold (luxury) |
| Pe | Port | +3 gold (luxury) |
| Wh | Port | +2 gold and +1 food |
| Sf | Mine | +3 iron |

A slash means either building pays the package once. Silver's mine and market are separate lines, so both pay when both are built. A mine on Ag or Gm pays gold instead of iron.

An active standing deal in `data/trade_routes.json` pays +2 gold to each endpoint for every distinct luxury named in `goods` (Gems, Spices, Dyes, Furs, Pearls). A disrupted route does not.

The GM's sheet, which this repo does not edit, gains two columns on the province tab, `deposit` (the code) and `deposit_status`, and two columns on the nation Resources tab, `powder` and `horses`.

## Season clock

`python3 tools/nb.py season` prints the live cycle, the in-game year, the season, and that season's window. With no date it uses the current time in America/Los_Angeles. A `YYYY-MM-DD` is midnight on that date in that zone. An ISO datetime with no offset is also Pacific time. `--json` prints one object.

The schedule is `data/season_clock.json`. Cycle 1 starts `2026-10-28T12:00:00` Pacific, which is year 1100. Each later cycle is seven calendar days and one year, and it ends the next Wednesday at 12:00 PM Pacific. Wednesday 11:59 AM is still Winter of the cycle that is ending. Wednesday 12:00 PM starts the next cycle. Spring is Thursday and Friday, Summer is Saturday and Sunday, and Autumn is Monday and Tuesday. The hours from Wednesday noon until Thursday are Opening, the start of the new cycle before Spring resolves. Moving `cycle_1_start` is the one-line reschedule. The history labels agree with the year rule: Cycle 1 is 1100, Cycle 2 is 1101, and so on through Cycle 5 (1104). Those files do not record a real-world date.

```bash
python3 tools/nb.py season
python3 tools/nb.py season 2026-12-07 --json
python3 tools/nb.py season 2026-11-04T11:59:00-08:00
```

## Province counts

`python3 tools/nb.py counts` prints nations whose province count after history, up to a cycle, differs from the `provinces` list in `data/world.json`. The default cycle is the latest snapshot. `--sheet FILE` also compares a CSV of nation id or name, and a count. It only prints. It does not change the files.

The page does not read `nations[].provinces` or `nations[].province_count`. The only province-count label is the nation popup line (`territoryLine` in `js/map.js`). It counts `appliedProvinceIds`, which calls `territoryIds` in `js/political_fill.js`. The owner of each province is the history fold used for the borders: transfers and integrated colonies up through the selected cycle, otherwise `provinces[].nation_id` when that province has never been transferred. An occupation is counted for the occupier. Concealed provinces are left out. From cycle 2, Bryn and Neth are added to The Iron North. The click highlight uses that same list. Search, the flag card, claim markers, and the legend do not show a count. A province that already has a history transfer keeps that owner until a later snapshot says otherwise, so editing `nation_id` in `world.json` alone does not move it. The deploy gate runs `tests/political_fill.test.js` and fails if a displayed count differs from that applied fold, or if the popup goes back to the static `nations[].provinces` list.

```bash
python3 tools/nb.py counts
python3 tools/nb.py counts --cycle 4
python3 tools/nb.py counts --sheet export.csv
```

## Map changelog

`data/map_changelog.jsonl` is an append-only log, one JSON object per line: `date`, `pr`, `commit`, `files`, and `summary`. `python3 tools/nb.py changes` prints it. `--since YYYY-MM-DD` keeps that date and later. `--since` also accepts a commit recorded in the log. A pull request that changes `data/`, `js/`, `assets/`, or a history file has to append a line. Editing or deleting an existing line fails the check.

A line can leave `commit` null and record it later. Append a new line with the same `pr`, the merge commit, `"corrects": "commit"`, and an empty `files` list. `changes` shows that commit on the earlier line and labels the new line `commit correction`. `--since` that commit starts at the earlier line.

```bash
python3 tools/nb.py changes
python3 tools/nb.py changes --since 2026-12-01
```

## Ledger, build queue, and state of play

Player stocks and build queues are not in this repository. The rules are. `docs/ledger.md` is the workflow: set `NB_LEDGER_DIR` to a directory outside the clone, seed opening balances, log each order, and regenerate state from the commands. Answer a question about a stock or a finish season only by running the command and quoting the output.

Standard builds and recruits finish at the end of the season they are ordered in. Heavy builds (Port, Fort, Guildhall, University, Warships) finish at the end of the next season. An order placed in Opening is timed as the Winter that ended when that Opening began: standard work finishes at that Wednesday noon, and heavy work finishes at the end of the next Spring. `builds list` and `builds due` recompute those finishes from `data/build_classes.json`, so orders already in the queue follow the table. The full rule, including cycle 1 Opening, is in `docs/ledger.md`.

```bash
export NB_LEDGER_DIR=/path/outside/this/clone
python3 tools/nb.py season
python3 tools/nb.py builds due
python3 tools/nb.py state
python3 tools/nb.py settle-check --sheet export.csv
```

## Batch sheet writes

`tools/sheets_writer.py` writes absolute cell values to a Google Sheet for jobs such as a batch of XP updates. It uses the Sheets API (`google-api-python-client`). `--credentials` accepts either a service-account JSON file or an authorized-user token JSON. The file's `type` selects which: `service_account`, or `authorized_user` with `refresh_token`, `client_id`, and `client_secret`. `--token` is the same authorized-user file and refuses a service-account JSON. `SHEETS_CREDENTIALS` or `GOOGLE_APPLICATION_CREDENTIALS` may point at either kind. An authorized-user token is refreshed when the access token is missing or expired. Do not commit the file.

```bash
python3 tools/sheets_writer.py \
  --spreadsheet SPREADSHEET_ID \
  --token /path/to/authorized-user.json \
  --checkpoint /tmp/xp.sheets-checkpoint.json \
  --input xp.json \
  --dry-run
```

`authorized-user.json` is the file `google.oauth2.credentials.Credentials.to_json()` writes, or any JSON object with those three fields:

```json
{"type": "authorized_user", "client_id": "...", "client_secret": "...", "refresh_token": "..."}
```

Values go out with `valueInputOption=RAW`, in batches, so a second run of the same cells does not append and does not depend on what was there. HTTP 429 and quota responses wait and retry. A checkpoint file records the ranges that landed, and a re-run skips those ranges unless the values changed. The run then reads the ranges back and reports any cell that does not match. `--dry-run` prints the ranges and does not call the API or update the checkpoint.

```bash
python3 tools/sheets_writer.py \
  --spreadsheet SPREADSHEET_ID \
  --credentials /path/to/service-account.json \
  --checkpoint /tmp/xp.sheets-checkpoint.json \
  --input xp.json \
  --dry-run
```

`--credentials /path/to/authorized-user.json` is the same token file as `--token`. The checkpoint and the read-back are unchanged.

`xp.json` is a list of ranges:

```json
{
  "ranges": [
    {"range": "XP!A2:C2", "values": [["province-1", 10, 4]]}
  ]
}
```

Install the client with `pip install -r scripts/requirements.txt`. The unit tests use a fake client and do not call Google.

## Hidden west

Until the rebuild, the live site still uses the western rectangle. The player map keeps the fog artwork from `political.png` and `terrain.png` for every pixel with x < 3592. Provinces that touch that line are left out of `data/world.json`, `data/lookup.png`, and the outline tiles. The depth layer uses the same fog art on that side, not the raw depth raster. The build stops if the western artwork still shows land against sea, or if a hidden province id or a `removed_americas` name would be written out. After the reveal bundle is in use, that rectangle is the legacy rule underneath the per-province states above: the old west stays fog unless `fog.json` reveals it, and the eastern strip stays fog until the same file reveals it.
