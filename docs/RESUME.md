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
4. Done (PR 4a #73, PR 4b editor): builds in parts. Design note [instructions/CHUNKED_BUILDS_PLAN.md](instructions/CHUNKED_BUILDS_PLAN.md) signed off 2026-12-08 (C1–C5 as recommended); build in two PRs.
5. v3.0.0 release: changelog done on branch `release-3.0.0` (PR awaiting Kyle). Then Kyle tags `v3.0.0` on main and creates the GitHub release on the website (steps in the PR).
After v3.0.0: split `ui/app.py`, add a type checker.
When Kyle reports an editor problem, read `logs/ui_activity.log` first.
## Where I left off
All five plan PRs built; 4a/4b merged (kewhiteh/BBS-pipeline#73, #75). Release PR open:
CHANGELOG `[3.0.0] - 2026-12-08`; version 3.0.0 was already set. After merge, Kyle tags.
Suggested follow-ups (not asked yet): one-pass GeoPackage/FlatGeobuf through
`pyogrio.write_arrow` (faster); split `ui/app.py`; add a type checker.
Big test runs: use a watchdog (exit at 11 GB), never an unguarded run. WSL swap is 16 GB.
Every CI workflow edit is a website step for Kyle (no `workflow` token scope).
## Checks at stop
`uv run ruff check .` green; `uv run ruff format --check .` green; `uv run pytest -q` 258 passed; `uv run python scripts/validate_outputs.py` all PASS. 2026-12-08, branch release-3.0.0.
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
