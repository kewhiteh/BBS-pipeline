---
schema: cross-model-state/v1
project: bbs-pipeline
status: active
updated: 2026-12-12
updated_by: iggy
base_commit: 55d9f8b
---

> **Authority:** This file supersedes prior chat history and assistant memory.
> Repo agents: compare `base_commit` to HEAD before acting; flag drift first.

# BBS-pipeline — state

## Now
- Config-driven extraction of North American Breeding Bird Survey data (v3); one TOML run profile per project, CLI plus Streamlit editor.
- v3.0.0 published 2026-12-08; post-release PRs #77, #78, #79 merged the same evening.
- Remaining pre-public work is the fine-toothed LLM scrub.

## Next step
- **Immediate:** Fine-toothed LLM scrub of BBS before public release — Kyle + Claude.
- **Done when:** every LLM-generated file/section has been reviewed, rewritten, or removed, and Kyle signs off the release as public-ready.

## Decided
- D-001: Cut v3.0.0 — release prep merged, published by Kyle 2026-12-08 — by: kyle — ratified: pr#76
- D-002: `runs.min_continuity` defaults to 0.8 (was 0.0) — academic rigour without opening the setting every time (plan U7) — 2026-11-09 — by: kyle — ratified: pr#28
- D-003: `observations.source` defaults to `10_stop` (was `50_stop`) — 10-stop data cover 1966 on, 50-stop only 1997 on, so the widest option is the default — 2026-11-09 — by: kyle — ratified: pr#25
- D-004: Observer experience is the USGS first-year flag only; tenure tiers removed — matches USGS trend analysis; the tiers counted years after the run — 2026-11-07 — by: kyle — ratified: pr#15
- D-005: Repeat runs in a route-year stop the build (no tie-break, no summing); keeping them is not supported — they matter only for method studies (plan D3) — 2026-11-09 — by: kyle — ratified: pr#40
- D-006: Review decisions — year limit is current year + 1; editor Download off for outputs over 100 MB; chunked builds start automatically; GeoJSON refused for chunked builds; installs from a repo checkout only — from the outside review — 2026-12-08 — by: kyle — ratified: pr#67
- D-007: Chunked whole-country builds per design C1–C5 as recommended (`docs/instructions/CHUNKED_BUILDS_PLAN.md`) — Inspect and Run agree on what fits; results match a single-pass build — 2026-12-08 — by: kyle — ratified: pr#72
- D-008: Output projection list is EPSG:4326, 4269, 5070, 32119 (NC State Plane), 3857, plus "Other" — v3 config takes EPSG codes only — 2026-11-07 — by: kyle — ratified: pr#17
- D-009: Branches live in kewhiteh/BBS-pipeline, not a fork; a ruleset on `main` requires a PR with 1 approval — nothing reaches `main` without Kyle's approval — 2026-11-07 — by: kyle — ratified: pr#20

## Rejected
<!-- None recorded. -->


## Open questions
- Q-001: What is the scrub's scope — docs only, or code comments and generated files too? — decides: kyle
- Q-002: When does BBS Phase 2 (full-scope rerun of the 5812 study) start? Parked until after the certificate; notes in Kyle's GHY 5812 project files (`claude/phase2_holes_and_ideas.md` there — not in this repo) — decides: kyle
- Q-003: Should every run manifest also carry the release citation string next to the DOI? — kyle

## Proposed (not ratified)
- P-001: BBS + MAPS integrated analysis — the bird version of co-kriging: dense, shallow BBS counts + sparse, deep MAPS demography — from: kyle — 2026-12-08. Blocked on MAPS data access/digitization.
- P-002: Before public release, add a README "Data source and credit" section: 2026 BBS release citation (doi:10.5066/P144YU3S, year 2026), volunteer acknowledgement, no-endorsement and no-liability disclaimer, and a line that code is MIT while BBS data and fixtures are CC0 — release metadata asks for citation and acknowledgement; repo has none — from: claude-duet 2026-12-12
- P-003: Add a short notice in tests/fixtures/real/ saying the files are a 12-route NC subset of doi:10.5066/P144YU3S, not the official release, CC0 — fixtures keep official file names — from: claude-duet 2026-12-12

## Invariants / don't-touch
- Species code names come only from the release metadata XML, never from a typed-in table.
- No public release until the LLM scrub is done.

## Non-goals
- None recorded — do not infer any.

## Working context
- Last known merged PR: #79 (type-checking `src/` and `ui/` with `ty`, 2026-12-08).
- #77: ~4x faster GeoPackage/FlatGeobuf writes, atomic `.part`-file outputs. #78: split 2k-line `ui/app.py` into modules, no behaviour change.

## Read for depth
- `docs/STATUS.md`
- `CHANGELOG.md`
- `docs/RESUME.md` (replaced by this STATE.md on pilot, per hard consolidation — everywhere except UPSF)
- Idea tracker (Iggy's, in Muse): BBS-pipeline entry #4, BBS + MAPS entry #17

## Recent changes
- 2026-12-12: Duet research backlog report filed as proposals/questions (2 P, 1 Q) — from: claude-duet via iggy
- 2026-12-08: v3.0.0 published by Kyle.
- 2026-12-08: PR #77 merged (faster GeoPackage writer).
- 2026-12-08: PR #78 merged (editor split).
- 2026-12-08: PR #79 merged (type-checking with ty).
- 2026-12-09: Pointer fixes (RESUME path, tracker reference, Q-002 notes location).
