"""End-to-end BBS pipeline: sources -> engine -> one output file (+ manifest)."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl

import bbs_pipeline
from bbs_pipeline.config import RunProfile
from bbs_pipeline.contracts import (
    ExportFormat,
    OutputContract,
    PipelineConfigBundle,
    PipelineExecutionResult,
)
from bbs_pipeline.engine import EcologicalEngineResult, run_ecological_engine
from bbs_pipeline.guilds import GuildTable, read_guild_csv, resolve_guilds
from bbs_pipeline.shape import align_wide, to_wide
from bbs_pipeline.sources.loader import SourceResult, load_sources
from bbs_pipeline.spatial.exporter import write_output, write_output_parts
from bbs_pipeline.stages.common import normalize_canonical_keys
from bbs_pipeline.taxonomy import with_species_names
from bbs_pipeline.usage import EXPORT_TABLE_COPIES


def _git_sha() -> str | None:
    """Commit of the installed package source, or None when it is not a git checkout."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(bbs_pipeline.__file__).parent,
            capture_output=True,
            text=True,
            check=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip()


def _write_manifest(
    output_path: Path,
    result: PipelineExecutionResult,
    sources: SourceResult,
    profile: RunProfile | None,
    shape: str,
) -> Path:
    manifest: dict[str, Any] = {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "output": {
            "path": str(output_path),
            "rows": result.output_rows,
            "shape": shape,
            "columns": result.output_columns,
        },
        "package": {
            "name": "bbs-pipeline",
            "version": bbs_pipeline.__version__,
            "git_sha": _git_sha(),
        },
        "release": sources.manifest.get("release"),
        "cache": {"dir": str(sources.cache_dir), "built_at": sources.manifest.get("built_at")},
        "stage_counts": result.funnel_metrics.model_dump(mode="json"),
        "parts": result.output_parts,
        "guilds": result.guild_report,
        "profile": profile.model_dump(mode="json") if profile is not None else None,
    }
    manifest_path = output_path.with_name(output_path.name + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path


def _load_guilds(bundle: PipelineConfigBundle, sources: SourceResult) -> GuildTable | None:
    """Read and resolve the guild file against the release's species list."""
    settings = bundle.guilds
    if settings.file is None:
        return None
    species = normalize_canonical_keys(sources.tables["species"]).collect()
    guilds = resolve_guilds(
        read_guild_csv(Path(settings.file)), with_species_names(species), Path(settings.file)
    )
    if guilds.unmatched_rows and settings.unmatched == "error":
        listed = "\n  ".join(str(r) for r in guilds.unmatched_rows)
        raise ValueError(
            f"{len(guilds.unmatched_rows)} guild row(s) match no BBS species "
            f"(guilds.unmatched = 'error'):\n  {listed}"
        )
    return guilds


def run_bbs_pipeline(
    bundle: PipelineConfigBundle,
    *,
    export: bool = True,
    profile: RunProfile | None = None,
    progress: Callable[[str], None] | None = None,
) -> PipelineExecutionResult:
    """Load sources, run the engine, and (unless ``export`` is False) write the output.

    With ``export=False`` this is an inspection: stage counts and the exact output
    columns, and no files written. A build too big for one pass is built and written in
    parts (docs/instructions/CHUNKED_BUILDS_PLAN.md); ``progress`` gets one line per part.
    """
    sources = load_sources(bundle.protocol)
    guilds = _load_guilds(bundle, sources)
    output = bundle.output

    engine_result = run_ecological_engine(
        tables=sources.tables,
        species=bundle.species,
        protocol=bundle.protocol,
        data_source=sources.source,
        guilds=guilds,
        guild_filters=bundle.guilds.filters,
        # Inspect sizes the build as the Run would, so both agree on the parts
        export_copies=EXPORT_TABLE_COPIES if output.is_vector else 0.0,
        allow_parts=output.format != ExportFormat.GEOJSON,
        part_rows=output.part_rows,
    )
    guild_report = None
    if guilds is not None:
        guild_report = {
            **guilds.report(),
            "filters": bundle.guilds.filters,
            "species_without_guild": engine_result.species_without_guild,
        }
    routes_lf = (
        normalize_canonical_keys(sources.tables["routes"]) if "routes" in sources.tables else None
    )
    if engine_result.parts is not None:
        return _run_in_parts(
            engine_result, bundle, sources, profile, guild_report, routes_lf, export, progress
        )

    observations = engine_result.observations_df
    assert observations is not None  # one pass: the engine returned the whole table
    if output.shape == "wide":
        observations = to_wide(observations, output.wide_value, index=engine_result.wide_index)
    result = PipelineExecutionResult(
        funnel_metrics=engine_result.funnel_metrics,
        output_columns=_output_columns(observations.columns, output),
        output_rows=observations.height,
        active_joins=engine_result.active_joins,
        preview_records=observations.head(50).to_dicts(),
        guild_report=guild_report,
    )
    if not export:
        return result

    output_path = write_output(observations, routes_lf, output)
    exported = [output_path]
    if output.manifest:
        exported.append(_write_manifest(output_path, result, sources, profile, output.shape))
    return result.model_copy(update={"exported_files": exported})


def _output_columns(columns: list[str], output: OutputContract) -> list[str]:
    if output.is_vector:
        return [*columns, *(f"overlay_{name}" for name in output.overlays), "geometry"]
    return list(columns)


def _run_in_parts(
    engine_result: EcologicalEngineResult,
    bundle: PipelineConfigBundle,
    sources: SourceResult,
    profile: RunProfile | None,
    guild_report: dict[str, Any] | None,
    routes_lf: pl.LazyFrame | None,
    export: bool,
    progress: Callable[[str], None] | None,
) -> PipelineExecutionResult:
    """Build (and write) the output one part at a time; same result as one pass."""
    parts = engine_result.parts
    assert parts is not None
    output = bundle.output
    wide = output.shape == "wide"
    years = parts.matrix_df["Year"].unique().sort().to_list()
    if wide:
        index = [c for c in dict.fromkeys(engine_result.wide_index) if c in parts.schema]
        columns = [*index, *(f"{output.wide_value}_{y}" for y in years)]
        rows = parts.matrix_df.select("route_id", "AOU").n_unique()
    else:
        columns = list(parts.schema.names())
        rows = engine_result.funnel_metrics.final_output_rows

    def frame(i: int) -> pl.DataFrame:
        first, last = parts.routes(i)
        if progress is not None:
            progress(f"part {i + 1} of {len(parts)} (routes {first}–{last})")
        df = parts.frame(i)
        if wide:
            dtype = parts.schema[output.wide_value]
            df = align_wide(
                to_wide(df, output.wide_value, index=engine_result.wide_index),
                output.wide_value,
                engine_result.wide_index,
                years,
                dtype,
            )
        return df

    preview: list[dict[str, Any]] = []

    def frames() -> Iterator[pl.DataFrame]:
        for i in range(len(parts)):
            df = frame(i)
            if i == 0:
                preview.extend(df.head(50).to_dicts())
            yield df
            del df  # don't hold this part while the next is built

    result = PipelineExecutionResult(
        funnel_metrics=engine_result.funnel_metrics,
        output_columns=_output_columns(columns, output),
        output_rows=rows,
        active_joins=engine_result.active_joins,
        guild_report=guild_report,
        output_parts=len(parts),
    )
    if not export:
        return result.model_copy(update={"preview_records": frame(0).head(50).to_dicts()})

    output_path = write_output_parts(frames(), routes_lf, output)
    result = result.model_copy(update={"preview_records": preview})
    exported = [output_path]
    if output.manifest:
        exported.append(_write_manifest(output_path, result, sources, profile, output.shape))
    return result.model_copy(update={"exported_files": exported})


def run_profile(
    profile: RunProfile,
    *,
    export: bool = True,
    progress: Callable[[str], None] | None = None,
) -> PipelineExecutionResult:
    """Run (or inspect) a validated run profile."""
    return run_bbs_pipeline(profile.to_bundle(), export=export, profile=profile, progress=progress)
