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
1. Bug fixes: this branch `pr1-bugfixes` (kewhiteh/BBS-pipeline PR, awaiting Kyle's review).
2. CI: GitHub Actions running ruff + pytest; Kyle pushes/approves the workflow file on the website.
3. Vector-export memory cut + memory check for Run (incl. `check_memory(in_use=...)`).
4. Whole-country chunked builds: design note first (items listed in STATUS.md).
5. v3.0.0 release: move `[Unreleased]` to `[3.0.0]`, tag after Kyle's go-ahead.
After v3.0.0: split `ui/app.py`, add a type checker.
When Kyle reports an editor problem, read `logs/ui_activity.log` first.
## Where I left off
PR 1 pushed: fetch settings, guild pick-list names, Guild File table/rename/release/state
fixes, 100 MB download cap, Python >=3.12, calendar year limit, stale docs. Guild File
fixes that live only in `ui/app.py` (rename guard, numeric states, release, download cap)
have no AppTest coverage: checked by reading and lint only, not clicked in the browser.
## Checks at stop
`uv run ruff check .` green; `uv run ruff format --check .` green; `uv run pytest -q` 234 passed; `uv run python scripts/validate_outputs.py` all PASS. 2026-12-08, branch pr1-bugfixes.
## Blocked / DECISION needed
- None.
## Read next
- [instructions/GUILD_WIZARD_PLAN.md](instructions/GUILD_WIZARD_PLAN.md): Guild File wizard decisions, mock-up, build order
- [instructions/UI_REDESIGN_PLAN.md](instructions/UI_REDESIGN_PLAN.md): editor redesign decisions and mock-up
- [STATUS.md](STATUS.md): verified facts, decisions, limitations, open items
- [VERIFICATION.md](VERIFICATION.md): what is verified against real data, by script / tests / hand, and what is not
- [instructions/BBS_V3_REFACTOR_PLAN.md](instructions/BBS_V3_REFACTOR_PLAN.md): active plan and D1–D13 decision table
- [REPO_STANDARD.md](REPO_STANDARD.md), [../AGENTS.md](../AGENTS.md), [../CHANGELOG.md](../CHANGELOG.md)
