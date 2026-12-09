"""One-pass vector files through Arrow, overlays read once, writes via a part file."""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pandas as pd
import polars as pl
import pytest
from shapely.geometry import Polygon

from bbs_pipeline.config import profile_from_data
from bbs_pipeline.contracts import OutputContract
from bbs_pipeline.pipeline import run_profile
from bbs_pipeline.sources.loader import load_sources
from bbs_pipeline.spatial import geometry
from bbs_pipeline.spatial.exporter import write_output
from bbs_pipeline.spatial.geometry import build_spatial_geodataframe
from bbs_pipeline.stages.common import normalize_canonical_keys

RELEASE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "real" / "release"


def _basins(tmp_path: Path) -> Path:
    path = tmp_path / "basins.gpkg"
    gpd.GeoDataFrame(
        {"name": ["east"]},
        geometry=[Polygon([(-79.0, 34.0), (-75.0, 34.0), (-75.0, 37.0), (-79.0, 37.0)])],
        crs="EPSG:4326",
    ).to_file(path)
    return path


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory):
    """The fixture's observations (all joins) and routes."""
    tmp = tmp_path_factory.mktemp("built")
    profile = profile_from_data(
        {
            "source": {"raw_dir": str(RELEASE), "cache_dir": str(tmp / "c"), "offline": True},
            "runs": {"start_year": 2015, "end_year": 2024},
            "observations": {"source": "50_stop", "rolling_years": 3},
            "joins": {t: ["*"] for t in ("routes", "weather", "observer", "vehicle", "species")},
            "output": {"path": str(tmp / "o.parquet"), "manifest": False},
        }
    )
    run_profile(profile)
    routes = normalize_canonical_keys(load_sources(profile.to_bundle().protocol).tables["routes"])
    return pl.read_parquet(tmp / "o.parquet"), routes


@pytest.mark.parametrize("suffix", ["gpkg", "fgb"])
def test_arrow_vector_file_matches_the_geopandas_writer(tmp_path: Path, built, suffix: str) -> None:
    df, routes = built
    overlays = {"basin": _basins(tmp_path)}
    output = OutputContract(path=tmp_path / f"new.{suffix}", crs="EPSG:5070", overlays=overlays)
    new = gpd.read_file(write_output(df, routes, output))

    old_path = tmp_path / f"old.{suffix}"  # the v3.0.0 writer
    gdf = build_spatial_geodataframe(df, routes, overlays=overlays, crs="EPSG:5070")
    if suffix == "gpkg":
        gdf.to_file(old_path, driver="GPKG", layer=output.layer_name)
    else:
        gdf.to_file(old_path, driver="FlatGeobuf")
    old = gpd.read_file(old_path)

    assert new.crs == old.crs and list(new.columns) == list(old.columns)
    assert bool(new.geometry.geom_equals(old.geometry).all())
    pd.testing.assert_frame_equal(
        pd.DataFrame(new.drop(columns="geometry")), pd.DataFrame(old.drop(columns="geometry"))
    )


@pytest.mark.parametrize("suffix", ["csv", "parquet", "gpkg", "geoparquet", "geojson"])
def test_a_failed_write_keeps_the_earlier_file(
    tmp_path: Path, built, suffix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    df, routes = built
    out = tmp_path / f"o.{suffix}"
    out.write_text("earlier output")

    def boom(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(pl.DataFrame, "write_parquet", boom)
    monkeypatch.setattr(pl.DataFrame, "write_csv", boom)
    monkeypatch.setattr(geometry, "route_geodataframe", boom)
    with pytest.raises(RuntimeError, match="disk full"):
        write_output(df.head(10), routes, OutputContract(path=out))
    assert out.read_text() == "earlier output"
    assert sorted(p.name for p in tmp_path.iterdir()) == [out.name]


def test_overlays_are_read_once_for_a_build_in_parts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    geometry._overlay_index.cache_clear()
    reads: list[Path] = []
    real = geometry.load_boundary

    def counting(path, *args, **kwargs):
        reads.append(Path(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(geometry, "load_boundary", counting)
    profile = profile_from_data(
        {
            "source": {"raw_dir": str(RELEASE), "cache_dir": str(tmp_path / "c"), "offline": True},
            "runs": {"start_year": 2015, "end_year": 2024},
            "observations": {"source": "50_stop"},
            "output": {
                "path": str(tmp_path / "o.gpkg"),
                "part_rows": 2500,
                "overlays": {"basin": str(_basins(tmp_path))},
            },
        }
    )
    result = run_profile(profile)
    assert result.output_parts >= 3
    assert len(reads) == 1
