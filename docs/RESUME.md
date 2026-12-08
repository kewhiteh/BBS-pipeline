---
project: BBS-pipeline
aliases: [BBS pipeline, BBS ETL]
state: active
updated: 2026-12-08
review: yes   # ruleset on main requires a PR (gh api repos/kewhiteh/BBS-pipeline/rules/branches/main), checked 2026-11-07
last_audit: none recorded
---
# Resume
## Next
Goal (Kyle, 2026-12-08): the five-PR plan in STATUS.md "Open items" (from an outside
review), then v3.0.0.
1-2. Done: bug fixes (kewhiteh/BBS-pipeline#67), CI (#68, #69; #70 moves actions to Node 24).
3. Vector-export memory cut + Run memory check: branch `export-memory`, PR awaiting Kyle.
4. Whole-country chunked builds: design note first (items listed in STATUS.md).
5. v3.0.0 release: move `[Unreleased]` to `[3.0.0]`, tag after Kyle's go-ahead.
After v3.0.0: split `ui/app.py`, add a type checker.
When Kyle reports an editor problem, read `logs/ui_activity.log` first.
## Where I left off
PR 3 pushed: vector export converts through Arrow-backed pandas (10-state GeoPackage
10.8 -> 8.7 GB); vector Runs are memory-checked at 2.5x the table. Numbers in STATUS.md
"Memory check". New known limitation: FlatGeobuf can't write a NULL geometry.
Every CI workflow edit is a website step for Kyle (no `workflow` token scope).
## Checks at stop
`uv run ruff check .` green; `uv run ruff format --check .` green; `uv run pytest -q` 240 passed; `uv run python scripts/validate_outputs.py` all PASS. 2026-12-08, branch export-memory.
## Blocked / DECISION needed
- None.
## Read next
- [instructions/GUILD_WIZARD_PLAN.md](instructions/GUILD_WIZARD_PLAN.md): Guild File wizard decisions, mock-up, build order
- [instructions/UI_REDESIGN_PLAN.md](instructions/UI_REDESIGN_PLAN.md): editor redesign decisions and mock-up
- [STATUS.md](STATUS.md): verified facts, decisions, limitations, open items
- [VERIFICATION.md](VERIFICATION.md): what is verified against real data, by script / tests / hand, and what is not
- [instructions/BBS_V3_REFACTOR_PLAN.md](instructions/BBS_V3_REFACTOR_PLAN.md): active plan and D1–D13 decision table
- [REPO_STANDARD.md](REPO_STANDARD.md), [../AGENTS.md](../AGENTS.md), [../CHANGELOG.md](../CHANGELOG.md)
