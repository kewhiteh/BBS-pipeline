"""Write the observation table to one file; the format comes from the file extension."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from pathlib import Path

import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq
import pyogrio
from geopandas.io.arrow import _geopandas_to_arrow

from bbs_pipeline.contracts import ExportFormat, OutputContract
from bbs_pipeline.spatial.geometry import build_spatial_geodataframe

VECTOR_DRIVERS: dict[ExportFormat, str] = {
    ExportFormat.GPKG: "GPKG",
    ExportFormat.FLATGEOBUF: "FlatGeobuf",
    ExportFormat.GEOJSON: "GeoJSON",
}


def write_output(
    observations_df: pl.DataFrame,
    routes_df: pl.DataFrame | pl.LazyFrame | None,
    output: OutputContract,
) -> Path:
    """Write observations to ``output.path``; vector formats get route start points.

    Like a build in parts, the file is written to ``part_path`` and renamed when
    complete, so a failed write leaves any earlier output in place. GeoPackage and
    FlatGeobuf go to GDAL through Arrow (``write_output_parts`` with one part), which
    is faster than going through geopandas.
    """
    fmt = output.format
    if fmt in (ExportFormat.GPKG, ExportFormat.FLATGEOBUF):
        return write_output_parts([observations_df], routes_df, output)

    path = Path(output.path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = part_path(path)
    temp.unlink(missing_ok=True)
    try:
        if fmt == ExportFormat.PARQUET:
            observations_df.write_parquet(temp)
        elif fmt == ExportFormat.CSV:
            observations_df.write_csv(temp)
        else:
            gdf = build_spatial_geodataframe(
                observations_df, routes_df, overlays=output.overlays, crs=output.crs
            )
            if fmt == ExportFormat.GEOPARQUET:
                gdf.to_parquet(temp)
            else:
                gdf.to_file(temp, driver=VECTOR_DRIVERS[fmt])
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    temp.replace(path)
    return path


CSV_PIECE_ROWS = 100_000  # rows written per call when a CSV is written in parts


def part_path(path: Path) -> Path:
    """Where an output is written until it is complete: ``name.part.ext``."""
    return path.with_name(f"{path.stem}.part{path.suffix}")


def write_output_parts(
    parts: Iterable[pl.DataFrame],
    routes_df: pl.DataFrame | pl.LazyFrame | None,
    output: OutputContract,
) -> Path:
    """Write ``parts`` (in order) as one file, holding one part in memory at a time.

    Writes to ``part_path`` and renames it only after the last part, so a failed build
    leaves no file under the output name (and any earlier output stays until then).
    Same file contents as ``write_output`` on the parts joined together.
    """
    path = Path(output.path)
    if output.format == ExportFormat.GEOJSON:
        raise ValueError("GeoJSON can't be written in parts; use GeoPackage or Parquet.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = part_path(path)
    temp.unlink(missing_ok=True)
    try:
        _write_parts(iter(parts), routes_df, output, temp)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    temp.replace(path)
    return path


def _write_parts(
    parts: Iterator[pl.DataFrame],
    routes_df: pl.DataFrame | pl.LazyFrame | None,
    output: OutputContract,
    temp: Path,
) -> None:
    fmt = output.format
    if fmt == ExportFormat.CSV:
        with temp.open("wb") as handle:
            header = True
            for df in parts:
                # In pieces: writing to an open file builds the whole text in memory first
                for piece in df.iter_slices(CSV_PIECE_ROWS):
                    piece.write_csv(handle, include_header=header)
                    header = False
                del df  # don't hold this part while the next is built
        return
    if fmt == ExportFormat.PARQUET:
        writer = None
        try:
            for df in parts:
                table = df.to_arrow()
                del df
                if writer is None:
                    writer = pq.ParquetWriter(temp, table.schema, compression="zstd")
                writer.write_table(_conform(table, writer.schema))
                del table
        finally:
            if writer is not None:
                writer.close()
        return

    def tables() -> Iterator[pa.Table]:
        for df in parts:
            gdf = build_spatial_geodataframe(
                df, routes_df, overlays=output.overlays, crs=output.crs
            )
            del df
            if fmt == ExportFormat.GEOPARQUET:
                # The table GeoDataFrame.to_parquet writes, with its GeoParquet metadata
                table = _geopandas_to_arrow(gdf)
            else:
                table = pa.table(gdf.to_arrow(index=False, geometry_encoding="WKB"))
            del gdf
            yield table
            del table

    if fmt == ExportFormat.GEOPARQUET:
        writer = None
        try:
            for table in tables():
                if writer is None:
                    writer = pq.ParquetWriter(temp, _without_bbox(table.schema))
                writer.write_table(_conform(table, writer.schema))
                del table
        finally:
            if writer is not None:
                writer.close()
        return

    # GDAL reads the parts as an Arrow stream; an error raised while building a part
    # reaches us as GDAL's "Error while accessing batch from stream", so keep the
    # original and raise that instead.
    failure: list[BaseException] = []

    def batches(tables_: Iterator[pa.Table], schema: pa.Schema) -> Iterator[pa.RecordBatch]:
        try:
            for table in tables_:
                batches_ = _conform(table, schema).to_batches()
                del table
                while batches_:
                    yield batches_.pop(0)
        except BaseException as exc:
            failure.append(exc)
            raise

    stream = tables()
    held = [next(stream)]  # popped when read, so part 1 isn't kept for the whole write
    schema = held[0].schema

    def all_tables() -> Iterator[pa.Table]:
        yield held.pop()
        yield from stream

    reader = pa.RecordBatchReader.from_batches(schema, batches(all_tables(), schema))
    crs = json.loads(schema.field("geometry").metadata[b"ARROW:extension:metadata"])
    try:
        pyogrio.write_arrow(
            reader,
            temp,
            driver=VECTOR_DRIVERS[fmt],
            layer=output.layer_name if fmt == ExportFormat.GPKG else None,
            geometry_name="geometry",
            geometry_type="Point",
            crs=json.dumps(crs.get("crs")) if crs.get("crs") is not None else None,
        )
    except Exception:
        if failure:
            raise failure[0] from None
        raise


def _conform(table: pa.Table, schema: pa.Schema) -> pa.Table:
    """``table`` with ``schema``'s types; no copy when they already match."""
    return table if table.schema.equals(schema) else table.cast(schema)


def _without_bbox(schema: pa.Schema) -> pa.Schema:
    """GeoParquet metadata of the first part, minus its bounding box (optional in the
    spec), which would describe only that part."""
    geo = json.loads(schema.metadata[b"geo"])
    for column in geo.get("columns", {}).values():
        column.pop("bbox", None)
    return schema.with_metadata({**schema.metadata, b"geo": json.dumps(geo).encode()})
