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

NPC stocks, tech, buildings, wars, experience checks, subject views, and the special-NPC checklist use the same private directory. The repository stays public. Put the exports in `NB_LEDGER_DIR` (or pass a path outside the clone). A path inside the working tree, including a symlink that lands there, is refused. `tests/fixtures/npc/` is a fake campaign (Pelmora, Tarmeld, Quelmor, and the rest). It is not game data.

Names are resolved in one place. The normaliser strips a trailing ` (Player)` or ` (Name)`, a leading `The `, and a trailing ` — ANNEXED`, then casefolds. `nation_id_map.csv` (`nation_name,nation_id,sheet_id,capital_province,tier,provinces`, and an optional `control`) and `claims.csv` (`map_name,nation_id,ledger_name,player,...`) live in the ledger directory. An optional `aliases.csv` there is `alias,canonical`. An optional `name_aliases.csv` is `alias,nation_name`. The same normaliser is applied to those aliases. A name that matches two ids, or none, is reported. It is not guessed.

| Put this file in the ledger directory | Export |
| --- | --- |
| `resources.csv` | Game Sheet, Resources tab. A title row is skipped when the first cell is not `Nation`. Then `Nation,Gold,Food,Timber,Iron,Manpower`. |
| `npc_tech.csv` | Muse `npc_tech.csv`, or the Game Sheet Tech tab. A title row is skipped the same way. The sheet header is `Nation,Arms,Sail,Crown,Craft,Lore,Focus Track (+25%)`. Focus is stored in lowercase. |
| `economy_state.csv` | Muse economy snapshot. The governing stock record. Header is `nation,tier,provinces,inc_gold,inc_food,inc_timber,inc_iron,inc_manpower,upk_gold,upk_food,starting_force_manpower,stock_gold,stock_food,stock_timber,stock_iron,stock_manpower,upk_timber,upk_iron,upk_manpower,net_gold,net_food,net_timber,net_iron,net_manpower,manpower_cap,prelaunch_gold,prelaunch_food,prelaunch_timber,prelaunch_iron,prelaunch_manpower`. Optional columns, named wherever they sit in that header: `status`, `spend`, `research`, `builds`, and `cycle`. `status` may be `integrating` or `annexed` (`annex` counts as `annexed`). `spend`, `research`, and `builds` are `1`, `yes`, or `true` when that activity happened. When `cycle` is set, those three count only for that cycle. When `cycle` is absent, they count for the cycle the gate is judging. The required header has no cycle. The file is often stale. |
| `buildings-current.csv` | Buildings export. Header `nation,province,sector_id,building,cycle_built,status`. |
| `wars.csv` | Game Sheet, Wars tab. Row 1 is a note. Row 2 is `War Name,Attackers (incl. allies),Defenders (incl. allies),Started (Cycle),War Score (0–100%, attacker's view),Score Bar,Status,Peace Terms,Casualties`. |
| `experience.csv` | Experience Ledger sheet. Passed to `xp check`. Row 1 is the header. Row 2 is a rules banner with only column A filled, and it is skipped. |
| `nation_id_map.csv`, `claims.csv`, `aliases.csv` | Name key. Aliases are optional. `nation_id_map.csv` may add `control` (`player` or `npc`). Blank control keeps the tier rule. `tier` stays the size. |
| `vassal_loyalty.csv` | One subject row. Header `subject,overlord,tier,origin_class,since_cycle,cycles_served,support_pts,leniency_pts,overlord_threat,discontent,basis,last_roll,last_outcome,last_cycle_rolled,notes`. An optional `status` may be blank, `integrating`, `annexed`, `complete`, `completed`, or `independent`. Blank stays a subject. `complete`, `completed`, and `independent` are not subjects. |
| `unions.csv` | One integration. Header `senior,junior,type,cycle_formed,cycles_left,status`. `type` is the kind of union, such as `annex`. `status` is `integrating` while it runs, `annexed` for the same closing-gate class (`annex` counts as `annexed`), and `complete` or `completed` when it is finished. A junior whose status is not `complete`, `completed`, or `independent` is a subject. |
| `coalitions.csv` | One candidate or row aimed at a target. Header `row_type,target,target_threat,candidate,ring,links,candidate_provinces,target_provinces,grievance_pts,relations_pts,war_pts,basis,last_roll,last_outcome,last_cycle_rolled,status,members,feasibility,notes,lockout_until_cycle,diplomacy_penalty`. |
| `name_aliases.csv` | Optional. Header `alias,nation_name`. Looked up in the main ledger, then the specials ledger. `name_aliases_csv` in `npc_runner.json` replaces that search with one path. A starting-armies row under an alias counts as that nation. |
| `starting_armies.csv` | Opening army baseline. Header `nation,tier,provinces,coastal,levy,infantry,cavalry,siege,warship,transport,land_units,army_size,fleet_size,location,upkeep_gold,upkeep_food`. `army_size` and `fleet_size` are an integer, or a size class: `Tiny`, `Small`, `Medium`, `Large`, `Huge`, or `None`. Blank and `None` mean no force. Case and surrounding spaces do not matter. The cell is kept as written (trimmed), with a rank (`none` 0, `tiny` 1, `small` 2, `medium` 3, `large` 4, `huge` 5) and with the integer when the cell is an integer. A report prints that cell. A count uses the integer when the cell has one, and the rank otherwise. Any other non-blank value is an error and names the file, the line, and the column. Leave size words as they are. Do not rewrite them as integers. |
| `npc_personality.csv` | Header `nation,personality,cycle_rolled,seed`. A special class is `expansionist`, `colonizer`, or `underdog`. Keep this file in exactly one folder: the specials ledger, or the main ledger if it is not in the specials ledger. |
| `specials_growth.csv` | A log of growth passes. Header `nation,cycle,type,provinces,levels_before,levels_after,note`. `levels_before` and `levels_after` (and any other column whose name contains `level`) are one integer or a `/`-separated list of integers, such as `4/4/4/4/4`. The report prints that text. A comparison walks each track when both sides have the same count, and uses the greater track otherwise. `cycle` may be omitted when the note names the cycle (`C6` or `cycle 6`, not `C16`). A note such as `no backfill` is printed as written. No migration of older integer cells. |
| `special-npc-traits-GM-ONLY.md` | Private trait sheet. A preamble, then one heading per class (`Expansionists`, `Colonizers`, `Underdogs`). Under each class, one heading per nation. Bullets are `Trait name: description`, with the turn effect in that same line. Each nation has 7 trait bullets and 1 weakness. A weakness is a heading or bold label whose text contains `weakness` (any case), a line or bullet prefixed `Weakness:`, or a bullet that starts with `Weakness` then an em dash, an en dash, or a hyphen (`Weakness — `, `Weakness – `, `Weakness - `). A bullet whose label (the text before `:`) contains `weakness` counts too. Bullets under a weakness heading are the weakness until the next nation or class heading. A heading that is only the word `Weakness` does not itself count; the line under it does. A heading that already carries the weakness text, such as `Weakness: Thin Ice`, does count. Put that text on the heading or on the bullet under it, not on both, or the weakness count is 2. Signature and notes lines are not traits and not weaknesses: a line or bullet prefixed `Signature:` or `Notes:` (a dash works the same way), or a heading or bold label that is `Signature` or `Notes`. Bullets under that heading are skipped until the next nation or class heading. The checklist prints `traits 7/7, weakness 1/1`. Eight trait bullets and no weakness still flag. Lookup is `--traits`, then `NB_SPECIALS_TRAITS_PATH`, then `specials_traits_path` in `npc_runner.json`, then this filename in the specials ledger, then the main ledger. The report prints `Traits:` and that path. |

CSV may be CRLF or LF, with or without a UTF-8 BOM.

### NPC state

```bash
python3 tools/nb.py npc state --cycle 6 --season Autumn
python3 tools/nb.py npc state --summary --cycle 5 --season Autumn
python3 tools/nb.py npc state --nation 701 --cycle 6 --season Autumn --json
python3 tools/nb.py npc state --all --cycle 6 --season Autumn --out /path/outside/this/clone/npc-state.md
```

With no `--resources`, `--tech`, `--economy`, `--buildings`, or `--wars`, the command reads the filenames in the table from the ledger directory. An explicit path overrides that file. `--cycle` and `--season` go together. Omitting both uses the current season.

The report uses the same header and the same due / pending / overdue block as `nb.py state`. It adds income, upkeep, net, tech, active buildings, in-progress buildings, and ongoing wars. Stocks prefer the Resources export. Stocks taken from `economy_state.csv` are marked `STALE source`. When both files have the nation and gold, food, timber, or iron disagree, the line is `DIVERGES from economy_state by gold +30, iron -5`. The number is the Resources export minus `economy_state.csv`. Manpower is not part of that note.

Every NPC in the nation map or the economy export is listed. `npc state --summary` classifies every row of `nation_id_map.csv`, plus any economy row that is not already in that map. `player_nations` in `npc_runner.json` is an exclusion set: after alias resolution, exact membership makes that nation a player, before `control` and before `tier`. A near spelling does not match. When `control` is `player` or `npc` it decides the class. A blank `control` uses the tier: NPC is an NPC, and minor, regional, or major is a player. Any other tier, or a blank tier, is `unclassified`. The summary prints the total for each class, the counts that came from `control`, how many rows fell back to the tier, and how many were named in `player_nations`. Unclassified names are listed. They are not dropped. The same class decides `npc reconcile` and the idle detector (income, and no spend, research, or builds). A nation with no spend, no research, and no builds in that cycle prints:

```text
No spend / No research / No builds this cycle
```

It is not dropped. Spend and research come from `ledger.jsonl` lines in that cycle (a spend line, or any non-opening research line). Builds come from queue orders placed in that cycle and from buildings rows whose parsed order is that cycle. The summary also counts the NPC nations that have income and none of those three. That count is the cycle failure detector: income was recorded, and nothing was spent, researched, or built. Player and unclassified nations are not part of that count.

`--all` also lists nations whose tier is not NPC. The failure count stays the NPC nations. `--nation` prints one nation of any tier.

A nation that is an overlord, a subject, a senior, or a junior in `vassal_loyalty.csv` or `unions.csv` gets one extra line: `see npc subjects`. A coalition row alone does not add it.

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

### Subjects

```bash
python3 tools/nb.py npc subjects --cycle 6
python3 tools/nb.py npc subjects --nation Pelmora --cycle 6
python3 tools/nb.py npc subjects --cycle 6 --season Autumn --json
python3 tools/nb.py npc subjects --nation "Pelmora (Ada)" --cycle 6 \
  --vassals /path/outside/vassal_loyalty.csv \
  --unions /path/outside/unions.csv \
  --coalitions /path/outside/coalitions.csv
```

One block per overlord and subject. A vassal row and a union row for the same pair are one block. The loyalty lines are the tier, cycles served, discontent, last roll, last outcome, and whether a loyalty roll is due. A roll is due when `last_cycle_rolled` is blank or lower than `--cycle`. The union lines are the type, `cycles_left`, and status. `cycles_left` of 0 with a status other than `complete` or `completed` is flagged `finishes this cycle`. A negative `cycles_left` on that same kind of status is flagged `overdue`.

With no `--nation`, every pair is listed and every coalition row is listed. `--nation` prints two sides. `As overlord` is the pairs where that nation is the overlord or the senior. `As subject` is the pairs where it is the subject or the junior. Coalitions are then only the rows whose target is that nation, with the lockout. A lockout is in force when `lockout_until_cycle` is greater than `--cycle`. When the number is equal or earlier, the lockout has ended. A blank cell is no lockout. A row that names a nation the key does not know is listed under `Unknown nations`. The command does not guess.

An overlord cell may carry a player suffix, such as `Pelmora (Ada)`. The same normaliser strips that suffix before the name is matched, and `aliases.csv` / `nation_id_map.csv` still apply, so `Quelmor Annex` can match Quelmor when the alias file says so.

With no `--vassals`, `--unions`, or `--coalitions`, the command reads each filename from the main ledger, then the specials ledger. A file in the main ledger wins. The specials ledger is `--specials-ledger`, then `NB_SPECIALS_LEDGER_DIR`, then `specials_ledger_dir` in `<ledger>/npc_runner.json`, then the main ledger directory. A file that is in neither place is named under `Missing files` and is not created. An explicit path inside the repo is refused. The closing gate of `npc run` uses that same directory search for `vassal_loyalty.csv` and `unions.csv`. `vassal_loyalty_csv` and `unions_csv` in the ledger copy of `npc_runner.json` replace the search for that one file and do not fall through.

### Specials due

```bash
python3 tools/nb.py npc specials-due --cycle 6 --season Autumn
python3 tools/nb.py npc specials-due --cycle 6 --out /path/outside/this/clone/specials-due.md
python3 tools/nb.py npc specials-due --cycle 6 \
  --specials-ledger /path/outside/specials-ledger \
  --personality /path/outside/npc_personality.csv \
  --growth /path/outside/specials_growth.csv \
  --armies /path/outside/starting_armies.csv \
  --tech /path/outside/npc_tech.csv \
  --traits /path/outside/special-npc-traits-GM-ONLY.md
```

This is a private GM checklist. The text report starts with `GM ONLY`. It goes to stdout. `--out` also writes that text, and a path inside the repo is refused. `--json` carries the same header field.

`specials_growth.csv`, `starting_armies.csv`, and `npc_tech.csv` are read from the specials ledger. `special-npc-traits-GM-ONLY.md` is `--traits`, then `NB_SPECIALS_TRAITS_PATH`, then `specials_traits_path` in `<ledger>/npc_runner.json`, then that filename in the specials ledger, then the main ledger. A flag, env var, or config path that is set does not fall through to the directories. The report prints `Traits:` and the path it read, or `Traits: missing`. `npc_personality.csv` is read from the specials ledger first, then the main ledger. Keep that file in exactly one of those folders. When both have a copy, the specials ledger is used and the report says so. The report prints `Personality:` and the path that was read. The specials ledger is `--specials-ledger`, then `NB_SPECIALS_LEDGER_DIR`, then `specials_ledger_dir` in `<ledger>/npc_runner.json`, then the main ledger directory. The report names that directory on the line `Specials ledger:`. The closing gate of `npc run` uses the same order and names the same directory and the same traits path. `--specials-ledger` and `--traits` on `npc run` are the flags for that gate. A path inside this repo is refused. The example config sets `specials_ledger_dir` to `/PLACEHOLDER/specials-ledger` and `specials_traits_path` to `null`. Put the real directory, and the traits path when the file is not in either ledger, in the ledger copy. A level cell may be one integer or `4/4/4/4/4`. The checklist prints the cell as written. An `army_size` or `fleet_size` cell may be an integer or a size class (`Tiny`, `Small`, `Medium`, `Large`, `Huge`, or `None`; blank is no force). The checklist prints that cell as written too.

The nations are the `expansionist`, `colonizer`, and `underdog` rows in `npc_personality.csv`. Any other personality is listed under `Other personalities` and is not checked. For each special nation the report says:

- growth pass due, when `specials_growth.csv` has no row for that nation and cycle. A row whose `cycle` cell is that cycle counts, including a note that says `no backfill`. The note is shown. The command does not invent a backfill from the map. If the file has no `cycle` column, or the cell is blank, a note of `C6` or `cycle 6` is what ties the row to the cycle. The cycle cell wins over the note when both are set.
- trait sheet: missing nation section, a count other than 7 traits and 1 weakness, or a section filed under the wrong class. The line is `traits 7/7, weakness 1/1` when both match, and `traits 8/7, weakness 0/1` when they do not. A weakness is a heading or label containing `weakness` (any case), a line prefixed `Weakness:`, or a bullet that starts with `Weakness — ` (an em dash, an en dash, or a hyphen). Signature and notes lines are not counted. The accepted shapes are in the `special-npc-traits-GM-ONLY.md` row above.
- missing starting armies baseline, when `starting_armies.csv` has no row.
- missing tech row, when `npc_tech.csv` has no row. That file is the same export `npc state` reads.

`npc subjects` and `npc specials-due` read `data/world.json` and `data/history` in this clone. Province counts use history through `--cycle`, then the province's nation in `world.json`. `--world` may be another `world.json`, or a directory that contains `world.json` and `history/`. That file is public map data, so a path inside this clone is allowed.

Muse's `specials_growth.py` is not in this repository. A copy that still points at `map-push-autumn/data/` is reading a stale tree. Point that script at `data/` in a current clone of this repo, the same `world.json` and `history/` these commands read. The turn runner section has the `NB_MAP_DIR` change for that script, for `income.py`, and for `diffusion.py`.

`--json` on `npc state`, `npc subjects`, `npc specials-due`, and `xp check` prints the same facts as a JSON object.

`npc state`, `npc subjects`, `npc specials-due`, and `npc reconcile` all read `name_aliases.csv`. A name in that file resolves to the `nation_name` it lists.

### Name alias check

```bash
python3 tools/nb.py npc aliases --check
```

This only reports. It exits 0 even when the lists are not empty, and it writes nothing. It lists `nation_id_map.csv` nations that have no `starting_armies.csv` row under the nation name, the sheet id, or an alias, and it lists starting-armies names that resolve to no nation. Those two lists are what to type into `name_aliases.csv`. A bad alias file still exits 2 and names the line. A size cell that is not an integer and not a size class exits 2 and names the file, the line, and the column.

### Private ledger steps

Do this in the directory outside the clone. Do not commit the files.

1. Leave `levels_before` and `levels_after` as they are. `4/4/4/4/4` is valid. Do not rewrite the growth log.
2. Put `npc_personality.csv` in the specials ledger, or leave it in the main ledger, but not in both. `npc specials-due` prints `Personality:` and the path it read. Put `special-npc-traits-GM-ONLY.md` in the specials ledger, or in the main ledger if it is not there. Or set `specials_traits_path` in the ledger copy of `npc_runner.json` to that file, or set `NB_SPECIALS_TRAITS_PATH`. The report prints `Traits:` and the path.
3. Optional. Add a `control` column to `nation_id_map.csv`. Each cell is `player` or `npc`, or blank. Blank keeps today's tier rule. `tier` stays the size.
4. Optional. In the ledger copy of `npc_runner.json`, set `player_nations` to a list of names. Each name is matched exactly after alias resolution. Those nations are players even when `control` or `tier` says NPC. A shortened name is not a match.
5. Optional. Write `name_aliases.csv` with the header `alias,nation_name` in the main ledger, or in the specials ledger if the main ledger does not have it. If a copy is in both folders, a row in the main ledger wins and the specials file only adds aliases that are not already listed. Or set `name_aliases_csv` to one path, which replaces that search. Then run `python3 tools/nb.py npc aliases --check` and add a row for each gap you want joined. Income, `npc specials-due`, `npc subjects`, `npc state`, and `npc reconcile` use that file.
6. Leave `army_size` and `fleet_size` as they are. `Tiny`, `Small`, `Medium`, `Large`, `Huge`, and `None` are valid, and so is an integer. Do not rewrite size words as numbers.
7. Optional. In the ledger copy of `npc_runner.json`, `gate_waive_classes` defaults to `["subject", "integrating"]` when the key is absent. Set `[]` to turn both off, or name one class. `specials_traits_path` stays `null` unless the traits file is not in the specials ledger and not in the main ledger. `vassal_loyalty_csv` and `unions_csv` stay `null` unless those files are not in the main ledger and not in the specials ledger.

## Validation tools

These commands only read. A path inside the working tree, including a symlink that lands there, is refused. `--csv` and `--out` must be outside the repo. The nations in the examples are the fake ones in `tests/fixtures/npc/`.

### Resource reconcile

`economy_state.csv` is the governing stock record for NPCs. The Resources export is what the sheet shows. The delta is the export minus `economy_state`. Player nations are skipped. The class is the same one `npc state --summary` uses: `player_nations`, then `control`, then the tier (minor, regional, or major). Aliases and the same name normaliser as the other NPC commands still apply, so `The Tarmeld` and `Tarmeld` are one nation. `name_aliases.csv` applies here too.

```bash
python3 tools/nb.py npc reconcile
python3 tools/nb.py npc reconcile --nation Pelmora --resource gold --threshold 0
python3 tools/nb.py npc reconcile --threshold 5 \
  --resources /path/outside/resources.csv \
  --economy /path/outside/economy_state.csv \
  --csv /path/outside/reconcile.csv
```

Deltas are sorted by absolute size. Nations that appear in only one of the two files are listed. Unresolved names are listed and not guessed. The command exits 1 when a delta is larger than `--threshold` (default 0), when an NPC nation is in only one file, or when a name is unresolved. That exit is what a gate uses. `--csv` writes those exception rows and nothing else.

`npc state` prints `DIVERGES from economy_state by ...` on a nation whose Resources stocks and `economy_state` stocks disagree.

### Building ownership and season rule

```bash
python3 tools/nb.py builds validate
python3 tools/nb.py builds validate \
  --buildings /path/outside/buildings-current.csv \
  --out /path/outside/builds-validate.txt
```

The command reads `buildings-current.csv` (the ledger copy, unless `--buildings` is set) and the queue. It reports two kinds of finding and exits 1 when there are any.

Ownership uses the history fold in `data/world.json` and `data/history`: transfers and integrated colonies through the latest snapshot, otherwise the province's `nation_id`. That is the same fold the map uses for borders. A sector id such as `12-A` is the province before the letter. A building whose province is owned by someone else, unclaimed, or missing from the map is a finding. `--world` may be another `world.json`, or a directory that contains `world.json` and `history/`. That file is public map data, so a path inside this clone is allowed.

A completion is impossible when the stated season is earlier than `data/build_classes.json`. Standard work is ready at the end of the order season. Heavy work is ready at the end of the next season. Opening counts as the preceding Winter. A stated season that is later than the rule is not impossible. A stored `finish_cycle` on a queue line is checked the same way. The line is not rewritten.

### Duplicate bookings

```bash
python3 tools/nb.py builds check
python3 tools/nb.py builds check --buildings /path/outside/buildings-current.csv
python3 tools/nb.py builds add --nation Redexample --item Farm --location "Province 10" \
  --cycle 6 --season Autumn --strict
python3 tools/nb.py builds import-buildings /path/outside/buildings-current.csv --strict
```

`builds check` flags two live bookings with the same nation, the same province, and the same building type. Case and punctuation are ignored. `Castle` and `Fort` are the Fort class. A province id, a sector id, and a place name are the same province when `data/province_names.csv` or `data/settlement_name_overrides.csv` gives that province the other name, or when the names are a close variant such as `Northwatch` and `Northwach`. Two different province ids do not match. A sheet row and the queue line imported from that same row are one booking, not two. A hand-booked order and an imported row are labelled `hand-booked and imported`. Two standing buildings are labelled `active-vs-active`. The command exits 1 when it finds any.

`builds add` and `builds import-buildings` run the same check. They print a warning and still write. `--strict` refuses the write and exits 1.

## NPC turn runner

The GM's turn scripts live outside this clone. `npc run` wraps them. It does not edit them. Paths in those scripts are hardcoded, so the config sets each stage's working directory. The config, the roll log, the floor, and every checkpoint stay in the ledger directory. A path inside this repo is refused, including a symlink that lands here. Do not commit a filled config.

`docs/npc_runner.example.json` has placeholder paths only. Copy it, then edit the copy:

```bash
export NB_LEDGER_DIR=/path/outside/this/clone
cp docs/npc_runner.example.json "$NB_LEDGER_DIR/npc_runner.json"
```

`--config` overrides that default. The file is JSON. Each stage has a name, the modes it belongs to, a kind (`script`, `report`, or `manual`), an `argv` list, a `cwd`, a `dry_argv` (`null` when the script has no dry-run), `writes` (files snapshotted before the stage and fingerprinted after), `ok_exit_codes`, `skip_exit_patterns`, `seeded`, `seed_rows_from`, and `manual_instructions`. Template values are `{cycle}`, `{season}`, `{seed_base}`, `{ledger}`, `{run_dir}`, and `{nation}`. A stage may set `foreach` to run `argv` once per name. `source` `csv` uses `path` and `column`, and `require_in` is a list of `{path, column}` the cell must also appear in. `source` `nation_id_map` reads `nation_id_map.csv` in the ledger directory. `key` is `sheet_id` (the default) or `nation_name`. `sheet_id` passes that cell. `nation_name` passes the canonical nation name: the map's `nation_name`, or the `nation_name` a `name_aliases.csv` row gives when the map cell is itself an alias. `filter` `starting_armies` keeps a row when its `nation_name`, its `sheet_id`, or an alias in `name_aliases.csv` appears in `starting_armies.csv` column `nation`. A starting-armies row under an alias counts as the nation. Matching uses the same name normaliser as the other NPC commands: case, extra spaces, a leading `The`, a trailing `(Name)`, and `— ANNEXED` do not keep two spellings apart. `name_aliases.csv` is the main ledger, then the specials ledger, unless `name_aliases_csv` names one file. The armies file is read from the specials ledger when one is set, otherwise from the ledger directory. `exclude` drops names without counting them as failures.

`income.py` exit 2 is an unplaced-building error. The example gives that exit its own message. Exit 1 is a `KeyError`. `coalitions.py` exit 1 with `no candidates to roll` is an OK skip. `reconcile_npc_resources.py` is import-only and is not a stage. `battle/resolve.py` is a hand-built battle with an entropy seed. Add a stage for it in the ledger copy when a sitting has a battle.

### Quick start

The log on disk stops at seed `2026111778`. Draws that were not logged went through `2026111806`. Set that floor once. Next is one past the higher of the log and the floor, which is `2026111807`.

```bash
python3 tools/nb.py rolls floor --set 2026111806
python3 tools/nb.py rolls next
python3 tools/nb.py npc run --mode settlement --cycle 6 --season Winter --dry-run
python3 tools/nb.py npc run --mode settlement --cycle 6 --season Winter
python3 tools/nb.py npc run --list
python3 tools/nb.py npc run --status RUN_ID
python3 tools/nb.py npc run --resume RUN_ID --confirm STAGE
python3 tools/nb.py npc run --resume RUN_ID --confirm gates
python3 tools/nb.py npc run --rollback RUN_ID --stage STAGE
```

Replace `RUN_ID` and `STAGE` with the names the run prints. `--ledger DIR` may sit before or after the subcommand, as with the other ledger commands. `--dry-run` before `npc run` is the same switch.

### Modes

The example config is the order. `--mode season` is personality and intent, then the growth tick, then war steps:

1. Manual prep. Hand-build the `npc_cycle.py` inputs JSON.
2. `npc_cycle.py --cycle N`. It seeds itself from OS entropy and records a Roller line. `--dry-run` is its dry-run. The counter does not steer it.
3. `specials_growth.py --cycle N --apply`. Dry-run omits `--apply`.
4. Manual war steps.

Running season and settlement both applies growth twice. Run the mode for the sitting you are in.

`--mode settlement` is the end-of-cycle order:

1. `audit_check.py`. Exit 1 when a check fails. The example runs the same command on a dry-run, because the check does not write. `--forms` is optional. A null value, or a value that still says `PLACEHOLDER`, is omitted instead of being passed as a path. Put a real forms file in the ledger copy when you have one.
2. Manual. Book union rows and update `INTEGRATION_SHARES`.
3. `income.py` once per nation, then `trade_income.py` once. Income takes one sheet name. The example's `foreach` is `{"source": "nation_id_map", "key": "sheet_id", "filter": "starting_armies"}`. `key` defaults to `sheet_id`. Set it to `nation_name` when the script wants the nation name instead of the sheet id. That still passes the canonical nation name, not the alias written in `starting_armies.csv`. A row is included when its `nation_name`, its `sheet_id`, or a `name_aliases.csv` alias is in `starting_armies.csv`, so a sheet code or an alias still matches. A name with no armies row is `skipped: no starting_armies.csv row` and is not a failure. `exclude` drops names on purpose. A dry-run prints how many nations matched. Exit 1 (`KeyError`, unknown sheet or no armies row that still got through) and exit 2 (unplaced building) are collected, the other nations still run, and the stage fails with those names listed. Resume repeats failed and not-yet-run names. Each nation's stdout is in the run directory, and one combined report is written beside them. `trade_income.py` stays a single run. Then a manual step applies those lines on the sheet. Add `--blockaded` in the ledger copy when a route is closed. Do not put real names in the example. An older `foreach` that still says `source` `csv`, `column` `sheet_id`, and `require_in` on `starting_armies.csv` uses the same join, including aliases, and still passes `sheet_id`.
4. `diffusion.py`. No arguments. It rewrites `tech_diffusion.csv` and has no dry-run, so a dry-run skips it. It is before `npc_economy_step.py`.
5. `apply_research.py --apply-pending`. No dry-run. The runner snapshots `writes` before it runs. Then a manual research-discount step.
6. `npc_economy_step.py --apply` and `specials_growth.py --apply`. Dry-run uses the script default, which does not apply. `--out` in the example points at the run directory.
7. Manual. Player build and spend orders. The runner does not import them.
8. Manual vassal prep (`cycles_served`, threat, points), then `vassal_loyalty.py run --cycle N --seed-base S`. Dry-run runs `list`.
9. `coalitions.py run`, then a manual step to add formed coalition rows.
10. Manual union progression, or a note that `npc_cycle.py` section 5 already moved them.

### Rolls

`rolls.jsonl` is the only seed source. There is no second counter file. A typed line is one JSON object with a `type`. A counter seed is a 10-digit integer. The series in use looks like `202611xxxx`. `resolve.py` and `npc_cycle.py` append Roller lines: a 64-bit entropy seed plus a timestamp and a run id. Those lines do not move the counter.

```bash
python3 tools/nb.py rolls next
python3 tools/nb.py rolls next --n 3
python3 tools/nb.py rolls floor
python3 tools/nb.py rolls floor --set 2026111806
python3 tools/nb.py rolls next --init
```

The log is not assumed to live in the ledger directory. The scripts append to a hardcoded path, and that path is `rolls_log` in the runner config. `rolls next`, `rolls roll`, `rolls append`, and `rolls floor` resolve it in this order: `--rolls`, then `NB_ROLLS_LOG`, then `rolls_log` in `<ledger>/npc_runner.json` when that file exists, then `<ledger>/rolls.jsonl`. The path must be outside the repo. If the file is not there, the command errors. It does not treat a missing log as empty. `--init` creates an empty log and does not truncate one that already exists. `rolls next` still only prints seeds. It does not append.

The floor file is `rolls_floor.json` in the same directory as that log, so the floor and the log stay together when the log is outside the ledger. `rolls floor --set` refuses a lower value. The runner reads the same log and the same floor.

Append one line in the existing key order. A missing `--target` omits that key. `--parts` is a JSON object.

```bash
python3 tools/nb.py rolls append \
  --type scout --cycle 6 --nation Redexample --target Blueexample \
  --basis 70 --parts '{"eyes": 1}' \
  --seed 2026111807 --roll 55 --outcome seen
python3 tools/nb.py rolls append --from-json '{"type":"scout","cycle":6,"nation":"Redexample","basis":70,"parts":{},"seed":2026111808,"roll":12,"outcome":"seen"}'
python3 tools/nb.py rolls roll --type scout --cycle 6 --nation Redexample --basis 70
```

`Redexample` and `Blueexample` are placeholders. A real append belongs in the private log, not in this repo. The command refuses a seed that is already in the log, and it refuses a counter seed below next. `rolls roll` draws the next seed under a lock, rolls `random.Random(seed).randint(1, 100)`, and appends. Roll-under passes when the roll is less than or equal to the basis. The outcome is `pass` or `fail`. The append is one write at the end of the file while the file is locked, so two writers do not interleave a line.

A seeded stage is given `{seed_base}` from `rolls next`. `seed_rows_from` is a CSV path (one seed per data row) or `count_new_rolls` (one seed per new counter line). After the stage, the new counter seeds in the log must be exactly those seeds. Any other set is a `SEED MISMATCH`. The run fails. The log is not rewritten and is not rolled back. Resume runs that stage again, and `rolls next` then follows whatever the log actually contains.

### Checkpoint, rollback, dry-run

Each run is `<ledger>/runs/<run_id>/`. `state.json` is replaced atomically. A stage is `pending`, `done`, `skipped`, `failed`, or `waiting_manual`. The record stores the exit code, timestamps, sha256 fingerprints of `writes`, the seeds handed out and the seeds found, and the stdout and stderr logs.

`--resume` skips a `done` stage whose fingerprints still match and warns when they have changed. That stage runs again. A `skipped` stage stays skipped. A `failed` stage runs again. A manual stage stops the run and prints its instructions. `--resume RUN_ID --confirm STAGE` marks that waiting stage done and continues. A dry-run does not stop on a manual stage. It prints the instructions, marks the stage skipped, and goes on. That skip belongs to the dry run only.

Before a stage with `writes`, the runner copies those files into the run directory. `--rollback RUN_ID --stage NAME` restores them. `rolls.jsonl` is append-only, so a rollback prints a warning and does not restore it.

`--dry-run` runs `dry_argv`. `null` means there is no dry-run and no read-only alternative, and the stage is skipped with a note. `list` is the read-only alternative for vassal loyalty and coalitions. A dry-run writes nothing in the ledger except the run directory. It does not append to `rolls.jsonl` and it does not change the floor. It prints `dry-run finished` when the dry procedure and the provisional gates are clean. A dry run always prints `PROVISIONAL (dry run):` and says that only a live run can clear. It never prints `CLEARED TO POST`.

### Closing gates

Both modes finish with the same gates, in-process: `npc state --summary` and `npc specials-due` for that cycle and season. The income-only gate then judges post-step state. A nation counts as active for the cycle when `economy_state.csv` shows `spend`, `research`, or `builds` for that cycle, or when this run's economy stage recorded that activity, or when the ledger, the build queue, or the buildings export already shows it. The Resources export is not that activity record. On a live run the gate opens `economy_state.csv` after the economy and growth stages finish. It does not keep a copy from the start of the run. When the economy stage's `writes` list names an `economy_state.csv`, that path is the governing file.

On a dry run the gate uses the economy and growth stages' planned output when the runner recorded it. That record is the stage stdout, or a `.json` file the stage wrote under the run directory. The JSON may be `{"cycle": 6, "nations": [{"name": "Redexample", "spend": true}]}` and `{"growth": ["Redexample"]}`. A line `activity: Redexample spend` or `growth: Redexample` counts too. `growth planned:` and `growth applied:` are the same line. When nothing was recorded, the gate still evaluates the files on disk. Either way the verdict is prefixed `PROVISIONAL (dry run):` and says that only a live run can clear. A dry run never prints `CLEARED TO POST`.

The run prints `NOT CLEARED TO POST` and exits non-zero when any of these is true:

- a nation still has income and no spend, research, or builds after that post-step check, and neither `income_only_allowlist` nor a class waiver covers it (the same name normaliser as the other NPC commands; a C5-makeup exclusion goes on the allowlist)
- a stage failed, or a manual stage was not confirmed
- `specials-due` has a finding, including a missing file, except a growth pass this run's growth stage applied or planned. Growth, armies, and tech are read from the specials ledger. Traits use the lookup above. The gate output names the directory and prints `Traits:` and the path.
- `reconcile` is enabled and `npc reconcile` would exit 1

`gate_waive_classes` defaults to `["subject", "integrating"]` when the key is absent. An empty list turns both off. `subject` waives a nation that is a subject in `vassal_loyalty.csv`, or a junior in `unions.csv`, whose status is not `complete`, `completed`, or `independent`. A blank status stays a subject. `integrating` waives a nation whose status in those files or in `economy_state.csv` is `integrating` or `annexed` (`annex` counts as `annexed`). Class membership is a static read of those CSVs. It does not use stage output, and a dry run reads the same files as a live run. The lookup is the one `npc subjects` uses when no `--vassals` or `--unions` path is passed: `vassal_loyalty_csv` or `unions_csv` in `npc_runner.json` when that key is set (that path does not fall through), otherwise the file in the main ledger, then the file in the specials ledger. The gate prints `vassal_loyalty.csv:` and `unions.csv:` with the path it read, the subject-row count in each file, and how many rows have status `integrating` or `annexed` and which file they came from. When the status column is not in a file, the gate says `status column not in this file` instead of a count of 0. When a file is not found, the gate prints a `WARNING` that the class waiver is inactive for that file and why, and the class line says `inactive` when no source for that class was read. It does not print a silent 0. Names match through `name_aliases.csv` and the same normaliser as the other NPC commands. The gate prints each class, its count of waived income-only nations, and those names apart from the named allowlist and the allowlist count. `--confirm gates` does not waive an income-only nation.

A growth pass that `specials-due` marks due is confirmed when a done stage named `specials_growth` or `specials_growth_tick` ran in this run. Live, that stage applied it. A dry run planned it, and the verdict stays provisional. If the stage output names nations, only those passes are confirmed. A stage that did not run does not confirm any pass. The gate prints `Growth passes applied by this run:` or `Growth passes planned by this run:`.

`reconcile` in the config is optional and off in `docs/npc_runner.example.json`:

```json
"reconcile": {"enabled": false, "threshold": 0, "resource": null}
```

`player_nations` is optional and empty in the example. It is the exclusion set described under NPC state. `name_aliases_csv` is optional. `null` means look in the main ledger, then the specials ledger, for `name_aliases.csv`. `specials_traits_path` is optional. `null` means the traits lookup continues to the specials ledger, then the main ledger. `vassal_loyalty_csv` and `unions_csv` are optional. `null` or absent means the class waiver looks in the main ledger, then the specials ledger. A path replaces that search for that file. `gate_waive_classes` is optional. Absent, it is `["subject", "integrating"]`.

Set `enabled` to true to diff `resources.csv` against `economy_state.csv` in the ledger directory. `threshold` is the same number as `npc reconcile --threshold`. `resource` is `gold`, `food`, `timber`, `iron`, or `null` for all four. A missing file fails the gate. `--resume RUN_ID --confirm gates` does not waive it. Fix the stocks, raise the threshold, or set `enabled` back to false and resume.

Specials findings are GM action items. A missing file does not skip or park a special. `--resume RUN_ID --confirm gates` confirms the findings that are listed. It does not waive an income-only nation. Fix the nation, add it to the allowlist, or leave it in an enabled waiver class, and resume. When nothing is blocking, a live run prints `CLEARED TO POST`. A dry run prints `dry-run finished` and never prints `CLEARED TO POST`.

### Map directory

`specials_growth.py` lines 17, 50, and 58 hardcode `BASE = '/home/hatch/workspace/new-beginnings'` and `map-push-autumn/data`. `income.py` reads the `map-push-scarlet` clone. `diffusion.py` reads `map-audit-exec`. Point all three at one current clone:

```python
import os
from pathlib import Path

# Default is data/ in the clone you start the script from.
# Set NB_MAP_DIR when the working directory is not that clone.
MAP_DIR = Path(os.environ.get("NB_MAP_DIR", Path.cwd() / "data"))
```

Use the same `NB_MAP_DIR` for all three. That directory should be `data/` in a current clone of this repo, the tree `npc subjects` and `npc specials-due` already read.
