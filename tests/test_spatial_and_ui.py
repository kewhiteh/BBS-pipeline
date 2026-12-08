"""Spatial geometry and exporter tests."""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pandas as pd
import polars as pl
import pytest
from shapely.geometry import Point, Polygon

from bbs_pipeline.contracts import OutputContract, OverlaySpec
from bbs_pipeline.spatial.exporter import write_output
from bbs_pipeline.spatial.geometry import build_spatial_geodataframe


def _make_sample_observations() -> pl.DataFrame:
    """Create sample BBS observations with Count10..Count50 and Stop1..Stop50 columns."""
    base: dict[str, list[object]] = {
        "route_id": ["63_001", "63_002"],
        "Year": [2022, 2022],
        "AOU": ["07550", "06740"],
        "route_total": [15, 20],
        "Count10": [3, 4],
        "Count20": [3, 4],
        "Count30": [3, 4],
        "Count40": [3, 4],
        "Count50": [3, 4],
        "Latitude": [35.75, 34.90],
        "Longitude": [-78.65, -78.90],
    }
    for s in range(1, 51):
        base[f"Stop{s}"] = [1 if s <= 15 else 0, 1 if s <= 20 else 0]
    return pl.DataFrame(base)


def test_build_spatial_geodataframe_start_points() -> None:
    obs_df = _make_sample_observations()

    gdf = build_spatial_geodataframe(obs_df, None)

    assert len(gdf) == 2
    assert gdf.crs.to_string() == "EPSG:4326"
    geom_1 = gdf.loc[gdf["route_id"] == "63_002", "geometry"].iloc[0]
    assert isinstance(geom_1, Point)
    # NAD83 -> WGS84 shifts by well under a metre in North Carolina
    assert geom_1.x == pytest.approx(-78.90, abs=1e-4)
    assert geom_1.y == pytest.approx(34.90, abs=1e-4)


def test_strtree_custom_polygon_overlays(tmp_path: Path) -> None:
    obs_df = _make_sample_observations()

    # Create synthetic NC river basin polygons
    neuse_poly = Polygon([(-79.0, 35.5), (-78.0, 35.5), (-78.0, 36.2), (-79.0, 36.2)])
    cape_fear_poly = Polygon([(-79.5, 34.5), (-78.5, 34.5), (-78.5, 35.2), (-79.5, 35.2)])
    basins_gdf = gpd.GeoDataFrame(
        {"name": ["Neuse_Basin", "Cape_Fear_Basin"]},
        geometry=[neuse_poly, cape_fear_poly],
        crs="EPSG:4326",
    )
    basins_path = tmp_path / "nc_basins.parquet"
    basins_gdf.to_parquet(basins_path)

    gdf = build_spatial_geodataframe(obs_df, None, overlays={"watershed": basins_path})
    assert "overlay_watershed" in gdf.columns
    r1_basin = gdf.loc[gdf["route_id"] == "63_001", "overlay_watershed"].iloc[0]
    r2_basin = gdf.loc[gdf["route_id"] == "63_002", "overlay_watershed"].iloc[0]
    assert r1_basin == "Neuse_Basin"
    assert r2_basin == "Cape_Fear_Basin"


def test_overlay_uses_the_chosen_column_and_rejects_a_missing_one(tmp_path: Path) -> None:
    obs_df = _make_sample_observations()
    neuse_poly = Polygon([(-79.0, 35.5), (-78.0, 35.5), (-78.0, 36.2), (-79.0, 36.2)])
    cape_fear_poly = Polygon([(-79.5, 34.5), (-78.5, 34.5), (-78.5, 35.2), (-79.5, 35.2)])
    basins_path = tmp_path / "basins.parquet"
    gpd.GeoDataFrame(
        {"name": ["Neuse_Basin", "Cape_Fear_Basin"], "huc4": ["0302", "0303"]},
        geometry=[neuse_poly, cape_fear_poly],
        crs="EPSG:4326",
    ).to_parquet(basins_path)

    spec = OverlaySpec(file=basins_path, column="huc4")
    gdf = build_spatial_geodataframe(obs_df, None, overlays={"basin": spec})
    labels = dict(zip(gdf["route_id"], gdf["overlay_basin"], strict=True))
    assert (labels["63_001"], labels["63_002"]) == ("0302", "0303")

    with pytest.raises(ValueError, match="has no column 'HUC8'. Columns: name, huc4"):
        build_spatial_geodataframe(
            obs_df, None, overlays={"basin": OverlaySpec(file=basins_path, column="HUC8")}
        )


@pytest.mark.parametrize(
    "name", ["o.parquet", "o.csv", "o.geoparquet", "o.gpkg", "o.fgb", "o.geojson"]
)
def test_each_format_writes_one_file(tmp_path: Path, name: str) -> None:
    output = OutputContract(path=tmp_path / name, crs="EPSG:5070", layer_name="birds")

    path = write_output(_make_sample_observations(), None, output)

    assert sorted(p.name for p in tmp_path.iterdir()) == [name]
    if output.is_vector:
        gdf = (
            gpd.read_parquet(path)
            if name.endswith(".geoparquet")
            else gpd.read_file(path, layer="birds" if name.endswith(".gpkg") else None)
        )
        assert gdf.crs.to_epsg() == 5070
        assert list(gdf.columns)[-1] == "geometry"


def test_unknown_output_extension_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown output extension '.xlsx'"):
        OutputContract(path=Path("o.xlsx"))


def _merge_reference(obs_df: pl.DataFrame, routes, overlays) -> gpd.GeoDataFrame:
    """The pre-2026-12-08 build (pandas merge + reorder), kept to prove the new one agrees."""
    from bbs_pipeline.spatial.geometry import route_geodataframe

    routes_gdf = route_geodataframe(obs_df, routes, overlays, "EPSG:4326")
    geom = routes_gdf.geometry.name
    merged = obs_df.to_pandas().merge(routes_gdf, on="route_id", how="left", validate="m:1")
    gdf = gpd.GeoDataFrame(merged, geometry=geom, crs=routes_gdf.crs)
    return gdf[[c for c in gdf.columns if c != geom] + [geom]]


@pytest.mark.parametrize("suffix", ["geoparquet", "gpkg", "fgb", "geojson"])
def test_vector_files_match_the_old_merge_build(tmp_path: Path, suffix: str) -> None:
    """Memory cut (STATUS.md): same file contents as the merge-based build, every format."""
    obs = pl.DataFrame(
        {
            "route_id": ["63_001", "63_002", "63_001", "63_003"],
            "Year": [2021, 2021, 2022, 2022],
            "AOU": ["07550", None, "07550", "06740"],
            "route_total": [3, None, 5, 0],
            "rolling_mean": [1.5, None, 2.0, 0.0],
            "is_first_year": [True, None, False, True],
        }
    )
    routes = pl.DataFrame(
        {
            "route_id": ["63_001", "63_002", "63_003"],
            # FlatGeobuf can't write a NULL geometry (known limitation, STATUS.md)
            "Latitude": [35.75, 36.0 if suffix == "fgb" else None, 34.90],
            "Longitude": [-78.65, -78.0, -78.90],
        },
        schema_overrides={"Latitude": pl.Float64},
    )
    basins = tmp_path / "basins.parquet"
    gpd.GeoDataFrame(
        {"name": ["Neuse"]},
        geometry=[Polygon([(-79.0, 35.5), (-78.0, 35.5), (-78.0, 36.2), (-79.0, 36.2)])],
        crs="EPSG:4326",
    ).to_parquet(basins)
    overlays = {"basin": basins}

    def read(path: Path) -> gpd.GeoDataFrame:
        return gpd.read_parquet(path) if suffix == "geoparquet" else gpd.read_file(path)

    def write(gdf: gpd.GeoDataFrame, path: Path) -> Path:
        if suffix == "geoparquet":
            gdf.to_parquet(path)
        else:
            gdf.to_file(path)
        return path

    new = read(write(build_spatial_geodataframe(obs, routes, overlays), tmp_path / f"n.{suffix}"))
    old = read(write(_merge_reference(obs, routes, overlays), tmp_path / f"o.{suffix}"))
    assert list(new.columns) == list(old.columns)
    assert new.crs == old.crs

    # GeoParquet now keeps pandas' Arrow types, so integers with nulls stay integers
    # (the merge made them floats); compare values with nulls as None.
    def values(gdf: gpd.GeoDataFrame) -> dict[str, list]:
        frame = pd.DataFrame(gdf.drop(columns="geometry")).astype(object)
        return {
            c: [
                None
                if pd.isna(v)
                else float(v)
                if isinstance(v, int | float) and not isinstance(v, bool)
                else v
                for v in frame[c]
            ]
            for c in frame
        }

    assert values(new) == values(old)
    if suffix != "geoparquet":
        assert dict(new.dtypes) == dict(old.dtypes)
    else:
        assert "int64" in str(new["route_total"].dtype)
    assert list(new.geometry.is_empty | new.geometry.isna()) == list(
        old.geometry.is_empty | old.geometry.isna()
    )
    assert new.geometry.geom_equals(old.geometry).sum() == old.geometry.notna().sum() - (
        old.geometry.is_empty.sum()
    )
