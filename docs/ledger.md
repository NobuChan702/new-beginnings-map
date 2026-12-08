# Ledger and build queue

Muse keeps player stocks and the build queue in a private directory, not in this repository. The repository is public and the map is fogged. A stock, a queue, or a ledger line committed here is a leak. The commands compute balances and finish seasons from the files. They are not remembered.

Answer a player question about assets or build timing only by running these commands and quoting the output, never from memory.

## Where the files live

Create a directory outside the clone and point the tools at it:

```bash
export NB_LEDGER_DIR=/path/outside/this/clone
```

`--ledger DIR` overrides the variable for one command. It may sit before or after the subcommand. The path must not be inside the working tree. A path inside the repo, including a relative `data/` or a symlink that lands there, is refused and nothing is created. `.gitignore` also ignores `ledger/`, `builds.jsonl`, `ledger.jsonl`, and `state-of-play.md` so a slip does not get committed. Do not point the variable at `tests/fixtures`. Those files are fake examples.

The directory holds two append-only JSONL files:

| File | What a line is |
| --- | --- |
| `builds.jsonl` | One order, or a later `complete` / `cancel` for that order id |
| `ledger.jsonl` | One resource event |

Blank lines and lines that start with `#` are skipped. One JSON object per line. Do not edit a line after it is written. A correction is a new line.

## Every pass

1. `python3 tools/nb.py season` and `python3 tools/nb.py builds due`. Quote those when a player asks what finishes, or when.
2. Log the order (below), then `python3 tools/nb.py state`. `--out` must be a path outside the repo. That file replaces the hand-written state of play. Its header says it was generated, and when.
3. In Winter, export the sheet and run `python3 tools/nb.py settle-check --sheet export.csv --cycle N`. Quote the mismatches. Fix them with adjustment lines or by fixing the sheet. Do not edit old ledger lines.

`--dry-run` before the subcommand prints the line and does not append it. It also works after `builds add`, `builds complete`, `builds cancel`, `ledger add`, and `ledger import-opening`.

## Build timing

The public table is `data/build_classes.json`. It was adopted on 16 Nov 2026 and corrected on 7 Dec 2026. Standard builds and recruits are ready at the end of the same resolution season they are ordered in. Heavy builds are ready at the end of the next resolution season. Heavy items are Port, Fort, Guildhall, University, and Warships. One warship uses that same heavy timing. There is one Fort class: a fortress or a castle uses Fort's timing. Anything else, including recruits, roads, farms, mines, markets, lumber camps, and print shops, is standard. The command computes the finish. Do not type one. A `finish`, `finish_cycle`, or `finish_season` field on a hand-written line is ignored.

Resolution seasons, in order, are Spring, Summer, Autumn, Winter, then Spring of the next cycle. The clock is `data/season_clock.json`. A cycle is Wednesday noon to the next Wednesday noon, Pacific time. Spring is Thursday and Friday, Summer is Saturday and Sunday, Autumn is Monday and Tuesday, and Winter is Wednesday 00:00 until Wednesday 12:00.

| Ordered in | Standard finish | Heavy finish |
| --- | --- | --- |
| Spring | end of that Spring | end of that Summer |
| Summer | end of that Summer | end of that Autumn |
| Autumn | end of that Autumn (Wednesday 00:00) | end of that Winter (Wednesday noon) |
| Winter | end of that Winter (Wednesday noon) | end of next Spring |
| Opening | end of the Winter that just ended | end of the next Spring |

Opening is Wednesday noon until Thursday. It is not a resolution season. Opening of cycle N is timed as Winter of cycle N-1, the Winter that ended at the Wednesday noon when this Opening began. That is the same Winter the previous table used for Opening. A standard Opening order finishes at the end of that Winter. A heavy Opening order finishes at the end of the next Spring, which is Spring of cycle N. The stored season stays Opening, so the record shows when it was actually ordered.

On the clock, Opening of cycle 2 is 4 Nov 2026 at noon. A standard order placed then finishes at that same noon (end of Winter, cycle 1, year 1100). A heavy order placed then finishes at the end of Spring of cycle 2 (7 Nov 2026 at midnight, year 1101). During the Opening window a standard order is already past its finish season, so `builds due` lists it under "finish season already passed" until it is marked complete.

Cycle 1 starts on Opening, so the clock has no Winter before it. A standard order in Opening of cycle 1 is refused. Record it as Winter of cycle 1 when it should finish with the first Winter. A heavy order in Opening of cycle 1 finishes at the end of Spring of cycle 1 (31 Oct 2026 at midnight).

A farm ordered with `--date 2026-12-07` is Autumn of cycle 6 (year 1105). It is standard, so it finishes at the end of that Autumn, `2026-12-09T00:00:00-08:00`. The Port ordered in cycle 6 Autumn is heavy, so it finishes at the end of cycle 6 Winter, `2026-12-09T12:00:00-08:00`.

## Orders already queued

`builds list`, `builds due`, and `state` recompute every finish from the order's cycle, season, and item and from `data/build_classes.json`. The order line in `builds.jsonl` does not store a finish. Orders already in the queue follow this table the next time those commands run. Nothing is rewritten, and no correction line is appended, because there is no stored finish to correct. Do not edit old lines. A hand-written finish field stays in the file and is ignored.

```bash
python3 tools/nb.py builds list
python3 tools/nb.py builds due
python3 tools/nb.py state
```

`builds due` lists open orders whose computed finish is the current season, open orders still in the future (pending), and open orders whose finish season has already passed. Completed and cancelled orders stay in `builds list` and drop off `builds due`. Mark them when the sheet or the map catches up. The calendar does not mark them for you.

```bash
python3 tools/nb.py builds add \
  --nation 25 --item Farm --qty 1 --location "Province 1201" \
  --note "order sheet" --source "message 12" --date 2026-12-07
python3 tools/nb.py builds add \
  --nation 25 --item Port --qty 1 --location "Province 1201" \
  --cycle 6 --season Autumn --source b-0001
python3 tools/nb.py builds due --season 6/Autumn
python3 tools/nb.py builds list --nation 25
python3 tools/nb.py builds complete b-0001 --note "resolved with the season"
python3 tools/nb.py builds cancel b-0002 --note "player withdrew"
```

A hand-written order is the same object:

```json
{"id":"b-0001","kind":"order","nation":"25","item":"Farm","qty":1,"location":"Province 1201","cycle":6,"season":"Autumn","note":"order sheet","source":"message 12","date":"2026-12-07"}
```

The line has no finish field. `builds list` computes Cycle 6 Autumn 1105 for that farm. A later line `{"id":"b-0001","kind":"complete","note":"resolved with the season"}` marks it. `cancel` works the same way. The command marks an open order once and refuses a second mark.

No rule in this repo states a different construction time. `data/province_slots.json` limits how many of a type a province may hold, and whether a lumber camp or a port is allowed. It does not say how many seasons the work takes. The queue does not re-check those limits. Map history can split a cycle into rounds. A round is not a build season.

Winter on this clock is twelve hours, Wednesday 00:00 until Wednesday noon. A standard build ordered in Autumn finishes when Autumn ends, at Wednesday 00:00, which is when those twelve hours begin. A heavy build ordered in Autumn finishes at Wednesday noon, the end of that Winter. A standard build ordered in Winter finishes at that same noon. That is the clock plus the same-season rule.

## Resources

`data/ledger_resources.json` names the resources the income rules already use, plus research. Canonical names: gold, food, timber, iron, research, powder, manpower, horses. `research_points`, `research points`, and `rp` are research. Any other name is kept, so a new resource does not need a code change. Timber is the income-script name. A column called wood stays wood.

Each line is one nation and one resource. `kind` is `opening`, `income`, `spend`, `loss`, `capture`, `trade`, or `adjustment`.

- Opening is the seeded stock. One opening per nation and resource. The amount is the balance (zero is allowed).
- Income and capture add a positive amount.
- Spend and loss subtract. Write a positive magnitude (`40` spent removes 40). A negative number subtracts its magnitude too.
- Trade and adjustment are signed. Positive receives or adds. Negative pays or removes. Zero is refused.
- An opening with no cycle and no date applies before every season. Any other line needs a cycle and season, or a date. A bare date is local midnight, the same rule as `nb.py season`. Opening on a Wednesday date is Winter, because midnight is still before noon. Pass `--season Opening` or a time after noon to record Opening.

The balance through a season is the opening plus every included delta. Events later than that season are left out. Events in that season count. Do not also log a spend that is already inside the opening figure. Seed the sheet, then log only what happens after that moment.

```bash
python3 tools/nb.py ledger add --kind opening --nation 25 --resource gold --amount 100 \
  --reason "seeded from the Resources tab" --source "export 2026-12-07" --cycle 6 --season Autumn
python3 tools/nb.py ledger add --kind spend --nation 25 --resource gold --amount 40 \
  --reason "Farm at Province 1201" --source b-0001 --date 2026-12-07
python3 tools/nb.py ledger add --kind adjustment --nation 25 --resource gold --amount -3 \
  --reason "sheet had 3 gold too many" --source "settle-check cycle 6" --cycle 6 --season Winter
python3 tools/nb.py ledger balance --nation 25 --at 6/Winter
python3 tools/nb.py ledger history --nation 25
```

A hand-written spend:

```json
{"id":"e-0002","kind":"spend","nation":"25","resource":"gold","amount":40,"cycle":6,"season":"Autumn","date":"2026-12-07","reason":"Farm at Province 1201","source":"b-0001"}
```

To seed a whole sheet at once, export CSV and import. This writes opening lines only, and it writes nothing if any of those nation/resource pairs already has an opening.

```bash
python3 tools/nb.py ledger import-opening export.csv --cycle 6 --season Autumn
```

Wide CSV, header required, names matched loosely (`nation`, `nation_id`, `id`, `name`, `short_name`, or `player`, plus one column per resource):

```csv
nation,gold,food,timber,iron,research,powder,manpower,horses
25,100,40,10,8,3,0,50,1
```

`Research Points` and `RP` are read as research. A blank cell is skipped. Long CSV is `nation,resource,amount` (those header words, or `balance` / `qty` / `value` / `stock` for the amount).

## State of play

```bash
python3 tools/nb.py state --date 2026-12-07
python3 tools/nb.py state --nation 25 --out /path/outside/this/clone/state-of-play.md
```

The report is the season header, then one section per nation that appears in the ledger or the queue. Stocks are the ledger through that season. Due, pending, and overdue builds come from the queue. Province counts reuse the history count (`nb.py counts`): transfers and integrated colonies up through that cycle, otherwise the province's `nation_id` in `world.json`. A label that is not a published nation says so. The header is stamped with the time the command ran.

An NPC with nothing in the ledger does not get `Stocks: None.` The line points at `npc state`, which reads the Resources export. A nation is an NPC when `nation_id_map.csv` in the ledger directory, or the economy export there, says its tier is NPC. A player nation with no ledger lines still shows `None.`

## Winter settlement

`settle-check` compares the ledger through the end of that cycle's Winter with the sheet. It prints only rows that differ. The difference is ledger minus sheet. A resource the sheet does not have is not a mismatch. A nation the ledger does not have is compared as zero.

```bash
python3 tools/nb.py settle-check --sheet export.csv --cycle 6
```

`None.` means every sheet figure matches. The expected columns are the same as the import file above.

## Examples

`tests/fixtures/example_builds.jsonl`, `tests/fixtures/example_ledger.jsonl`, and `tests/fixtures/example_sheet.csv` are fake. The nations are Redexample and Blueexample. They show the file shape for tests and for this document. They are not a campaign.

## NPC tools

NPC stocks, tech, buildings, wars, and experience checks use the same private directory. The repository stays public. Put the exports in `NB_LEDGER_DIR` (or pass a path outside the clone). A path inside the working tree, including a symlink that lands there, is refused. `tests/fixtures/npc/` is a fake campaign (Pelmora, Tarmeld, Quelmor, and the rest). It is not game data.

Names are resolved in one place. The normaliser strips a trailing ` (Player)` or ` (Name)`, a leading `The `, and a trailing ` — ANNEXED`, then casefolds. `nation_id_map.csv` (`nation_name,nation_id,sheet_id,capital_province,tier,provinces`) and `claims.csv` (`map_name,nation_id,ledger_name,player,...`) live in the ledger directory. An optional `aliases.csv` there is `alias,canonical`. A name that matches two ids, or none, is reported. It is not guessed.

| Put this file in the ledger directory | Export |
| --- | --- |
| `resources.csv` | Game Sheet, Resources tab. A title row is skipped when the first cell is not `Nation`. Then `Nation,Gold,Food,Timber,Iron,Manpower`. |
| `npc_tech.csv` | Muse `npc_tech.csv`, or the Game Sheet Tech tab. A title row is skipped the same way. The sheet header is `Nation,Arms,Sail,Crown,Craft,Lore,Focus Track (+25%)`. Focus is stored in lowercase. |
| `economy_state.csv` | Muse economy snapshot. Header is `nation,tier,provinces,inc_gold,inc_food,inc_timber,inc_iron,inc_manpower,upk_gold,upk_food,starting_force_manpower,stock_gold,stock_food,stock_timber,stock_iron,stock_manpower,upk_timber,upk_iron,upk_manpower,net_gold,net_food,net_timber,net_iron,net_manpower,manpower_cap,prelaunch_gold,prelaunch_food,prelaunch_timber,prelaunch_iron,prelaunch_manpower`. There is no cycle. The file is often stale. |
| `buildings-current.csv` | Buildings export. Header `nation,province,sector_id,building,cycle_built,status`. |
| `wars.csv` | Game Sheet, Wars tab. Row 1 is a note. Row 2 is `War Name,Attackers (incl. allies),Defenders (incl. allies),Started (Cycle),War Score (0–100%, attacker's view),Score Bar,Status,Peace Terms,Casualties`. |
| `experience.csv` | Experience Ledger sheet. Passed to `xp check`. Row 1 is the header. Row 2 is a rules banner with only column A filled, and it is skipped. |
| `nation_id_map.csv`, `claims.csv`, `aliases.csv` | Name key. Aliases are optional. |

CSV may be CRLF or LF, with or without a UTF-8 BOM.

### NPC state

```bash
python3 tools/nb.py npc state --cycle 6 --season Autumn
python3 tools/nb.py npc state --summary --cycle 5 --season Autumn
python3 tools/nb.py npc state --nation 701 --cycle 6 --season Autumn --json
python3 tools/nb.py npc state --all --cycle 6 --season Autumn --out /path/outside/this/clone/npc-state.md
```

With no `--resources`, `--tech`, `--economy`, `--buildings`, or `--wars`, the command reads the filenames in the table from the ledger directory. An explicit path overrides that file. `--cycle` and `--season` go together. Omitting both uses the current season.

The report uses the same header and the same due / pending / overdue block as `nb.py state`. It adds income, upkeep, net, tech, active buildings, in-progress buildings, and ongoing wars. Stocks prefer the Resources export. Stocks taken from `economy_state.csv` are marked `STALE source`.

Every NPC in the nation map or the economy export is listed. A nation with no spend, no research, and no builds in that cycle prints:

```text
No spend / No research / No builds this cycle
```

It is not dropped. Spend and research come from `ledger.jsonl` lines in that cycle (a spend line, or any non-opening research line). Builds come from queue orders placed in that cycle and from buildings rows whose parsed order is that cycle. `npc state --summary` counts the NPC nations that have income and none of those three. That count is the cycle failure detector: income was recorded, and nothing was spent, researched, or built.

`--all` also lists nations whose tier is not NPC. The failure count stays the NPC nations. `--nation` prints one nation of any tier.

### Building import

```bash
python3 tools/nb.py builds import-buildings /path/outside/buildings-current.csv --dry-run
python3 tools/nb.py builds import-buildings /path/outside/buildings-current.csv --only-status building --nation Pelmora
python3 tools/nb.py builds import-buildings /path/outside/buildings-current.csv --supersede-lump npc-lump
```

Each row is appended to `builds.jsonl`. The source is `buildings:` plus a hash of the row, so a second import skips rows already present. Old lines are not rewritten. Blank lines are skipped. A status with an unquoted comma is joined back into one field. `The Pelmora` and `Pelmora` are the same nation.

Timing is read only from `status`, and the year is turned into a cycle with `data/season_clock.json` (year 1100 is cycle 1):

- `completes end of <Season> <YYYY>` is the sheet's stated completion.
- A date such as `7 Dec 2026` is the order moment. A bare date is local midnight, the same rule as `nb.py season`.
- `ordered Autumn C6` is that cycle and season.
- `ordered C5 settlement` is Winter of that cycle.
- `C5 makeup step` does not set the order cycle. The date does. A makeup step with no date is not imported.

The class table in `data/build_classes.json` still computes the finish. Standard work (Mine, Market, Lumber Camp, Farm, Road, Print Shop, Scriptorium, and the rest of the non-heavy list) finishes at the end of the order season. Heavy work (Port, Fort, Guildhall, University) finishes at the end of the next season. A row is flagged, and left as written, when the stated completion is earlier than the order or when it disagrees with that rule. The note on the new queue line keeps the sheet text. Nothing is silently corrected.

`7 Dec 2026` is Autumn of cycle 6, year 1105. A row that says `C5 makeup step, 7 Dec 2026; completes end of Spring 1105` was ordered in that Autumn. End of Spring 1105 is earlier than the order, so the row is flagged.

`active` and `built` rows are imported and then marked complete. If the status has no order season, the row is placed in Winter of `cycle_built` (cycle 0 uses Winter of cycle 1) and listed under `Assumed season:`. `VOID` rows are skipped and listed. `--supersede-lump` appends `cancel` lines for open orders whose id starts with that prefix or whose source is that tag, and only when this import actually appends rows. The lump lines stay in the file.

### Experience check

```bash
python3 tools/nb.py xp check \
  --ledger-csv /path/outside/experience.csv \
  --wars /path/outside/wars.csv \
  --cycle 5 --season Autumn
```

The war sheet has no fought, won, or decisive columns. The command checks that an entry exists. It does not compute XP amounts.

A nation is checked when it is a party to a war that is Ongoing, that Ended in the cycle, or that Started in the cycle. Several names in one cell are split on commas, semicolons, `+`, and `and`. For each of that nation's Experience Ledger rows (Standing Army and Home Fleet; a later duplicate pair wins), a notes entry or the Updated cell must mention the cycle (`C5`, not `C15`) or the cycle's year. `Training C5` and `C5 training` are the training accrual, not a battle entry. The report lists:

- nations owed a battle-XP entry
- any ledger nation, at war or not, with no training entry for the cycle
- war parties with no ledger row
- ledger nations with no Home Fleet row
- duplicate nation and force pairs

`--json` on `npc state` and `xp check` prints the same facts as a JSON object.
