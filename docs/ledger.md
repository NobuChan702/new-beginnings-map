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

The public table is `data/build_classes.json`, adopted 16 Nov 2026. Standard builds and recruits finish at the end of the next resolution season after the order. Heavy builds finish two resolution seasons out. Heavy items are Port, Fort, Guildhall, University, and Warships. There is one Fort class: a fortress or a castle uses Fort's timing. Anything else, including recruits, roads, farms, mines, markets, lumber camps, and print shops, is standard. The command computes the finish. Do not type one. A `finish` field on a hand-written line is ignored.

Resolution seasons, in order, are Spring, Summer, Autumn, Winter, then Spring of the next cycle. The clock is `data/season_clock.json`. A cycle is Wednesday noon to the next Wednesday noon, Pacific time. Spring is Thursday and Friday, Summer is Saturday and Sunday, Autumn is Monday and Tuesday, and Winter is Wednesday 00:00 until Wednesday 12:00.

Opening is Wednesday noon until Thursday. It is not a resolution season. An order placed during Opening finishes on the same schedule as an order placed in the Winter that just ended: the next resolution season is Spring of the cycle Opening belongs to. A standard order finishes at the end of that Spring. A heavy order finishes at the end of that Summer. The stored season stays Opening, so the record shows when it was actually ordered.

An order placed in Winter finishes in the next cycle. Standard Winter work finishes at the end of next Spring. Heavy Winter work finishes at the end of next Summer. An order placed in Autumn finishes at the end of Winter if it is standard (same cycle, and that Winter ends the same Wednesday at noon) and at the end of next Spring if it is heavy.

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

A later line `{"id":"b-0001","kind":"complete","note":"resolved with the season"}` marks it. `cancel` works the same way. The command marks an open order once and refuses a second mark.

No rule in this repo states a different construction time. `data/province_slots.json` limits how many of a type a province may hold, and whether a lumber camp or a port is allowed. It does not say how many seasons the work takes. The queue does not re-check those limits. Map history can split a cycle into rounds. A round is not a build season.

Winter on this clock is twelve hours. A standard build ordered in Autumn therefore finishes at Wednesday noon, which is only hours after Autumn ends. That is the clock plus the next-season rule, not a second duration table.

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

## Winter settlement

`settle-check` compares the ledger through the end of that cycle's Winter with the sheet. It prints only rows that differ. The difference is ledger minus sheet. A resource the sheet does not have is not a mismatch. A nation the ledger does not have is compared as zero.

```bash
python3 tools/nb.py settle-check --sheet export.csv --cycle 6
```

`None.` means every sheet figure matches. The expected columns are the same as the import file above.

## Examples

`tests/fixtures/example_builds.jsonl`, `tests/fixtures/example_ledger.jsonl`, and `tests/fixtures/example_sheet.csv` are fake. The nations are Redexample and Blueexample. They show the file shape for tests and for this document. They are not a campaign.
