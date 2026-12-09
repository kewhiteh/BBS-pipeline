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
v3.0.0 is tagged and released (2026-12-08). Follow-ups after it, in order
(STATUS.md "Open items", "Follow-ups after v3.0.0", with gotchas):
Done: Arrow vector writes (kewhiteh/BBS-pipeline#77), editor split (#78). Type checker
(ty): branch `type-checker`, PR awaiting Kyle, then his website edit adds it to CI.
When Kyle reports an editor problem, read `logs/ui_activity.log` first.
## Where I left off
Gemini's five-PR plan is done (kewhiteh/BBS-pipeline#67–#76); v3.0.0 tagged.
Big test runs: watchdog at 11 GB, never unguarded (WSL swap now 16 GB). CI workflow
edits are website steps for Kyle (no `workflow` token scope).
## Checks at stop
`uv run ruff check .` green; `uv run ruff format --check .` green; `uv run ty check` green; `uv run pytest -q` 266 passed; `uv run python scripts/validate_outputs.py` all PASS. 2026-12-08, branch type-checker.
## Blocked / DECISION needed
- None.
## Read next
- [instructions/CHUNKED_BUILDS_PLAN.md](instructions/CHUNKED_BUILDS_PLAN.md): builds in parts, as built
- [instructions/](instructions/): the v3 refactor (D1–D13), guild wizard and editor redesign plans
- [STATUS.md](STATUS.md): verified facts, decisions, limitations, open items
- [VERIFICATION.md](VERIFICATION.md): what is verified against real data, by script / tests / hand, and what is not
- [REPO_STANDARD.md](REPO_STANDARD.md), [../AGENTS.md](../AGENTS.md), [../CHANGELOG.md](../CHANGELOG.md)
