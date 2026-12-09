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
3. Done: vector-export memory cut + Run memory check (kewhiteh/BBS-pipeline#71).
4. Whole-country chunked builds: design note [instructions/CHUNKED_BUILDS_PLAN.md](instructions/CHUNKED_BUILDS_PLAN.md) signed off 2026-12-08 (C1–C5 as recommended); build in two PRs.
5. v3.0.0 release: move `[Unreleased]` to `[3.0.0]`, tag after Kyle's go-ahead.
After v3.0.0: split `ui/app.py`, add a type checker.
When Kyle reports an editor problem, read `logs/ui_activity.log` first.
## Where I left off
Plan PR 4a (engine + CLI builds in parts) pushed on branch `sliced-builds`, stacked on the
design-note PR. All states now complete (CHUNKED_BUILDS_PLAN.md "As Built"). Next: PR 4b,
the editor (spinner "part 3 of 9", result line, `part_rows` under More, activity log).
Two all-states test runs ran WSL out of memory before the part size was fixed; WSL swap is
now 16 GB. Big test runs: use a watchdog (exit at 11 GB), never an unguarded run.
Every CI workflow edit is a website step for Kyle (no `workflow` token scope).
## Checks at stop
`uv run ruff check .` green; `uv run ruff format --check .` green; `uv run pytest -q` 255 passed; `uv run python scripts/validate_outputs.py` all PASS. 2026-12-08, branch sliced-builds.
## Blocked / DECISION needed
- None.
## Read next
- [instructions/CHUNKED_BUILDS_PLAN.md](instructions/CHUNKED_BUILDS_PLAN.md): chunked whole-country builds, decisions C1–C5 (signed off)
- [instructions/GUILD_WIZARD_PLAN.md](instructions/GUILD_WIZARD_PLAN.md): Guild File wizard decisions, mock-up, build order
- [instructions/UI_REDESIGN_PLAN.md](instructions/UI_REDESIGN_PLAN.md): editor redesign decisions and mock-up
- [STATUS.md](STATUS.md): verified facts, decisions, limitations, open items
- [VERIFICATION.md](VERIFICATION.md): what is verified against real data, by script / tests / hand, and what is not
- [instructions/BBS_V3_REFACTOR_PLAN.md](instructions/BBS_V3_REFACTOR_PLAN.md): active plan and D1–D13 decision table
- [REPO_STANDARD.md](REPO_STANDARD.md), [../AGENTS.md](../AGENTS.md), [../CHANGELOG.md](../CHANGELOG.md)
