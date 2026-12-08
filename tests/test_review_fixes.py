"""Regression tests for bugs found in the 2026-12-08 outside review (STATUS.md, Open items)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from bbs_pipeline import cli
from bbs_pipeline.config import profile_from_data, save_profile
from bbs_pipeline.values import collect_values

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "tests" / "fixtures" / "real" / "release"


def test_bbs_fetch_uses_the_profile_download_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = profile_from_data(
        {
            "source": {
                "raw_dir": str(tmp_path / "raw"),
                "http_timeout_seconds": 7.5,
                "http_retries": 5,
                "http_backoff_seconds": 2.0,
            }
        }
    )
    path = tmp_path / "p.toml"
    save_profile(profile, path)
    seen: dict = {}

    def fake_fetch(release, dest, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(title="t", doi=release, item_id="i", files=[], fetched_at="x")

    monkeypatch.setattr(cli, "fetch_release", fake_fetch)
    assert cli.main(["fetch", "--config", str(path)]) == 0
    assert seen == {"timeout": 7.5, "retries": 5, "backoff": 2.0}


def test_guild_pick_lists_match_lumped_species_by_plain_name(tmp_path: Path) -> None:
    guilds = tmp_path / "g.csv"
    guilds.write_text("common_name,habitat\nDark-eyed Junco,forest\n", encoding="utf-8")
    profile = profile_from_data(
        {
            "source": {
                "raw_dir": str(RELEASE),
                "cache_dir": str(tmp_path / "cache"),
                "offline": True,
            },
            "runs": {"start_year": 2015, "end_year": 2024},
            "observations": {"source": "50_stop"},
            "guilds": {"file": str(guilds)},
        }
    )
    values = collect_values(profile)
    assert values.guild_traits["habitat"] == ["forest"]


def test_guild_table_edits_match_rows_by_position_not_aou() -> None:
    from bbs_pipeline.guild_draft import apply_table_edits

    rows = [
        {"aou": "", "common_name": "Mystery bird", "habitat": ""},
        {"aou": "", "common_name": "Other mystery", "habitat": ""},
        {"aou": "07550", "common_name": "Wood Thrush", "habitat": ""},
    ]
    draft = {"traits": {"habitat": ["forest"]}, "notes": [], "rows": list(rows)}
    # Row 0 deleted in the table; row 1 edited; row 2 untouched.
    edited = [
        {"_row": 1, "aou": "", "habitat": "forest"},
        {"_row": 2, "aou": "07550", "habitat": "—"},
    ]
    removed, changed = apply_table_edits(draft, rows, edited, "—")

    assert changed and removed == [""]
    assert [r["common_name"] for r in draft["rows"]] == ["Other mystery", "Wood Thrush"]
    assert draft["rows"][0]["habitat"] == "forest"
    assert draft["rows"][1]["habitat"] == ""


def test_year_limit_follows_the_calendar_not_a_fixed_release() -> None:
    import datetime as dt

    from bbs_pipeline.config import ProfileError

    next_year = dt.date.today().year + 1
    ok = profile_from_data({"runs": {"start_year": 2000, "end_year": next_year}})
    assert ok.runs.end_year == next_year
    with pytest.raises((ProfileError, ValueError), match=str(next_year)):
        profile_from_data({"runs": {"start_year": 2000, "end_year": next_year + 1}})
