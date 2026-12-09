# Changelog

All notable changes to this project are recorded here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

- Changed: GeoPackage and FlatGeobuf files are written through Arrow straight to GDAL,
  about 4x faster (10 states, everything on: 51 s -> 12 s), same file and memory.
- Changed: every output is written to `<name>.part.<ext>` and renamed when complete, so
  a failed write keeps the earlier file (builds in parts already did).
- Changed: overlay polygon files are read once per build, not once per part.
- Changed (code layout): the editor's 2,720-line `ui/app.py` is split into an entry
  point and modules under `ui/editor/`; no change in behaviour.
- Added (development): `uv run ty check` type-checks `src/` and `ui/`; ty is in the dev
  extras.

## [3.0.0] - 2026-12-08

The v3 rewrite: a clean-room pipeline from the USGS BBS release to analysis-ready
tables and GIS files, driven by one TOML run profile per project, with a Streamlit
editor for every setting. Verified against the 2026 release (1966–2025): independent
checks V1–V7 (`scripts/validate_outputs.py`), golden tests on real North Carolina
routes, and hand checks H1–H13 (`docs/VERIFICATION.md`). Merged as
kewhiteh/BBS-pipeline#3–#75; details in git log and `docs/STATUS.md`.

Highlights:

- **Data and correctness.** `bbs fetch` downloads a release with MD5 checks and a
  typed Parquet cache tied to it; route and run selection (states, BCRs, strata,
  routes, boundary polygon, RunType, QualityCurrentID, continuity); counts per run
  from 10-stop or 50-stop data or both (hybrid across 1997); zero-fill from each
  route's whole species history; subspecies lumping from the release's scientific
  names; the USGS observer first-year flag; N-year rolling means; long or wide output.
  Repeat runs in a route-year stop the build instead of being picked or summed.
- **Joins.** One column list per table (routes, weather, observer, vehicle, species,
  guilds), with row-count checks so a join can never multiply rows.
- **Guild files.** Any CSV of species traits (matched by AOU, scientific or common
  name, old names included), trait filters, an unmatched report, `bbs guilds
  match|check`, the USGS Patuxent starter file, and the editor's Guild File page.
- **GIS output.** Parquet, CSV, GeoParquet, GeoPackage, FlatGeobuf and GeoJSON; route
  start points with NAD83 provenance in any EPSG projection; polygon overlays.
- **Large builds.** A memory check stops a build before it runs out of memory, and a
  build too big for one pass is built and written in parts, so a whole-country build
  with everything on completes.
- **Reproducibility.** Every output gets a manifest (profile, release, package version,
  git commit, counts after each stage), and `bbs run --config <manifest>` rebuilds it.
- **Editor.** A Build page and a Settings page covering every CLI setting, pick lists
  from the release, Inspect before Run, saved projections, an activity log and an
  error log viewable in the editor.
- **Project.** GitHub Actions CI (ruff + pytest) on every PR.

Changes since the last notes in this file (2026-11-07):

- Changed: `runs.min_continuity` defaults to 0.8 (was 0.0). Profiles that omit it now
  keep only routes surveyed in at least 80% of non-cancelled years; set 0.0 to keep all.
- Changed: `observations.source` defaults to `10_stop` (was `50_stop`). Profiles that
  omit it now read 10-stop data.
- Changed: the editor drops `50_stop` from the Source list when the years start before
  1997 and switches the draft to `10_stop` with a note, instead of a red error; the
  `stops` layout is likewise offered only with `50_stop`.
- Changed: Python 3.12 or later is required (was stated as 3.11, which never worked).
- Changed: the end-year limit is next calendar year instead of a fixed 2026.
- Fixed: `bbs fetch` and the editor's Fetch release button use the profile's download
  timeout, retries and backoff.
- Fixed: guild pick lists find a lumped species named only by its plain common name.
- Fixed (editor, Guild File): table edits no longer mix up unmatched or repeated-AOU
  rows; a trait can't be renamed to `aou` or a note column; the species list follows
  the profile's release; numeric state codes no longer crash the study-area tab.
- Changed (editor): outputs over 100 MB show their path instead of a Download button.
- Changed: vector outputs (GeoPackage, GeoParquet, FlatGeobuf, GeoJSON) use about 2 GB
  less memory to write at 10 states. In GeoParquet, integer columns that contain nulls
  are now stored as integers instead of decimals, matching Parquet.
- Changed: a Run writing a vector file now checks memory for the write too, and stops
  before running out, suggesting Parquet or CSV.
- Added: builds too big for memory are built and written in parts, so a whole-country
  build with everything on completes (CSV, Parquet, GeoPackage, GeoParquet, FlatGeobuf;
  not GeoJSON). `output.part_rows` sets the part size by hand (0 = automatic). The file
  is written as `<name>.part.<ext>` and renamed when complete.
- Changed: Inspect on a vector output sizes the build like the Run.
- Added (editor): a build in parts shows the part it is on and "Built in N parts"; the
  part size is under Output > More: build in parts; each part is in the activity log.
- Changelog started 2026-11-07; earlier history is in git log.

[Unreleased]: https://github.com/kewhiteh/BBS-pipeline/compare/v3.0.0...HEAD
[3.0.0]: https://github.com/kewhiteh/BBS-pipeline/releases/tag/v3.0.0

Tags v1.0.0 and v2.0.0-rc1 below are from the legacy (pre-v3) code, not the current tree (Kyle, 2026-11-07).

## [2.0.0-rc1] - 2026-09-23

- Tag message: "Release Candidate 1 for v2.0.0 Track B Additive Spatial Upgrade". Details: UNKNOWN (ask Kyle); see git log.

## [1.0.0] - 2026-09-23

- Tag message: "release: verified stable v1.0 baseline". Details: UNKNOWN (ask Kyle); see git log.
