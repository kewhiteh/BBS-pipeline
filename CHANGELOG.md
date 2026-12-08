# Changelog

All notable changes to this project are recorded here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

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
- Changelog started 2026-11-07; earlier history is in git log.

Tags v1.0.0 and v2.0.0-rc1 below are from the legacy (pre-v3) code, not the current tree (Kyle, 2026-11-07).

## [2.0.0-rc1] - 2026-09-23

- Tag message: "Release Candidate 1 for v2.0.0 Track B Additive Spatial Upgrade". Details: UNKNOWN (ask Kyle); see git log.

## [1.0.0] - 2026-09-23

- Tag message: "release: verified stable v1.0 baseline". Details: UNKNOWN (ask Kyle); see git log.
