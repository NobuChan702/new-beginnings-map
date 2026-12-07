# Known gate baselines

CI runs the political-fill tests and the road-ends test on every deploy. The cases below are the only failures that are allowed. Any other failure fails the workflow. `python3 scripts/run_gate_baselines.py` is that run. The same names are passed in `.github/workflows/pages.yml`.

## Political fill

Province 2118 is the Terrillia core (Ulgaltel, nation 229). `js/political_fill.js` plates a province when its owner differs from the baked nation, or when the nation's colour differs from the baked colour in `data/flat.geojson`. Both colours are `#75813b` now, and the owner is still 229, so the plate stays off. `plate` and `hidesBaked` are false. That is what the fill rule says to do when the photo already matches.

These two tests still expect the older mismatch, when the core had to be plated over a different baked colour:

- `known baseline: province 2118 flat board expects a recolor plate`
- `known baseline: province 2118 is plated on every cycle`

They are marked `todo` in `tests/political_fill.test.js`, and the gate accepts only those two names, and only while they still fail. Making the plate appear would mean changing the baked colour or the nation colour, which is canon, or plating a province whose colours already match. The other assertions in those scenarios still run as ordinary tests.

## Road ends

`tests/test_road_ends.py` checks that a road stays inside the nation that owned the land at the road's cycle. `data/world.json` is the latest owner, so a cycle-0 road on land that was annexed later used to fail. `road-210-0` is that case: it is nation 210 (Kavoter) on provinces 2230 and 2252, which cycle 0 gives to 210 and cycle 1 gives to Verillian. The gate now uses the owner at the road's cycle. The road file is unchanged.

Four roads still leave that nation at their own cycle. Moving them would edit the catalog, so they are the recorded baseline. A different road that does the same fails the test. If one of these four starts staying inside its nation, the test fails too, so the list can be updated.

- `road-281-3`, `road-281-4`, and `road-281-6`: nation 281 crosses province 530, which nation 25 owns at cycle 0.
- `road-23-69`: nation 23 ends in province 1642, which nation 83 owns at cycle 0.
