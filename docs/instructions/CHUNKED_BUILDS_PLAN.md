# Chunked Builds: Plan

Status: **signed off by Kyle 2026-12-08** (all five recommendations C1–C5 accepted). Plan PR 4 of 5 (STATUS.md, Open
items). Building it: see Build Order.

## Why

A whole-country build with everything on (H13 profile: all states, 1966–2025, zero-fill,
10-stop bins, all joins) is about 13.7 M rows × 151 columns, a ~15 GB table. It can't be
held in WSL's 15 GB, so today the memory check stops it (STATUS.md, "Memory check").
Kyle wants it to work on principle (2026-11-09), not for a current analysis.

This note says "slice" for one piece of the build; the word in the UI is C5.

The idea: build and write the output a slice of routes at a time, so peak memory is the
fixed cost plus one slice, and the file is the same as a single-pass build would make.

## Why Slicing Is Safe

Every step after route and run selection works route by route. Checked in the code on
2026-12-08:

| Step | Scope | Where |
|---|---|---|
| Route filters (states, BCR, strata, boundary) | per route | `stages/routes.py` `select_routes` |
| Observer first-year flag | per observer per route, on the **whole** Weather table before any filter | `stages/runs.py` `flag_observer_first_year` |
| Run filters, continuity ratio | per route (`n_unique` Year `over("route_id")`) | `select_runs` |
| Historical species pool (zero-fill) | per route, all years, both stop tables | `stages/observations.py` `historical_species_pool` |
| Harmonize, zero-fill, rolling mean | per run / per route × species | `build_matrix`, `add_rolling_mean` |
| Joins (routes, weather, observer, vehicle, species, guilds) | per row, by route / run / AOU | `stages/enrich.py` |
| Wide pivot | per route × species | `shape.py` `to_wide` |
| Geometry, overlays | per route | `spatial/geometry.py` |

The engine already limits the observation tables to a set of routes
(`_observations_for_routes`), so a slice reuses that mechanism with fewer routes.

`route_id` is `SS_RRR`, zero-padded (StateNum 2–93, Route up to 999 in the 2026 release),
so sorting the text sorts by state and then by route. Slices taken in that order and
written one after another give exactly the single-pass row order
(`route_id, Year, AOU`).

## What Must Be Computed Once for the Whole Build

These come from the whole selection, not from one slice. Computing them in each slice
would give wrong totals:

1. **Stage counts** (`FunnelAuditMetrics`): routes in release, routes selected, runs
   after filters, runs after continuity, routes with runs, target species. They already
   come from the global `select_routes` / `select_runs` before any slicing. Only
   `zero_filled_matrix_rows` / `final_output_rows` are summed over slices.
2. **Target species** (species lists + guild filters): global, before slicing.
3. **`species_without_guild`**: `apply_guilds` already scans all surviving runs before
   the matrix, so it runs once, unchanged.
4. **Wide year columns**: each slice's pivot only has the years its routes were
   surveyed. The global list is the sorted unique `Year` of all surviving runs; every
   slice is given exactly those `{value}_{year}` columns, with blanks where needed.
5. **Output schema**: one slice can have a column that is all NULL (e.g. no vehicle data),
   which Polars types as `Null`. Every slice is cast to the schema of the full lazy query
   (`final_lf.collect_schema()`) before writing, so all slices match.
6. **Preview** (first 50 rows): the first slice's first 50 rows, which equal the
   single-pass preview because of the order above.

## How It Works

1. **Plan (once).** Load sources, select routes and runs, resolve species and guilds as
   today. Then count rows per route without building them: surviving runs × target
   species in the route's history (zero-fill on), or the observation count (zero-fill
   off). This is a small group-by, not the matrix.
2. **Size.** Take the existing 20,000-row sample to get bytes per row, then
   `rows_per_slice = (limit − in use) / (copies × bytes per row)`, using the
   copies the memory check already uses (1.8 for a build; 2.5 for a vector Run). If the
   whole build fits, it runs in one pass exactly as today: no change for small builds.
3. **Slice.** Walk routes in `route_id` order and cut a new slice when the next route
   would pass `rows_per_slice`. One state can span slices, and several small states can
   share one.
4. **Build and write each slice.** Run the per-route stages for the slice's routes,
   cast to the output schema, add wide columns if needed, and append to the file. Free
   the slice before the next one.
5. **Finish.** Check the summed rows equal the planned count (as the engine already does
   for joins), rename the part file to the output name, and write the manifest.

## Writing in Slices, Per Format

Each slice goes to `<name>.part<ext>`. Only after the last slice succeeds is it renamed
to the output name, so a failed or stopped build never leaves a half-written file under
the real name, and any earlier output survives until then.

| Format | How slices are appended | Notes |
|---|---|---|
| CSV | Header with the first slice, then rows appended | Same bytes as one pass |
| Parquet | `pyarrow.parquet.ParquetWriter`, one row group per slice | Same table on read |
| GeoPackage | `pyogrio.write_arrow` fed a stream of slices (GDAL 3.12 here) | No pandas copy at all |
| FlatGeobuf | Same stream | GDAL builds the spatial index at the end |
| GeoParquet | `ParquetWriter` with GeoParquet `geo` metadata; WKB geometry | Bounding box left out of the metadata (optional in the spec) |
| GeoJSON | **Refused** for sliced builds (decided 2026-12-08) | One JSON document; use GeoPackage or Parquet |

Writing vector formats from Arrow slices also means the 1.0× export copy measured in PR 3
applies per slice, not to the whole table.

## Inspect, Run, CLI and Editor

- **Inspect and Run agree.** Inspect never builds the whole table for a sliced build: it
  reports the planned rows, columns, the number of slices and the preview (from slice 1).
  So Inspect no longer refuses a build that Run would complete in slices.
- **The memory stop stays** for the cases slicing can't fix: fixed cost alone too big,
  or a single route larger than the memory left (not seen in real data).
- **CLI:** `bbs run` prints `slice 3 of 9 (routes 38_001–51_120)` to stderr. Exit codes
  are unchanged.
- **Editor:** the Run spinner text says the slice it's on, and the result panel adds
  "Built in 9 slices" next to time and memory. Every slice is in the activity log
  (routes, rows, elapsed time, memory), so a crash mid-build leaves a trail.
- **Manifest:** adds `"slices": 9` and the rows per slice. Stage counts are the global
  ones.

## As Built (Engine and CLI, 2026-12-08)

Where the build differs from the plan above, and what was measured.

- **Slices are cut from the narrow matrix.** The plan counted rows per route without
  building them. The engine already builds the narrow matrix (before the joins add the
  wide columns) once, sorted by `route_id, Year, AOU`, and for all states it is small
  (memory in use ~4.2 GB after it). So parts are row ranges of that matrix covering whole
  routes (`part_ranges`), and only the joins, the wide pivot and the write run per part
  (`OutputParts.frame`). Rows per route come from the sorted matrix; no second pass.
- **The setting is `output.part_rows`** (C2 said `slice_rows`; renamed to match the UI
  word "part", C5). 0 = automatic. GeoJSON with `part_rows` is a profile error; an
  automatic GeoJSON build that doesn't fit is still stopped by the memory check.
- **Inspect** sizes a vector build with the write's extra copy, like the Run, so both
  agree on the parts.
- **Vector formats** stream parts to GDAL with `pyogrio.write_arrow` (GeoPackage,
  FlatGeobuf). This is faster as well as smaller: 10 states GeoPackage 50 s -> 14 s.
  GeoParquet uses `ParquetWriter` with the table geopandas' own (private) helper
  `geopandas.io.arrow._geopandas_to_arrow` makes, minus the bounding box. A geopandas
  upgrade could move that helper; `test_parts.py` would catch it.
- **CSV parts are written 100,000 rows per call**: writing a 2.3 M-row part to an open
  file built the whole text in memory first (the all-states CSV hit 11 GB).
- **Part size (automatic):** at most half the memory left after the fixed cost, at
  2.0x the part's table (Parquet, CSV) or 3.5x (vector), constants in `usage.py`. The
  first version sized parts with the one-pass copies, made ~4.6 M-row parts, and an
  all-states GeoPackage run ran WSL out of memory twice (2026-12-08). WSL swap was then
  raised from 4 to 16 GB (`C:\Users\kewhi\.wslconfig`, Kyle).

Measured, H13 profile, all states 1966–2025 (13,722,256 rows × 151 columns, 1,209
bytes/row), automatic parts, run with a watchdog that exits at 11 GB:

| Format | Parts | Peak memory | Time | File |
|---|---|---|---|---|
| CSV | 6 | 8.3 GB | 8 s | 5.8 GB |
| Parquet | 6 | 10.2 GB | 15 s | 64 MB |
| GeoPackage | 11 | 9.0 GB | 67 s | 5.9 GB |
| GeoParquet | 11 | (not recorded) | 21 s | 87 MB |

Equality: fixture, 5 formats × long/wide with rolling mean and overlays, parts vs one
pass identical (`tests/test_parts.py`); real data, 10 states (2,561,240 rows) Parquet and
GeoPackage identical in 4 parts. Peak per part over the fixed cost, 1.5 M-row parts:
Parquet 0.96–1.80x, GeoPackage 2.26–3.31x the part's table.

Known limits: a build killed from outside (out of memory, power) leaves
`<name>.part.<ext>`, which the next run of the same output replaces; an ordinary error
removes it.

**Editor (2026-12-08, PR 4b):** while a Run builds in parts, a line under the buttons
says "Building part 3 of 9 (routes …)"; each part is an activity-log `progress` entry
("Run: part 3 of 9 …"); the result line adds "Built in N parts."; `result` log entries
carry `output_parts`. Output card: **More: build in parts** with "Rows per part" (0 =
automatic); for GeoJSON a note instead. Checked in headless Chromium (fixture, 4 parts).

## Decisions for Kyle

| # | Question | Decision (Kyle accepted the recommendation, 2026-12-08) |
|---|---|---|
| C1 | Slice by **route ranges** (a state can split; small states share) or by whole states? | Route ranges. A big state (e.g. Ontario) can't force a slice over budget, and slices stay even. Order is the same either way. |
| C2 | Slicing starts automatically when one pass won't fit (decided 2026-12-08). Also offer a way to set the slice size by hand? | Yes, as `output.slice_rows` (0 = automatic, the default), in the profile and CLI, and under **More** in the editor (GUI parity rule). The tests need it to force slices on the small fixture. |
| C3 | GeoJSON for sliced builds: refused (decided). Streaming would make it possible at no extra cost. Keep refusing? | Keep refusing. A multi-GB GeoJSON is rarely useful, and ArcGIS Pro imports it slowly. |
| C4 | The editor changes are a spinner message, one result line and one setting under More. Do you want a clickable mock-up first, or is that small enough to build directly? | Small enough to build directly. Your call under the GUI mock-up rule. |
| C5 | Word in the UI and docs: "slice", "chunk" or "batch"? | "Part": "Built in 9 parts". It's plain English, and "chunk" is jargon. |

## Tests and Checks

- **Equality (fixture, every PR run):** force 3+ slices with `slice_rows` and compare with a
  single pass for CSV (bytes), Parquet, GeoPackage, GeoParquet, FlatGeobuf (frames
  equal), long and wide, rolling mean on, overlays on, guild filters on, and a route with
  no observations in one slice. Also check stage counts, preview and
  `species_without_guild` are identical.
- **Wide years:** a slice whose routes miss some years still gets every year column.
- **Schema:** a slice with an all-NULL column writes the same column type as the others.
- **Failure:** a slice that raises leaves no output file and no `.part` file.
- **Real data (by hand, recorded in VERIFICATION.md):** 10 states sliced vs single pass,
  frames equal; then the full H13 all-states build in GeoPackage and Parquet, with peak
  memory and time per slice. Target: peak under 13 GB on the 15 GB WSL.
- `scripts/validate_outputs.py` all PASS. V6/V7 get a sliced variant if cheap.

## Build Order (After Sign-Off)

1. Refactor the engine into plan + build-slice, with no behaviour change (single slice
   = today). Golden and memory tests must still pass unchanged.
2. Slice writers per format and the part-file rename.
3. Automatic sizing, `slice_rows`, Inspect/Run/CLI wiring, manifest.
4. Editor: spinner text, result line, setting under More, activity log.
5. Real-data runs and docs.

Probably two PRs: steps 1–3 (engine and CLI), then step 4 (editor), so each is
reviewable.

## Not Covered / Known Risks

- **Time:** each slice scans the observation tables again (they're filtered while being
  read, so this is seconds per slice). A 9-slice whole-country Parquet build should take
  minutes, not hours. To be measured.
- **FlatGeobuf with a route that has no coordinates** still fails (STATUS.md, known
  limitation). Unchanged.
- **Wide output** is counted in the slice size (the pivot is one more copy per slice).
  The single-pass wide check (STATUS.md) is unchanged.
