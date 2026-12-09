"""Builds in parts equal one-pass builds (docs/instructions/CHUNKED_BUILDS_PLAN.md)."""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import pandas as pd
import polars as pl
import pytest
from polars.testing import assert_frame_equal
from shapely.geometry import Polygon

from bbs_pipeline.config import profile_from_data
from bbs_pipeline.engine.ecology import part_ranges
from bbs_pipeline.pipeline import run_profile
from bbs_pipeline.spatial import exporter

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "tests" / "fixtures" / "real" / "release"
GUILDS = ROOT / "guilds" / "pwrc_species_groups.csv"
PART_ROWS = 2500  # the fixture's ~8,000-row output in 4+ parts


def _profile(tmp_path: Path, name: str, part_rows: int = 0, **sections: dict):
    data: dict = {
        "source": {"raw_dir": str(RELEASE), "cache_dir": str(tmp_path / "c"), "offline": True},
        "runs": {"start_year": 2015, "end_year": 2024},
        "observations": {"source": "50_stop", "rolling_years": 3},
        "joins": {t: ["*"] for t in ("routes", "weather", "observer", "vehicle", "species")},
        "output": {"path": str(tmp_path / name), "part_rows": part_rows},
    }
    for key, value in sections.items():
        data[key] = {**data.get(key, {}), **value}
    return profile_from_data(data)


def _read(path: Path):
    if path.suffix == ".csv":
        return path.read_bytes()
    if path.suffix == ".parquet":
        return pl.read_parquet(path)
    frame = gpd.read_parquet(path) if path.suffix == ".geoparquet" else gpd.read_file(path)
    return frame


def _same(a, b) -> None:
    if isinstance(a, bytes):
        assert a == b
    elif isinstance(a, pl.DataFrame):
        assert_frame_equal(a, b)
    else:
        assert a.crs == b.crs
        assert bool(a.geometry.geom_equals(b.geometry).all())
        pd.testing.assert_frame_equal(
            pd.DataFrame(a.drop(columns="geometry")), pd.DataFrame(b.drop(columns="geometry"))
        )


@pytest.mark.parametrize("shape", ["long", "wide"])
@pytest.mark.parametrize("suffix", ["csv", "parquet", "gpkg", "fgb", "geoparquet"])
def test_parts_write_the_same_file_as_one_pass(tmp_path: Path, suffix: str, shape: str) -> None:
    basins = tmp_path / "b.parquet"
    gpd.GeoDataFrame(
        {"name": ["east"]},
        geometry=[Polygon([(-79.0, 34.0), (-75.0, 34.0), (-75.0, 37.0), (-79.0, 37.0)])],
        crs="EPSG:4326",
    ).to_parquet(basins)
    output = {"shape": shape, "overlays": {"basin": str(basins)} if suffix != "csv" else {}}
    if shape == "wide":
        output["wide_value"] = "rolling_mean"
    one = run_profile(_profile(tmp_path / "one", f"o.{suffix}", output=output))
    many = run_profile(_profile(tmp_path / "many", f"o.{suffix}", PART_ROWS, output=output))

    assert one.output_parts == 1 and many.output_parts >= 3
    _same(_read(one.exported_files[0]), _read(many.exported_files[0]))
    assert many.output_rows == one.output_rows
    assert many.output_columns == one.output_columns
    assert many.preview_records == one.preview_records
    assert many.funnel_metrics == one.funnel_metrics
    manifest = json.loads(many.exported_files[1].read_text())
    assert manifest["parts"] == many.output_parts
    assert not list((tmp_path / "many").glob("*.part.*"))


def test_inspect_in_parts_agrees_with_one_pass_and_guild_report(tmp_path: Path) -> None:
    guilds = {"file": str(GUILDS), "filters": {"breeding_habitat": ["woodland"]}}
    one = run_profile(_profile(tmp_path / "1", "o.parquet", guilds=guilds), export=False)
    many = run_profile(
        _profile(tmp_path / "2", "o.parquet", PART_ROWS, guilds=guilds), export=False
    )
    assert many.output_parts > 1 and not many.exported_files
    assert many.guild_report == one.guild_report
    for field in ("output_rows", "output_columns", "preview_records", "funnel_metrics"):
        assert getattr(many, field) == getattr(one, field), field


def test_every_part_gets_every_year_column(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A route range missing some years still writes all the build's year columns."""
    profile = _profile(tmp_path, "w.parquet", 400, output={"shape": "wide"})
    parts: list[pl.DataFrame] = []
    real = exporter._write_parts

    def spy(frames, *args):
        def keep():
            for df in frames:
                parts.append(df)
                yield df

        return real(keep(), *args)

    monkeypatch.setattr(exporter, "_write_parts", spy)
    result = run_profile(profile)
    assert len(parts) > 3
    assert all(p.columns == result.output_columns for p in parts)
    assert len({tuple(p.schema.items()) for p in parts}) == 1  # one type per column


def test_a_failed_part_leaves_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "o.gpkg"
    out.write_text("earlier output")
    from bbs_pipeline.engine import ecology

    real = ecology.OutputParts.frame

    def fail_third(self, i: int):
        if i == 2:
            raise RuntimeError("boom")
        return real(self, i)

    monkeypatch.setattr(ecology.OutputParts, "frame", fail_third)
    with pytest.raises(RuntimeError, match="boom"):
        run_profile(_profile(tmp_path, "o.gpkg", PART_ROWS))
    assert out.read_text() == "earlier output"  # kept until a build succeeds
    assert not list(tmp_path.glob("*.part.*"))


def test_geojson_cannot_be_written_in_parts(tmp_path: Path) -> None:
    from bbs_pipeline.config import ProfileError

    with pytest.raises((ProfileError, ValueError), match="GeoJSON can't be written in parts"):
        _profile(tmp_path, "o.geojson", PART_ROWS).to_bundle()


def test_part_ranges_keep_whole_routes_in_order() -> None:
    ids = pl.Series(["01_001"] * 3 + ["01_002"] * 5 + ["02_001"] * 2 + ["02_002"] * 4)
    assert part_ranges(ids, 6) == [(0, 3), (3, 5), (8, 6)]
    assert part_ranges(ids, 100) == [(0, 14)]
    assert part_ranges(ids, 1) == [(0, 3), (3, 5), (8, 2), (10, 4)]  # a big route alone
