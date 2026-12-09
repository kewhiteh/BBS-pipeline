# Status & known limitations

What is known, unknown, and decided about BBS-Pipeline. Update this file in the same
change that discovers or fixes any of it. The phase plan and its decisions live in
[instructions/BBS_V3_REFACTOR_PLAN.md](instructions/BBS_V3_REFACTOR_PLAN.md).

## Verified

- `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest -q` pass
  (2026-11-07; results in [RESUME.md "Checks at stop"](RESUME.md)).
- The editor's Source list follows the years: with a start year before 1997, `50_stop`
  is not offered, a draft on `50_stop` is switched to `10_stop` with a blue note (not a
  red error), and a `stops` layout is switched to `ten_stop_bins`. Pick lists and other
  selections are kept: `test_years_before_1997_switch_the_source_off_50_stop`.
- Wide output: a year cell is `null` (shown "None") when the route/species has no kept
  run that year: the route was not run, or the run was filtered out (RunType,
  QualityCurrentID, observer's first year). `0` means a kept run with the species not
  seen (zero-fill on). With `zero_fill = false`, unseen species are also `null`. Read
  from `shape.py` (polars pivot) and the zero-fill stage, 2026-11-09.
- Inspect with every join table on "All" works on the 2026 release.
- Code names for BCR (37 codes), Stratum (71), RunType (2), and QualityCurrentID (2) are
  read from the release metadata XML (`<attr>/<edom>` lists), checked against the
  2026 release (1966–2025). The editor and `bbs values` show them as `27 · Southeastern
  Coastal Plain`; tests in `tests/test_ui.py` cover this.

## Decisions

- **Review decisions (Kyle, 2026-12-08).** Year limit is the current year + 1, not a
  fixed 2026, so a new release needs no code change. The editor's Download button is
  off for outputs over 100 MB (the path is shown instead; the small manifest stays
  downloadable), because it reads the whole file into memory. Chunked builds will start
  automatically when the memory check says a single pass won't fit. GeoJSON is refused
  for chunked builds (one JSON document; use GeoPackage or Parquet). Installs are from a
  repo checkout only (`uv sync`); wheels are not supported because the guild CSVs are
  found via `parents[2]`.

- **`runs.min_continuity` defaults to 0.8** (was 0.0): routes must have a kept run in at
  least 80% of non-cancelled years unless a profile says otherwise (Kyle, 2026-11-09,
  plan U7: academic-rigour files without opening the setting every time). Profiles that
  omit it now filter at 80%; `examples/wood_thrush_story_map.toml` (which keeps every
  run on purpose) now sets `min_continuity = 0.0` so its output is unchanged.
- **`observations.source` defaults to `10_stop`** (was `50_stop`), and the editor lists
  it first: 10-stop data cover 1966 on, 50-stop only 1997 on, so the widest option is the
  default (Kyle, 2026-11-09). Profiles that omit `source` now read 10-stop data; set
  `source = "50_stop"` to keep the old behavior. The CLI still rejects `50_stop` with a
  start year before 1997 (a profile file has no one to ask); only the editor auto-switches.
- **Code names come only from the release XML, never a typed-in table** (same rule as
  StateNum, see `sources/regions.py`). If the raw release directory has no metadata XML,
  or more than one, the editor shows bare codes instead of guessing names.
- **Editor help text** (tooltips and the intro line on each tab) describes what each
  setting does in plain terms. It was written from `config.py`/`contracts.py`; wording
  about BBS meaning (e.g. RunType, strata) follows the release metadata.
- **"All columns" on two tables joins a shared column once.** `ObsN` is offered by
  both weather and observer (same frame, same values). A `["*"]` list skips columns an
  earlier table already joins; naming one column in two explicit lists still raises.
- **Editor failures are logged** to `logs/ui_errors.log` (git-ignored) with time,
  profile and traceback: Fetch, Inspect, Run, pick-list read errors (once per distinct
  error), and unexpected page errors. The error box names the log and has a
  "Technical details" expander, so errors never need copying off the screen. The
  Settings page's **Error Log** is one dropdown of the latest 20 entries, newest first
  (time, action, last line); picking one shows its traceback below. Download and Clear
  (confirmed) sit beside it:
  `test_error_log_is_readable_and_clearable_on_settings`.
- **Fixed 2026-11-09: picking a BCR after a state dropped the state.** Kyle picked NC,
  then BCR 29: NC was dropped as "not in this release" and BCR 27 removed. Cause: the
  route counts added to option labels that day ("NC · North Carolina (113 routes)")
  changed when the BCR was picked, and the browser, which matches picks by label, handed
  the old label back instead of StateNum 63. Fix: labels carry no live counts (a caption
  shows them), a label handed back is mapped to its code, and both that and the "not in
  this release" warning are now written to the error log.
- **Activity log (2026-11-09).** `logs/ui_activity.log` (git-ignored, JSON lines,
  rolls over to `.1` at 5 MB) records everything that happens in the editor so a
  problem can be reconstructed without screenshots: actions (Inspect, Run, Save, Save
  as, Open, New, example, Fetch, Clear area, projections, clear log) with the full
  profile TOML at that moment; every setting edit as field: from → to; every
  error / warning / info box shown, when it appears; Inspect/Run results (counts after
  each filter, columns, files); crashes with tracebacks. Each line has time, session,
  page and profile. `BBS_UI_ACTIVITY_LOG` moves it (the tests use a temp file):
  `test_activity_log_records_what_happened`. The Settings page's Error Log still shows
  errors and warnings only.
- **The error log records warnings, not only crashes (2026-11-09).** Before, only
  exceptions were logged, so a pick silently dropped left no trace. Now anything the
  editor works around unexpectedly is logged as `Warning: <what>` with a message (once
  per distinct message per session).
- **Fixed 2026-11-09: the test suite wrote to the real error log.** Two UI tests open a
  profile with no release on purpose, and every `pytest` run appended their failures
  to `logs/ui_errors.log` (all 127 entries in Kyle's log were these). `tests/conftest.py`
  now points `BBS_UI_ERROR_LOG` at each test's temp folder; the editor reads that
  variable, else `logs/ui_errors.log`. Check: the log's size is unchanged after
  `uv run pytest -q`. Old entries can be cleared with the Error Log's Clear button.
- **Output projection list** (`CRS_CHOICES` in `ui/editor/projections.py`): EPSG:4326, 4269, 5070,
  32119 (NC State Plane, meters), 3857, plus "Other" for any EPSG code. The v2 GUI
  offered 4326, 5070, 3857 and `nc_state_plane`. The v3 config takes EPSG codes only,
  so NC State Plane is listed as EPSG:32119. The projection, layer name and overlays are
  shown only for GIS formats, where they're used. Kyle approved this list on 2026-11-07.
- **Saved projections.** With "Other", the editor names the typed code from pyproj
  (e.g. `EPSG:26917: NAD83 / UTM zone 17N, metre`), flags unknown codes, and offers
  **Add to my list**. Added codes go in `projections.toml` (`[projections]`
  `"EPSG:26917" = "label"`) at the project root, read relative to where Streamlit is
  started, and appear after the built-ins in every profile. The file is not
  git-ignored: commit it to share the list, or leave it local. The **Settings** page
  lists the saved projections and adds, renames (Enter saves) and removes them, writing
  the file at once; nobody has to edit it by hand (Kyle, 2026-11-09). **Add a
  projection** searches every current EPSG projected and lat/long system by code or name
  (5,974 in pyproj 3.x's bundled EPSG database, deprecated ones dropped; no internet),
  shows where it applies, and links to its epsg.io page:
  `test_projections_are_added_renamed_and_removed_on_settings`.

- **Observer experience matches USGS trend analysis: first year on a route, or not**
  (Kyle, 2026-11-07). `runs.drop_observer_first_year = true` drops each observer's
  first year on a route; the `is_first_year` and `ObsN` columns (joins.observer) let an
  analysis model the start-up effect and an observer-route effect instead. A run is a
  first year when it falls in the earliest year that ObsN surveyed that route anywhere in
  the release (route-specific; earlier years count even before `start_year`). The
  novice/veteran tiers (`tenure_tier`, `obs_total_years`, `observer_min_years`,
  `veteran_min_years`, `drop_novice_observers`, `veteran_only`) were removed: they
  counted years on any route, including years after the run. Long-running BBS work
  models only the start-up effect (Kendall, Peterjohn & Sauer 1996, Auk 113:823; Link &
  Sauer 2002; Sauer & Link 2011; Farmer et al. 2014 notes length of service isn't
  modelled). Old `observer_tenure` keys fail with a message saying what to use instead.
  The golden 50-stop expected CSV lost only its `tenure_tier` column; every other value
  is unchanged.

- **Editor pages (redesign PRs 1–2, 2026-11-09).** Two pages, no sidebar: **Build** (no
  tabs: cards *Study Area*, *Survey Period & Protocol*, *Species & Guilds*, then
  *Output* with *Joined Columns*, then *Inspect & Run*; less-used options sit under a
  "More" expander in each card; Joined Columns is its own card above Output, U19) and
  **Settings** (one row of four cards, then the Error Log row, U21: release,
  folders, download settings, saved projections, logs). The header on both shows the
  release status, the open profile, an Unsaved/Saved badge, Save, and a **Profile**
  menu (open, new, start from an example, save as, TOML). The Getting started checklist
  is gone (U9). **Start from an example** copies an `examples/*.toml` profile into a new,
  unsaved draft, so examples are never overwritten. Edits on either page share one
  draft: `test_settings_page_holds_the_release_and_build_page_does_not`. RunType and
  QualityCurrentID are toggles (on = `[1]`, off = `[]`); a profile with another mix,
  e.g. `[0]`, gets a code list instead so opening it never rewrites the filter
  (`test_an_unusual_run_type_mix_is_kept_not_rewritten`). Source, stop layout, shape
  and join modes are radio buttons.
- **Dependent choices adjust instead of erroring (2026-11-09).** Every cross-field rule
  in `config.py` is handled in the editor, with a blue note saying what changed and why:
  each area list (states, BCRs, strata, routes) offers only values that still match a
  route given **all the other** picks, in any order: BCR 29 first limits the states,
  a stratum first limits the BCRs (`bbs_pipeline.values.area_options`,
  `test_area_options_respect_every_other_pick`). A saved impossible mix keeps its
  states and drops BCRs, then strata, then routes that no longer fit, with a note
  (`test_an_impossible_saved_area_mix_is_trimmed`). A caption shows how many routes match the current
  picks, and (with a state, BCR or route picked) the routes per stratum, which is where
  edge pairings like Piedmont + Blue Ridge show. Option labels never carry live counts:
  see the 2026-11-09 fix below. States are found by typing the postal
  abbreviation (prefix search: "nc" finds NC alone; Streamlit's default fuzzy search
  matched 7). Trade-off: typing a name ("north") no longer matches, since the label
  starts with the abbreviation.
- **Verified in the 2025 release (not a bug):** BCR 29 (Piedmont) has one route in
  stratum 23 (Blue Ridge Mountains), Elamsville VA (88_037), plus 3 in stratum 4. BCR
  and stratum boundaries differ, so edge routes pair unlikely names; the counts make
  these visible. Check: `routes.parquet` filtered to BCR 29, grouped by Stratum. **Clear area** removes every
  Study Area pick, boundary included, in one click. Years stay inside the
  release (1966–2025 now; from `ProfileValues.years`). 50-stop before 1997 → 10-stop;
  "all 50 stops" without 50-stop → 10-stop bins. Zero-fill off → rolling mean off and
  its box disabled; rolling 1 → 2; wide "rolling mean" values only offered with a
  rolling mean; named guild-trait joins without a guild file → `["*"]`. A new guild
  file or subspecies setting updates the pick lists in the same rerun
  (`_with_pending_edits`). **Not narrowed, on purpose:** species, common names,
  families and orders combine with OR, so none limits another; species are not limited
  to those recorded in the chosen area, and the boundary polygon does not narrow the
  route list (both would need a data pass per edit).
- **Inspect & Run and theme (redesign PR 3, 2026-11-09).** Inspect is a button only (Live
  inspect removed, U5); after any edit the last results stay on screen with an "out of
  date" warning until the next Inspect or Run
  (`test_results_are_marked_out_of_date_after_an_edit`). Run writes the file and shows
  a Download button for each written file (`test_run_writes_the_file_and_offers_it_as_a_download`).
  Theme: `.streamlit/config.toml`, dark earthy colours (U16), headings in muted gold via
  `:yellow[...]` (U17), no CSS. Checked: a headless `streamlit run ui/app.py` starts and
  `streamlit config show` reports the theme; not yet viewed in a browser by Claude.
- **Fixed 2026-11-07:** a profile without a guild file read "Unsaved changes" right
  after opening, because the editor cleared the default `joins.guilds = ["*"]` to `[]`.
- **Overlay and boundary files** (Kyle asked for a file picker, 2026-11-07). Overlays
  are cards: name, polygon file, label column. The file list holds GIS files found in
  the project, "Type a path…", and an upload (GeoPackage, GeoJSON, FlatGeobuf,
  GeoParquet, zipped shapefile) saved to `data/gis/` (git-ignored, so uploads stay
  local). The profile stores `overlays = { basin = { file = "...", column = "HUC4" } }`; a
  plain path still works and means an automatic column (the first of `name, Name, NAME,
  id, ID, basin, BASIN, BCR, bcr`, else the first attribute). A column the file lacks
  fails with the file's columns. Zip uploads are refused if a member would unpack outside
  its folder.
- **Branches live in `kewhiteh/BBS-pipeline`, not a fork** (Kyle, 2026-11-07). The agent
  account `kewhitehagent` has write access and pushes feature branches there; a ruleset on
  `main` requires a PR with 1 approval and blocks force pushes and deletion, so nothing
  reaches `main` without Kyle's approval. Merged branches are deleted automatically. The
  old fork `kewhitehagent/BBS-pipeline` (PRs #2–#19) is retired.

## Known limitations / workarounds

- **Builds in parts (2026-12-08).** A build too big for one pass is built and written
  in parts (`output.part_rows`, 0 = automatic); see
  [instructions/CHUNKED_BUILDS_PLAN.md](instructions/CHUNKED_BUILDS_PLAN.md), "As Built".
  GeoJSON can't be written in parts (use GeoPackage or Parquet). A build killed from
  outside leaves `<name>.part.<ext>`; delete it or rerun. GeoParquet parts rely on a
  private geopandas helper. The editor shows the part it is on, "Built in N parts", and
  the part size under Output > More: build in parts (2026-12-08).

- **FlatGeobuf can't hold a route with no coordinates (found 2026-12-08).** GDAL's
  FlatGeobuf writer refuses a NULL geometry while it builds its spatial index, so a
  `.fgb` Run fails if any selected route lacks a start point (the release has none
  missing today; the old code failed the same way). Workaround: GeoPackage or
  GeoParquet. Not fixed: writing without the index (`SPATIAL_INDEX=NO`) would work.

- **UI tests can't catch label-matching bugs.** `streamlit.testing` (AppTest) passes a
  pick by its value, but the browser matches a pick by its label text. A label that
  changes between reruns loses the pick in the browser while the tests still pass. Rule:
  option labels must not depend on other picks (`test_picking_a_bcr_after_a_state_keeps_the_state`
  checks labels stay put). Anything else that differs between AppTest and the browser
  needs a hand check.
- **The theme needs Streamlit started from the repo root.** Streamlit reads
  `.streamlit/config.toml` from the folder you start it in; started elsewhere, the
  editor works but shows Streamlit's default colours. Workaround: `cd` to the repo first.
- **One accent colour.** Streamlit has a single `primaryColor`, so sliders, radios,
  toggles and the Run button share the brick red; separate colours would need CSS.
- **Restart Streamlit after pulling or switching branches.** A running server reruns
  `ui/app.py` (and reloads changed `ui/editor/` modules) but keeps the `bbs_pipeline`
  modules and cached pick lists it already loaded, so new app code can crash against old
  library code (a full red error page).
  Ctrl+C, then `uv run streamlit run ui/app.py`.
- Overlays match routes by **intersection** with the start point. A start point on a
  shared border, or in overlapping polygons, takes the **first** matching polygon's label;
  the others are not reported.
- The GIS file list searches the project from where Streamlit is started, skipping
  `.git`, `.venv`, `output/`, `tests/`, `data/raw` and `data/sanitized_cache`, and stops
  at 300 files. Files elsewhere: use "Type a path…".
- Code names are read from `source.raw_dir`, not the cache. A setup that has only a
  cache (raw files deleted) shows bare codes. Workaround: keep the release files, or run
  **Fetch release** again.
- RunType and QualityCurrentID pick lists offer only 0 and 1 (plus any value already in
  the profile), not the codes found in the data.
- With "Standard runs only" off (`run_types` not `[1]`), 103 route-years in the 2026
  release keep more than one run (repeat or non-standard RPIDs 102/103/104/203/501/502),
  and Inspect/Run stop with `MultipleRunsError` (decision D3: no tie-break rule, no
  summing). The editor warns under the toggle and offers a one-click "Keep standard runs
  only" fix instead of a crash box; it is logged as a warning, not an error. Repeat runs
  matter only for method studies (observer / detection variability); Kyle decided
  2026-11-09 not to support keeping them. Test: `test_multiple_runs_stop_shows_a_fix_not_a_crash`.

- **Full extent runs out of memory (H13, 2026-11-09).** All states, 1966–2025, RunType 1,
  continuity 0, zero-fill on, 10-stop bins, every join: Inspect ran WSL out of memory
  (WSL gets 15 GB of the PC's 31 GB by default) and WSL crashed; a test run in another
  session was killed with exit 137 at the same time. Peak memory and which stage is
  unknown (no sampling then). Workarounds: build by region (states / BCRs) and combine,
  or raise WSL's limit in `%UserProfile%\.wslconfig` (`[wsl2]` `memory=24GB`). A real
  fix (streaming or per-state chunks) is an open item. The GPU's 12 GB is unrelated: the
  pipeline uses system RAM only.
  Measured 2026-11-09 (Inspect, same settings, 152 columns): 1 / 10 / 20 states =
  5.2 / 7.0 / 13.3 GB peak, 1.7 / 3.0 / 5.4 s. About 4.5 GB is a fixed cost (the
  release tables are loaded whole before filtering); from 10 to 20 states memory grew
  ~2.7 GB per million rows, faster than from 1 to 10, so the peak likely holds two
  copies of the output at some step. A Run needs more than Inspect (file writing copies
  again). Practical limit with everything on: about 15–20 states; fewer join columns
  raise it.
  **Memory check (2026-11-09):** before building the output table, the engine sizes a
  20,000-row sample of it and stops with `MemoryEstimateError` if memory in use + 1.8 x
  the table would exceed 95% of (in use + free). Editor: a "stopped: too big" warning
  (logged as a warning); CLI: the message on stderr, exit 2. Real data: all states
  stops in 2 s at 4.4 GB (the build would need ~35 GB); 10 / 15 / 20 states pass (20
  peaked 13.2 GB). **Run (2026-12-08):** a Run that writes a vector file
  (GeoPackage, GeoParquet, FlatGeobuf, GeoJSON) is checked against in use + 2.5 x the
  table (`RESIDENT_TABLE_COPIES` 1.5 + `EXPORT_TABLE_COPIES` 1.0) and the stop message
  suggests Parquet or CSV; Parquet / CSV Runs and Inspect keep 1.8 x. Measured on H13
  (10 / 15 states, x table over memory in use before the build): build 1.46 / 1.43,
  vector write 2.47 / 2.32; Parquet/CSV writes add ~0.02. Real Runs after the change:
  15 states GeoPackage peaks 12.6 GB and completes; 20 states GeoPackage stops in 1.5 s
  (needs ~15.4 GB of 14.2 free); 20 states Parquet completes at 9.7 GB. The check now
  reads memory in use before sizing the sample (it read it after, while the sample was
  still held). Not covered: `output.shape = "wide"` pivots after the build, an extra
  copy that is not counted. No override; the constants are `PEAK_TABLE_COPIES` / `MEMORY_HEADROOM` in
  `src/bbs_pipeline/usage.py`. Only Linux memory readings are supported (elsewhere the
  check is skipped).
  **Memory cuts (2026-11-09, option 3):** the observation tables are filtered to the
  routes with surviving runs while they are read (on raw StateNum/Route), the narrow
  observation matrix is built once (it was rebuilt three times) and sorted before the
  joins, which keep its order (`maintain_order="left"`), so the wide table is never
  sorted. Same H13 profile, `bbs run` to Parquet, peak memory before -> after: 1 state
  5.9 -> 1.3 GB, 10 states 7.4 -> 7.0 GB, 20 states 13.25 (Inspect) -> 10.5 GB (Run).
  Outputs for 1 and 10 states are identical to the old code (`assert_frame_equal`,
  same row order); tests `test_memory_reductions.py`. All states still does not fit
  (~15 GB table alone). Streaming collects were tried and saved nothing.
  **Vector export cut (2026-12-08):** vector files were built by `to_pandas()`, a pandas
  merge and a column reorder. Now one `to_pandas(use_pyarrow_extension_array=True)` and
  per-route columns added by position (`spatial/geometry.py`). The Arrow-backed
  conversion is what saves memory (text columns stay Arrow, not Python objects); the
  position lookup alone saved ~0.2 GB. H13, 10 states GeoPackage, peak 10.8 -> 8.7 GB
  in-process; 2 states GeoParquet 3.3 -> 2.5 GB. Output: GeoPackage identical
  (2,561,240 rows x 152, `assert_frame_equal`); GeoParquet values and geometry identical,
  but columns holding nulls (StartTemp, EndTemp, Assistant, RecordedCar, CarTotal,
  NoiseTotal, Car1-50, Noise1-50) are now int64 instead of double, matching Parquet,
  and pandas reads them as Arrow types. Test: `test_vector_files_match_the_old_merge_build`.

- **EPSG:4326 output is NAD83 numbers labelled WGS84 (~1 m).** The release's route
  starts are NAD83 (EPSG:4269, per the release metadata). Converting to EPSG:4326 uses
  pyproj's default NAD83 -> WGS84 operation, a null (0 m) shift, so the 4326 file holds
  the release's numbers unchanged; EPSG:5070 and other NAD83-based outputs are exact.
  ArcGIS Pro applies a real NAD83 <-> WGS84 transformation when it draws the two
  together, so at large scales (1:212, H2, 2026-11-09) the 4326 and 5070 points sit
  about 1 m apart. The release doesn't say which NAD83 realization it uses, so a
  "correct" shift can't be chosen; 1 m is far below what a route start location
  means. For exact NAD83, export EPSG:4269 (offered in the editor's projection list).

- **ArcGIS Pro 3.7 and the other GIS formats (H3, 2026-11-09).** GeoParquet: Pro reads
  it only with a `.parquet` extension (the pipeline uses `.parquet` for plain Parquet
  without geometry, so the GIS file keeps `.geoparquet`; rename a copy for Pro). GeoJSON:
  import with JSON To Features. FlatGeobuf: not readable in Pro (use QGIS, or
  GeoPackage). The editor's format descriptions say so.

- **Fixed 2026-11-09 (H7): a pick could vanish when its label changed.** Streamlit
  sends multiselect picks back from the browser by label; turning lumping off relabels
  05677 ("Dark-eyed Junco" -> "(unid. race) Dark-eyed Junco"), so the species pick was
  silently cleared and Inspect ran on every species. `_pick` now re-sets the picks from
  the draft whenever the labels change. AppTest skips the browser, so the browser case
  was confirmed in a real browser 2026-11-09 (old code clears the pick, fixed code keeps it).

- **Rolling mean starts at the first year of the build (H8, 2026-11-09).** The window
  holds only years inside `runs.start_year`..`end_year`, so the first N−1 years average
  fewer years (`rolling_n_years` says how many), even when earlier runs exist. Widen
  the years and trim afterwards if full windows are needed from the start.

## Environment notes

- **CI (2026-12-08).** The workflow is `ci/ci.yml`: on every PR and push to main it runs
  `uv sync --extra dev --locked`, ruff check, ruff format --check and pytest on Python 3.12
  (ty check is added by Kyle's website edit, 2026-12-08)
  (all offline, on the committed fixture; a clean clone passed 230 tests in 34 s).
  `scripts/validate_outputs.py` is not in CI because it needs the full release in
  `data/raw`; keep running it by hand. GitHub only runs it from
  `.github/workflows/ci.yml`, and the agent token has no `workflow` scope, so Kyle moves
  it on the website: open `ci/ci.yml` on the PR branch, Edit, change the file name to
  `.github/workflows/ci.yml`, commit to the same branch.
  First attempt (kewhiteh/BBS-pipeline#68) landed at `ci/.github/worksflows/ci.yml`, which
  GitHub ignores; fixed in the follow-up PR. Check CI is live with
  `gh run list --repo kewhiteh/BBS-pipeline --workflow CI`.
  Actions are `actions/checkout@v7` and `astral-sh/setup-uv@v10.4.2` (Node 24; v4/v6
  ran on deprecated Node 20, 2026-12-08). setup-uv has no `@v10` tag, so it is pinned in
  full. Every edit to the workflow is a website step for Kyle (agent token has no
  `workflow` scope).

- **Browser checks (2026-11-09).** Headless Chromium is installed (Kyle ran `sudo apt-get
  install -y libatomic1` and `uvx playwright install --with-deps chromium`). To check the
  editor in a real browser: start a second copy on another port with a throwaway
  profile and logs (`BBS_PROFILE=... BBS_UI_ACTIVITY_LOG=... uv run streamlit run
  ui/app.py --server.port 8599 --server.headless true`), drive it with
  `uv run --with playwright python <script>`, and read that copy's activity log.
  Playwright is not a project dependency.

- Moving the project folder breaks `.venv`: its scripts keep the old absolute Python
  path, so `uv run streamlit ...` fails with "Failed to spawn ... No such file or
  directory". Fix: `rm -rf .venv && uv sync --extra dev`. Plain `uv sync` leaves out
  ruff and pytest.

## Open items

- **Release plan (Kyle, 2026-12-08; from an outside review by Gemini, revised with Claude).**
  One PR each, in order:
  1. Bug fixes: **done**, kewhiteh/BBS-pipeline#67.
  2. CI: **done**, kewhiteh/BBS-pipeline#68 and #69 (path fix), #70 (Node 24 actions).
  3. Vector-export memory cut and the memory check for Run: **done 2026-12-08** (see
     Known limitations, "Memory check").
  4. Whole-country builds in parts: engine + CLI **built 2026-12-08** (all states now
     complete in every format but GeoJSON; numbers in the plan's "As Built"); editor
     built 2026-12-08 (PR 4b).
     Design note (signed off 2026-12-08, C1–C5 as recommended):
     [instructions/CHUNKED_BUILDS_PLAN.md](instructions/CHUNKED_BUILDS_PLAN.md). It covers: Inspect and Run agree on
     what fits; global funnel counts, target species, `species_without_guild` and wide
     `Year` columns computed across all chunks; chunks in zero-padded `StateNum` order so
     row order and preview match a single-pass build; equality test vs single-pass.
  5. v3.0.0 release: CHANGELOG `[3.0.0]` written (2026-12-08, release PR). After it
     merges, Kyle gives the go-ahead and creates tag `v3.0.0` on main and the GitHub
     release (website steps: a protected tag needs his account).
  After v3.0.0: split `ui/app.py` into modules (done), add a type checker.
  Deferred, not bugs: `subspecies_lump_map` computed 3x per run (milliseconds);
  whether `ObsN` can be NULL in `Weather.csv` (check real data before touching `runs.py`).

- Guild file header aliases: **done 2026-11-11.** `read_guild_csv` (pipeline, CLI and the
  Guild File page) accepts `species` / `english_name` / `name` for `common_name`,
  `latin_name` / `sci_name` / `binomial` for `scientific_name`, `aou_code` /
  `species_code` for `aou`, only when the standard header is absent. Test:
  `test_identifier_header_aliases`.

- Rerun from a manifest: **done 2026-11-09.** `load_profile` reads a `.json` manifest's
  recorded `profile`, so `bbs run --config x.manifest.json` works (add `--set
  output.path=...` to keep the original); the editor opens a manifest as a new, unsaved
  profile with a notice. Tests: `tests/test_manifest_rerun.py`,
  `test_open_manifest_starts_an_unsaved_draft_with_its_settings`.

- Guild File wizard: mock-up signed off 2026-11-09; plan and decisions G1–G12 in
  [instructions/GUILD_WIZARD_PLAN.md](instructions/GUILD_WIZARD_PLAN.md). Build step 1
  (matcher, checks, `bbs guilds match|check`, `guilds/name_changes.csv`) and the editor's
  Guild File page done 2026-11-09; next: Kyle uses it to build the GHY 5812/5818 file
  (then H9). The working copy lives in the browser session only: Save before closing.
  Kyle's research guild file comes after it; H9 waits for that.

- H13 memory (count the file write in Run's estimate) and whole-country builds: **done
  2026-12-08** (kewhiteh/BBS-pipeline#71, #73, #75; Known limitations, "Memory check"
  and "Builds in parts").

- **Follow-ups after v3.0.0 (Kyle, 2026-12-08; notes from an outside review by Gemini):**
  1. **Done 2026-12-08:** one-pass GeoPackage / FlatGeobuf through
     `pyogrio.write_arrow`; overlays read, reprojected and indexed once per build
     (`geometry._overlay_index`, cached on path + modification time + column + CRS);
     every one-pass write goes to `<name>.part.<ext>` and is renamed when complete.
     H13, one pass, GeoPackage: 10 states 50.8 -> 12.3 s (peak 9.18 -> 9.24 GB, file
     identical); 15 states 83 -> 18 s (peak 12.6 -> 12.8 GB). Tests:
     `tests/test_arrow_writes.py`.
  2. **Done 2026-12-08:** `ui/app.py` (2,720 lines) split into `ui/app.py` (entry point,
     ~190 lines) and `ui/editor/` (common, cards, settings, projections, gis, profiles,
     guild; module map in `ui/app.py`'s docstring). No behaviour change: same functions,
     each defined once (checked with `ast`); 63 editor tests and a headless-browser
     pass over all three pages plus Inspect. Log paths are now functions
     (`error_log()`, `activity_log()`) read when used, and the tests' real-`logs/`
     isolation was checked (no writes). The editor calls `pipeline.run_profile` through
     the module so tests can stub it. `FIFTY_STOP_FIRST_YEAR` and the vector suffixes
     now come from `bbs_pipeline`. Kept on purpose: `_epsg_code` (unlike
     `normalize_epsg` it doesn't raise, so the projection search can say "not a known
     code") and `RESERVED_COLUMNS` (no library equivalent).
  3. **Done 2026-12-08 (CI step pending Kyle's website edit):** ty 1.3 (Astral, like
     ruff and uv; chosen over mypy 2.4, which found the same issues, for speed and one
     toolchain). `uv run ty check` covers `src/` and `ui/` (`[tool.ty]` in
     pyproject.toml) and passes. Fixed rather than ignored: 16 issues in `src/` (read-only
     `tables` arguments now `Mapping`; asserts where a one-pass table can't be None;
     the 3 old `# type: ignore` replaced) and 10 in `ui/` (none changed behaviour; the
     EPSG catalog now shows "not recorded" when a CRS's area name is missing, not None).
     Not checked: `tests/` and `scripts/`.

- **Small screens (not urgent, Kyle 2026-11-09).** On a 27" monitor the layout is fine;
  in a narrow window the four Settings cards and the three Build cards get cramped.
  Making the layout adapt to window width is likely a bigger refactor than the recent
  tweaks. Cheap first step if needed: two cards per row instead of four on Settings.
- Help text is unreviewed by Kyle. Check the wording, especially the observation source,
  stop layout, and first-year descriptions.

## How to reproduce key checks

- **Time and memory of a build:** every Inspect / Run logs a `result` entry with
  `usage` (`elapsed_s`, `peak_rss_gb`, `total_memory_gb`) in `logs/ui_activity.log`,
  and `progress` entries every 5 s while it runs (forced to disk, so a crash leaves the
  last reading). The result panel shows "Took … ; peak memory … GB of … GB". Editor
  only; the CLI does not report it yet.

```bash
uv sync --extra dev
uv run ruff check .                                   # each check on its own, not chained
uv run ruff format --check .
uv run ty check                                       # types, src/ and ui/ (2026-12-08)
uv run pytest -q
uv run bbs values --config project.toml routes.bcrs   # codes with names
uv run streamlit run ui/app.py                        # Build page: named BCRs/strata
uv run python scripts/validate_outputs.py             # outputs vs the raw release (V1-V7)
```

Per-feature verification status (script / tests / hand / not verified):
[VERIFICATION.md](VERIFICATION.md).
