"""Streamlit editor for BBS run profiles (TOML): open, edit, inspect, save, and run.

    uv run streamlit run ui/app.py                       # open profiles from the header
    BBS_PROFILE=project.toml uv run streamlit run ui/app.py

Two pages: Build (the dataset settings, inspect and run) and Settings (the release,
folders, and download settings: the profile's [source] section, set about once a year).
The header on both pages shows the open profile, Save, and a Profile menu (open, new,
example, save as, TOML). Everything the CLI does is available here. Edits go into a
draft until a save. Pick lists come from the release cache; without a fetched release,
list fields fall back to text boxes. Layout plan: docs/instructions/UI_REDESIGN_PLAN.md.
"""

from __future__ import annotations

import json
import os
import tomllib
import traceback
import uuid
import zipfile  # for BadZipFile from uploads
from datetime import datetime
from pathlib import Path
from typing import Any

import geopandas as gpd
import polars as pl
import pyogrio
import pyproj
import streamlit as st

from bbs_pipeline.cli import STAGE_LABELS
from bbs_pipeline.config import (
    OBSERVATION_SOURCES,
    SECTION_ORDER,
    STOP_LAYOUTS,
    ProfileError,
    RunProfile,
    dump_profile,
    is_manifest,
    load_profile,
    profile_from_data,
    save_profile,
)
from bbs_pipeline.contracts import JOIN_TABLES, latest_allowed_year
from bbs_pipeline.guild_builder import (
    SpeciesIndex,
    check_guild_rows,
    match_names,
    recorded_species,
)
from bbs_pipeline.guild_draft import (
    STARTER,
    add_species,
    apply_table_edits,
    blank_draft,
    clean_value,
    draft_from_csv,
    draft_table,
    has_row,
    remove_trait,
    rename_trait,
    would_overwrite,
    write_draft,
)
from bbs_pipeline.guilds import IDENTIFIER_COLUMNS
from bbs_pipeline.pipeline import run_profile
from bbs_pipeline.sources.cache import CACHE_MANIFEST
from bbs_pipeline.sources.loader import load_sources
from bbs_pipeline.sources.regions import resolve_states
from bbs_pipeline.sources.release import RELEASE_JSON, fetch_release
from bbs_pipeline.spatial.files import save_gis_upload
from bbs_pipeline.spatial.geometry import automatic_overlay_column
from bbs_pipeline.stages.runs import MultipleRunsError
from bbs_pipeline.usage import GB, MemoryEstimateError, measure, total_memory_bytes
from bbs_pipeline.values import ProfileValues, area_counts, area_options, collect_values

PROFILE_DIRS: tuple[str, ...] = (".", "examples", "profiles")
# BBS_UI_ERROR_LOG lets the test suite log elsewhere; its deliberate failures used to
# fill the real log with errors nobody hit (2 per test run).
ERROR_LOG = Path(os.environ.get("BBS_UI_ERROR_LOG") or Path("logs") / "ui_errors.log")


# --- helpers -------------------------------------------------------------------------


def _csv_list(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def _input_error(message: str) -> None:
    """Record an editor input problem; it blocks Save, Inspect, and Run until fixed."""
    st.session_state.setdefault("input_errors", []).append(message)


def _int_list(raw: str, label: str) -> list[int]:
    out: list[int] = []
    for part in _csv_list(raw):
        try:
            out.append(int(part))
        except ValueError:
            _input_error(f"{label}: '{part}' is not a whole number")
    return out


def _key_values(raw: str, label: str, split_values: bool) -> dict[str, Any]:
    """'name=value' lines -> {name: value}; ``split_values`` makes value a comma list."""
    out: dict[str, Any] = {}
    for number, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        name, sep, value = line.partition("=")
        if not sep or not name.strip() or not value.strip():
            _input_error(f"{label}, line {number}: expected name=value, got '{line.strip()}'")
            continue
        out[name.strip()] = _csv_list(value) if split_values else value.strip()
    return out


def _joined(values: list[Any]) -> str:
    return ", ".join(str(v) for v in values)


def _mtime(path: str | None) -> float:
    return Path(path).stat().st_mtime if path and Path(path).exists() else 0.0


@st.cache_data(show_spinner="Reading pick lists from the release...")
def _values(profile_json: str, _stamp: tuple) -> ProfileValues:
    """Pick lists for a profile; ``_stamp`` changes when the cache or guild file changes.

    Always offline: building pick lists never downloads; only "Fetch release" does.
    """
    profile = RunProfile.model_validate_json(profile_json)
    offline = profile.model_copy(
        update={"source": profile.source.model_copy(update={"offline": True})}
    )
    return collect_values(offline)


@st.cache_data(show_spinner="Inspecting...")
def _inspect(profile_json: str, _stamp: tuple) -> dict[str, Any]:
    return run_profile(RunProfile.model_validate_json(profile_json), export=False).model_dump(
        mode="json"
    )


def _pick_list_profile(p: dict[str, Any]) -> RunProfile:
    """The draft's pick-list inputs (release, observation source, guild file) as a profile.

    Built from those fields alone, so a draft that is briefly invalid elsewhere (say,
    1995 with the 50_stop source, mid-edit) keeps its pick lists instead of every
    picker falling back to a text box and losing its selection.
    """
    obs, g = p["observations"], p["guilds"]
    return profile_from_data(
        {
            "source": p["source"],
            "observations": {
                "source": obs["source"],
                "lump_subspecies": obs["lump_subspecies"],
            },
            "guilds": {"file": g["file"], "unmatched": g["unmatched"]},
        }
    )


# Widgets whose new value changes the pick lists, and where it goes in the draft
PICK_LIST_WIDGETS: dict[str, tuple[str, str]] = {
    "ui_guild_file": ("guilds", "file"),
    "ui_guild_unmatched": ("guilds", "unmatched"),
    "ui_lump": ("observations", "lump_subspecies"),
}


def _with_pending_edits(p: dict[str, Any]) -> dict[str, Any]:
    """The draft plus this rerun's new widget values that change the pick lists.

    Pick lists are built before the cards draw, so without this they lag one rerun
    behind: a new guild file's traits would only appear after the next click.
    """
    out = {
        section: dict(fields) if isinstance(fields, dict) else fields
        for section, fields in p.items()
    }
    for key, (section, field) in PICK_LIST_WIDGETS.items():
        if key in st.session_state:
            out[section][field] = st.session_state[key]
    return out


def _value_source(profile: RunProfile) -> tuple[str, tuple]:
    """Only the fields that change the pick lists, plus file stamps, as the cache key."""
    keyed = profile.model_copy(
        update={
            "routes": type(profile.routes)(),
            "runs": type(profile.runs)(),
            "species": type(profile.species)(),
            "joins": type(profile.joins)(),
            "output": type(profile.output)(),
        }
    )
    manifest = Path(profile.source.cache_dir) / CACHE_MANIFEST
    guild = str(profile.guilds.file) if profile.guilds.file else None
    return keyed.model_dump_json(), (_mtime(str(manifest)), _mtime(guild))


def _pick(
    label: str,
    options: list[Any] | None,
    current: list[Any],
    key: str,
    fmt: Any = str,
    as_int: bool = False,
    help: str | None = None,
    filter_mode: str = "fuzzy",
) -> list[Any]:
    """Multiselect over ``options``; a text box when no pick list is available."""
    if options is None:
        raw = st.text_input(f"{label} (comma-separated)", _joined(current), key=key, help=help)
        return _int_list(raw, label) if as_int else _csv_list(raw)
    missing = [c for c in current if c not in options]
    if missing:
        message = f"{label}: not in this release, dropped from the list: {missing}"
        _show("warning", message)
        _log_warning("Pick dropped", f"{message} (widget key {key})")
    # The browser sends a multiselect's picks back as their labels. When an earlier
    # choice relabels the options (lumping off: 05677 "Dark-eyed Junco" becomes
    # "(unid. race) Dark-eyed Junco"), the old label matches nothing and Streamlit
    # silently clears the pick (H7, 2026-11-09). So when the labels change, set the
    # picks again from the draft, by value.
    labels = [fmt(o) for o in options]
    labels_key = f"_pick_labels_{key}"
    if key in st.session_state and st.session_state.get(labels_key) not in (None, labels):
        st.session_state[key] = [c for c in current if c in options]
    st.session_state[labels_key] = labels
    return st.multiselect(
        label,
        options,
        [c for c in current if c in options],
        format_func=fmt,
        key=key,
        help=help,
        filter_mode=filter_mode,  # type: ignore[arg-type]
    )


# The activity log: everything that happens in the editor, one JSON line per event, so
# Kyle can say "something happened, check the log" and it can be reconstructed without
# screenshots (Kyle, 2026-11-09). The Error Log on Settings stays errors and warnings.
ACTIVITY_LOG = Path(os.environ.get("BBS_UI_ACTIVITY_LOG") or Path("logs") / "ui_activity.log")
ACTIVITY_MAX_BYTES = 5_000_000  # then the file moves to .1 and a new one starts


def _activity(kind: str, message: str, **extra: Any) -> None:
    """Append one event: kind is action, edit, error, warning, info, validation or result."""
    entry = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "session": st.session_state.setdefault("session_id", uuid.uuid4().hex[:8]),
        "page": st.session_state.get("page_name"),
        "profile": st.session_state.get("profile_path"),
        "kind": kind,
        "message": message,
        **extra,
    }
    try:
        _write_activity(entry)
    except OSError as exc:  # logging must never break the editor; say so on screen
        st.toast(f"Couldn't write the activity log: {exc}")


def _write_activity(entry: dict[str, Any], sync: bool = False) -> None:
    """Append one JSON line; sync=True forces it to disk (survives a VM crash)."""
    ACTIVITY_LOG.parent.mkdir(parents=True, exist_ok=True)
    if ACTIVITY_LOG.is_file() and ACTIVITY_LOG.stat().st_size > ACTIVITY_MAX_BYTES:
        ACTIVITY_LOG.replace(ACTIVITY_LOG.with_suffix(".log.1"))
    with ACTIVITY_LOG.open("a", encoding="utf-8") as log:
        log.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")
        if sync:
            log.flush()
            os.fsync(log.fileno())


def _memory_sampler(action: str) -> Any:
    """on_sample for usage.measure: log memory while a build runs, from its thread.

    The sampler thread has no Streamlit context, so the session fields are read now.
    """
    base = {
        "session": st.session_state.setdefault("session_id", uuid.uuid4().hex[:8]),
        "page": st.session_state.get("page_name"),
        "profile": st.session_state.get("profile_path"),
        "kind": "progress",
    }

    def _sample(elapsed_s: float, rss: int) -> None:
        entry = {
            "time": datetime.now().isoformat(timespec="seconds"),
            **base,
            "message": f"{action} running: {elapsed_s:.0f} s, memory {rss / GB:.1f} GB "
            f"of {total_memory_bytes() / GB:.0f} GB",
        }
        _write_activity(entry, sync=True)

    return _sample


def _draft_toml() -> str:
    """The draft as profile TOML, for action entries (exactly what would be run)."""
    try:
        return dump_profile(profile_from_data(_draft(), origin="from the editor"))
    except ProfileError as exc:
        return f"# draft is not a valid profile: {exc}\n{json.dumps(_draft(), default=str)}"


def _action(name: str, **extra: Any) -> None:
    """Log a button press with the full profile at that moment."""
    _activity("action", name, profile_toml=_draft_toml(), **extra)


def _show_in(where: Any, kind: str, body: Any, **kwargs: Any) -> None:
    """Show an error / warning / info box and log it when it appears.

    A box redrawn on every rerun is logged once per appearance: when it shows and
    wasn't on screen in the previous rerun.
    """
    getattr(where, kind)(body, **kwargs)
    text = f"{kwargs.get('title', '')}: {body}" if kwargs.get("title") else str(body)
    st.session_state.setdefault("shown_now", set()).add((kind, text))
    if (kind, text) not in st.session_state.get("shown_before", set()):
        _activity(kind, text)


def _show(kind: str, body: Any, **kwargs: Any) -> None:
    _show_in(st, kind, body, **kwargs)


def _log_draft_edits() -> None:
    """Log what changed in the draft since the last rerun, as field: old -> new."""
    now = json.loads(json.dumps(_draft(), default=str))
    before = st.session_state.get("logged_draft")
    st.session_state["logged_draft"] = now
    if before is None or before == now:
        return
    changes = {}
    for section in sorted(set(before) | set(now)):
        old, new = before.get(section, {}), now.get(section, {})
        if not isinstance(old, dict) or not isinstance(new, dict):
            if old != new:
                changes[section] = {"from": old, "to": new}
            continue
        for field in sorted(set(old) | set(new)):
            if old.get(field) != new.get(field):
                changes[f"{section}.{field}"] = {"from": old.get(field), "to": new.get(field)}
    if changes:
        _activity("edit", ", ".join(changes), changes=changes)


def _log_warning(action: str, message: str) -> None:
    """Log something unexpected the editor worked around (no crash, so no traceback).

    Once per distinct message per session, so reruns don't repeat it. Kyle,
    2026-11-09: a pick silently dropped as "not in this release" left no trace.
    """
    seen = st.session_state.setdefault("logged_warnings", set())
    if (action, message) in seen:
        return
    seen.add((action, message))
    _activity("warning", f"{action}: {message}")
    ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().isoformat(timespec="seconds")
    with ERROR_LOG.open("a", encoding="utf-8") as log:
        log.write(
            f"--- {stamp} Warning: {action} (profile: {st.session_state.get('profile_path')})\n"
        )
        log.write(f"{message}\n\n")


def _log_failure(action: str, exc: BaseException) -> None:
    """Append the full traceback to ERROR_LOG, so nothing has to be copied off the screen."""
    ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().isoformat(timespec="seconds")
    trace = "".join(traceback.format_exception(exc))
    _activity("error", f"{action} failed: {exc}", traceback=trace, profile_toml=_draft_toml())
    with ERROR_LOG.open("a", encoding="utf-8") as log:
        log.write(f"--- {stamp} {action} (profile: {st.session_state.get('profile_path')})\n")
        log.write(trace + "\n")


def _show_failure(action: str, exc: BaseException) -> None:
    """An error box with the message, the traceback on demand, and where it was logged."""
    _log_failure(action, exc)
    _show("error", f"{exc}\n\nFull details saved to `{ERROR_LOG}`.", title=f"{action} failed")
    with st.expander("Technical details"):
        st.code("".join(traceback.format_exception(exc)), language=None)


def _heading(text: str) -> str:
    """A page or section heading: muted gold via the theme's yellow (plan U17)."""
    return f":yellow[{text}]"


def _draft() -> dict[str, Any]:
    return st.session_state["draft"]


# --- GIS files -----------------------------------------------------------------------

GIS_EXTENSIONS = frozenset({".gpkg", ".shp", ".geojson", ".fgb", ".geoparquet"})
UPLOAD_TYPES = ["gpkg", "geojson", "fgb", "geoparquet", "zip"]  # zip = zipped shapefile
GIS_UPLOAD_DIR = Path("data") / "gis"  # data/ is git-ignored
# Not searched for GIS files: tooling, caches, the raw release, outputs, test fixtures
SKIP_DIRS = frozenset(
    {".git", ".venv", "__pycache__", "node_modules", ".claude", ".agents", "output", "tests"}
)
SKIP_PATHS = frozenset({Path("data") / "raw", Path("data") / "sanitized_cache"})
MAX_GIS_FILES = 300
TYPE_A_PATH = "Type a path…"


def _gis_files() -> list[str]:
    """GIS files under the project, for pick lists (at most MAX_GIS_FILES)."""
    found: list[str] = []
    for root, dirs, files in os.walk("."):
        here = Path(root)
        dirs[:] = sorted(
            d for d in dirs if d not in SKIP_DIRS and (here / d).relative_to(".") not in SKIP_PATHS
        )
        for name in sorted(files):
            if Path(name).suffix.lower() in GIS_EXTENSIONS:
                found.append(str((here / name).relative_to(".")))
                if len(found) >= MAX_GIS_FILES:
                    return found
    return found


@st.cache_data(show_spinner=False, max_entries=64)
def _gis_columns(path: str, _mtime: float) -> tuple[list[str], int]:
    """(attribute columns, feature count) of a GIS file, without reading its geometry."""
    if Path(path).suffix.lower() == ".geoparquet":
        gdf = gpd.read_parquet(path)
        return [c for c in gdf.columns if c != gdf.geometry.name], len(gdf)
    info = pyogrio.read_info(path)
    return [str(f) for f in info["fields"]], int(info["features"])


@st.cache_data(show_spinner=False, max_entries=64)
def _gis_sample(path: str, column: str, _mtime: float) -> list[str]:
    """A few distinct values of ``column``, to show what the labels will look like."""
    if Path(path).suffix.lower() == ".geoparquet":
        values = gpd.read_parquet(path, columns=[column])[column]
    else:
        values = pyogrio.read_dataframe(path, columns=[column], read_geometry=False)[column]
    return [str(v) for v in values.dropna().unique()[:5]]


def _uploaded(key: str) -> None:
    """on_change for a GIS upload: save it and select it in the matching file list."""
    uploaded = st.session_state.get(f"{key}_upload")
    if uploaded is None:
        return
    try:
        saved = save_gis_upload(uploaded.name, uploaded.getvalue(), GIS_UPLOAD_DIR)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        st.session_state[f"{key}_upload_error"] = str(exc)
        _log_failure("Upload", exc)
        return
    st.session_state.pop(f"{key}_upload_error", None)
    st.session_state[key] = str(saved)


def _gis_file_picker(label: str, current: str, key: str, help: str) -> str:
    """Pick a GIS file found in the project, upload one, or type a path ('' = none)."""
    found = _gis_files()
    options = ["", *found]
    if current and current not in options:
        options.append(current)  # keep a saved path that is outside the searched folders
    if st.session_state.get(key) not in (*options, TYPE_A_PATH, None):
        options.append(st.session_state[key])  # just uploaded
    options.append(TYPE_A_PATH)
    choice = st.selectbox(
        label,
        options,
        options.index(current) if current in options else 0,
        format_func=lambda o: "(none)" if o == "" else o,
        key=key,
        help=help,
    )
    if choice == TYPE_A_PATH:
        choice = st.text_input("File path", current, key=f"{key}_typed").strip()
    with st.popover("Upload a file", icon=":material/upload:"):
        st.file_uploader(
            f"GeoPackage, GeoJSON, FlatGeobuf, GeoParquet, or a zipped shapefile. Saved "
            f"to `{GIS_UPLOAD_DIR}/` (not committed).",
            type=UPLOAD_TYPES,
            key=f"{key}_upload",
            on_change=_uploaded,
            args=(key,),
        )
    if f"{key}_upload_error" in st.session_state:
        _show("error", st.session_state[f"{key}_upload_error"], title="Upload failed")
    if choice and not Path(choice).exists():
        _show("warning", f"`{choice}` doesn't exist.")
    return choice


def _overlay_card(row: int, name: str, spec: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
    """One overlay: name, file, label column. Returns (name, spec, remove clicked)."""
    with st.container(border=True):
        c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
        name = c1.text_input(
            "Name",
            name,
            key=f"ui_ov_{row}_name",
            help="The output column is overlay_<name>, e.g. overlay_basin.",
        ).strip()
        remove = c2.button("Remove", key=f"btn_ov_{row}_remove", icon=":material/delete:")
        file = _gis_file_picker(
            "Polygon file",
            str(spec.get("file") or ""),
            f"ui_ov_{row}_file",
            "Each route is tagged with the polygon its start point falls in.",
        )
        column = spec.get("column")
        if file and Path(file).exists():
            try:
                columns, features = _gis_columns(file, Path(file).stat().st_mtime)
            except (OSError, ValueError, pyogrio.errors.DataSourceError) as exc:
                _show("error", f"Can't read `{file}`: {exc}")
                return name, {"file": file, "column": column}, remove
            auto = automatic_overlay_column(columns)
            options = [None, *columns]
            column = st.selectbox(
                "Label column",
                options,
                options.index(column) if column in options else 0,
                format_func=lambda c: f"Automatic ({auto or 'row number'})" if c is None else c,
                key=f"ui_ov_{row}_column",
                help="Which of the polygon's attributes goes in the output column.",
            )
            shown = column or auto
            if shown:
                sample = _gis_sample(file, shown, Path(file).stat().st_mtime)
                st.caption(f"{features} polygons. `{shown}` values: {', '.join(sample)}…")
        return name, {"file": file, "column": column}, remove


def _overlays_editor(out: dict[str, Any]) -> None:
    """Overlay cards plus Add; rows have stable ids so removing one keeps the others."""
    if "ui_overlay_rows" not in st.session_state:
        items = list(out["overlays"].items())
        st.session_state["ui_overlay_rows"] = list(range(len(items)))
        st.session_state["ui_overlay_init"] = dict(enumerate(items))
    rows: list[int] = st.session_state["ui_overlay_rows"]
    init: dict[int, tuple[str, dict[str, Any]]] = st.session_state["ui_overlay_init"]

    st.markdown("**Tag routes with polygon layers (overlays)**")
    st.caption(
        "Each overlay adds a column overlay_<name> holding the polygon each route's start "
        "point falls in, e.g. its river basin or county."
    )
    overlays: dict[str, dict[str, Any]] = {}
    for row in list(rows):
        name, spec = init.get(row, ("", {}))
        name, spec, remove = _overlay_card(row, name, spec)
        if remove:
            rows.remove(row)
            st.rerun()
        if not name:
            _input_error("Overlays: every overlay needs a name")
        elif name in overlays:
            _input_error(f"Overlays: the name '{name}' is used twice")
        elif not spec["file"]:
            _input_error(f"Overlays: '{name}' needs a polygon file")
        else:
            overlays[name] = spec if spec["column"] else {"file": spec["file"]}
    if st.button("Add overlay", key="btn_ov_add", icon=":material/add:"):
        new = max(rows, default=-1) + 1
        rows.append(new)
        init[new] = (f"overlay{len(rows)}", {})
        st.rerun()
    out["overlays"] = overlays


# --- pages and tabs ----------------------------------------------------------------------------


def _release_status(p: dict[str, Any]) -> tuple[bool, str]:
    """(fetched, one-line status) for the release named in the draft."""
    src = p["source"]
    fetched = (Path(src["raw_dir"]) / RELEASE_JSON).exists()
    manifest = Path(src["cache_dir"]) / CACHE_MANIFEST
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        title = data.get("release", {}).get("title") or src["release"]
        return fetched, f"{title} · cache built {data.get('built_at')}"
    if fetched:
        return True, f"{src['release']} · fetched, cache builds on the first run"
    return False, f"{src['release']} · not fetched yet"


def _settings_page_body(p: dict[str, Any]) -> None:
    """The profile's [source] section and machine-level lists: set about once a year."""
    src = p["source"]
    st.caption(
        "Set about once a year. Release, folders and download settings are saved in the "
        "open profile's [source] section; saved projections and the error log are shared "
        "by every profile."
    )
    release, folders, downloads, projections = st.columns(4, border=True)
    with release:
        _release_card(src, p)
    with folders:
        _folders_card(src)
    with downloads:
        _downloads_card(src)
    with projections:
        _projections_manager()
    with st.container(border=True):
        _log_viewer()


def _release_card(src: dict[str, Any], p: dict[str, Any]) -> None:
    st.subheader(_heading("BBS Release"))
    fetched, status = _release_status(p)
    (st.success if fetched else st.info)(status)
    src["release"] = st.text_input(
        "Release DOI or ScienceBase item id",
        src["release"],
        key="ui_release",
        help="The USGS BBS dataset release, e.g. 10.5066/P144YU3S (the 1966–2025 release).",
    )
    raw_dir = Path(src["raw_dir"])
    if not (raw_dir / RELEASE_JSON).exists():
        st.caption(f"No {RELEASE_JSON} in {raw_dir}: fetch the release to get pick lists.")
        if st.button("Fetch release", key="btn_fetch", type="primary"):
            _action("Fetch release", release=src["release"], dest=str(raw_dir))
            try:
                with st.spinner("Downloading from ScienceBase..."):
                    info = fetch_release(
                        src["release"],
                        raw_dir,
                        timeout=float(src.get("http_timeout_seconds", 30.0)),
                        retries=int(src.get("http_retries", 3)),
                        backoff=float(src.get("http_backoff_seconds", 1.0)),
                    )
            except Exception as exc:  # shown and logged, not swallowed
                _show_failure("Fetch release", exc)
            else:
                st.success(f"Fetched {info.title}")
                st.rerun()
    src["rebuild_cache"] = st.checkbox(
        "Rebuild cache on next run",
        src["rebuild_cache"],
        key="ui_rebuild_cache",
        help="Rebuild the cache from the release files, e.g. after replacing them.",
    )


def _folders_card(src: dict[str, Any]) -> None:
    st.subheader(_heading("Data Folders"))
    src["raw_dir"] = st.text_input(
        "Release directory",
        src["raw_dir"],
        key="ui_raw_dir",
        help="Folder holding the downloaded release files (Routes.csv, zips, metadata XML).",
    )
    src["cache_dir"] = st.text_input(
        "Cache directory",
        src["cache_dir"],
        key="ui_cache_dir",
        help="Where the cleaned, typed copy of the release is kept so runs start fast.",
    )


def _downloads_card(src: dict[str, Any]) -> None:
    st.subheader(_heading("Download Settings"))
    src["offline"] = st.checkbox(
        "Offline (never download)",
        src["offline"],
        key="ui_offline",
        help="Use only files already on disk; fail instead of reaching ScienceBase.",
    )
    src["http_timeout_seconds"] = float(
        st.number_input(
            "HTTP timeout (seconds)",
            min_value=1.0,
            value=float(src["http_timeout_seconds"]),
            key="ui_http_timeout",
            width=140,
        )
    )
    with st.container(horizontal=True):
        src["http_retries"] = int(
            st.number_input(
                "Retries", 0, 10, int(src["http_retries"]), key="ui_http_retries", width=110
            )
        )
        src["http_backoff_seconds"] = float(
            st.number_input(
                "Backoff (s)",
                min_value=0.0,
                value=float(src["http_backoff_seconds"]),
                key="ui_http_backoff",
                width=110,
                help="Wait before a retry; doubles each retry.",
            )
        )


def _narrow(label: str, current: list[Any], options: list[Any], key: str, why: str) -> list[Any]:
    """Drop selections an earlier choice ruled out, and say which and why (no red error)."""
    keep = [c for c in current if c in options]
    dropped = [c for c in current if c not in options]
    if dropped:
        if key in st.session_state:
            st.session_state[key] = keep
        _show(
            "info",
            f"{label} removed: {', '.join(str(d) for d in dropped)} ({why}).",
            icon=":material/filter_alt:",
        )
    return keep


def _area_choices(rt: dict[str, Any], names: dict[int, Any], regions: Any) -> dict[str, list[Any]]:
    """Current area picks: this rerun's widget values where set, else the draft's."""
    try:
        states = resolve_states(rt["states"], regions) if rt["states"] else []
    except ValueError as exc:
        _show("warning", str(exc))
        states = []
    chosen = {
        "StateNum": st.session_state.get("ui_states", states),
        "BCR": st.session_state.get("ui_bcrs", rt["bcrs"]),
        "Stratum": st.session_state.get("ui_strata", rt["strata"]),
        "route_id": st.session_state.get("ui_route_ids", rt["route_ids"]),
    }
    # Safety net: a widget can hand back its label ("NC · North Carolina") instead of
    # the code if a label ever changes between reruns; map it back rather than letting
    # it read as a pick that matches no route.
    by_label = {f"{s['abbreviation'] or c} · {s['StateName']}": c for c, s in names.items()}
    fixed = [
        by_label.get(c.split(" (")[0], c) if isinstance(c, str) else c for c in chosen["StateNum"]
    ]
    if fixed != chosen["StateNum"]:
        _log_warning(
            "State picks came back as labels",
            f"widget returned {chosen['StateNum']}; mapped to StateNum {fixed}",
        )
        if "ui_states" in st.session_state:
            st.session_state["ui_states"] = fixed  # before the widget draws
    chosen["StateNum"] = fixed
    return chosen


AREA_WIDGETS = {
    "ui_states": "states",
    "ui_bcrs": "bcrs",
    "ui_strata": "strata",
    "ui_route_ids": "route_ids",
}


def _clear_area() -> None:
    """on_click: drop every Study Area pick (states, BCRs, strata, routes, boundary)."""
    rt = _draft()["routes"]
    _activity(
        "action", "Clear area", before={f: rt[f] for f in (*AREA_WIDGETS.values(), "boundary")}
    )
    for key, field in AREA_WIDGETS.items():
        rt[field] = []
        st.session_state[key] = []
    rt["boundary"] = None
    st.session_state["ui_boundary"] = ""


def _study_area_card(p: dict[str, Any], v: ProfileValues | None) -> None:
    """Where: states, BCRs and a boundary; strata and single routes under More."""
    rt = p["routes"]
    st.subheader(_heading("Study Area"))
    st.caption(
        "Each list offers only what fits the other picks, so every combination matches "
        "routes. Empty keeps every route."
    )
    picked = any(rt[f] for f in AREA_WIDGETS.values()) or bool(rt["boundary"])
    st.button(
        "Clear area",
        key="btn_clear_area",
        icon=":material/filter_alt_off:",
        on_click=_clear_area,
        disabled=not picked,
        help="Remove every Study Area pick (states, BCRs, strata, routes, boundary) to start over.",
    )
    if v is None:  # no release: plain text boxes, nothing to cross-check
        rt["states"] = _pick(
            "States / provinces",
            None,
            rt["states"],
            "ui_states",
            help="Names, postal abbreviations, or StateNum codes. Empty = all.",
        )
        rt["bcrs"] = _pick(
            "Bird Conservation Regions (BCRs)", None, rt["bcrs"], "ui_bcrs", as_int=True
        )
        rt["boundary"] = _gis_file_picker(
            "Boundary polygon file (start point inside)",
            rt["boundary"] or "",
            "ui_boundary",
            "Optional. Keeps only routes whose start point falls inside the polygon(s).",
        )
        with st.expander("More: strata and individual routes", key="ui_more_area"):
            rt["strata"] = _pick(
                "BBS physiographic strata", None, rt["strata"], "ui_strata", as_int=True
            )
            rt["route_ids"] = _pick("Route ids", None, rt["route_ids"], "ui_route_ids")
        return

    names = {s["StateNum"]: s for s in v.states}
    regions = pl.DataFrame(
        {"StateNum": list(names), "StateName": [s["StateName"] for s in v.states]}
    )
    chosen = _area_choices(rt, names, regions)
    # A saved profile can hold an impossible mix (NC + BCR 1). Keep the states and drop
    # whatever no longer fits, in order BCR, stratum, route, saying which and why.
    for field, label, key in (
        ("BCR", "BCRs", "ui_bcrs"),
        ("Stratum", "Strata", "ui_strata"),
        ("route_id", "Routes", "ui_route_ids"),
    ):
        options = area_options(v.routes, chosen)[field]
        chosen[field] = _narrow(
            label, chosen[field], options, key, "no routes match the other picks"
        )
    options = area_options(v.routes, chosen)
    counts = area_counts(v.routes, chosen)
    # Labels must never change with the other picks: the browser matches a selection
    # by its label text, so a label carrying a live route count ("NC (113 routes)")
    # lost the pick as soon as a BCR changed the count (Kyle, 2026-11-09). Counts go
    # in captions instead.

    # Only states with routes (some regions have none); a saved pick always stays listed
    state_options = sorted(
        {*options["StateNum"], *chosen["StateNum"]} & set(names), key=list(names).index
    )
    route_info = {r["route_id"]: r for r in v.routes}

    codes = _pick(
        "States / provinces",
        state_options,
        chosen["StateNum"],
        "ui_states",
        lambda c: f"{names[c]['abbreviation'] or c} · {names[c]['StateName']}",
        help="Type the postal abbreviation (NC, VA, ON). Only states with routes that "
        "fit the other picks are offered. Empty = all.",
        filter_mode="prefix",  # "nc" finds only NC, not every name with n...c in it
    )
    rt["states"] = [names[c]["abbreviation"] or c for c in codes]
    rt["bcrs"] = _pick(
        "Bird Conservation Regions (BCRs)",
        options["BCR"],
        chosen["BCR"],
        "ui_bcrs",
        lambda c: v.label("BCR", c),
        help="NABCI ecological regions with similar bird communities and habitats. Only "
        "BCRs with routes that fit the other picks are offered. Empty = all.",
    )
    matching = sum(
        1 for r in v.routes if all(not chosen[f] or r.get(f) in chosen[f] for f in chosen)
    )
    st.caption(f"{matching:,} route{'s' if matching != 1 else ''} match these picks.")
    rt["boundary"] = _gis_file_picker(
        "Boundary polygon file (start point inside)",
        rt["boundary"] or "",
        "ui_boundary",
        "Optional. Keeps only routes whose start point falls inside the polygon(s).",
    )
    with st.expander("More: strata and individual routes", key="ui_more_area"):
        rt["strata"] = _pick(
            "BBS physiographic strata",
            options["Stratum"],
            chosen["Stratum"],
            "ui_strata",
            lambda c: v.label("Stratum", c),
            help="The BBS's own physiographic regions (older than BCRs). Only strata with "
            "routes that fit the other picks are offered. BCR and strata lines differ, so "
            "a few edge routes pair unlikely names (one Piedmont route, Elamsville VA, is "
            "in the Blue Ridge stratum); the route counts below show them. Empty = all.",
        )
        if chosen["StateNum"] or chosen["BCR"] or chosen["route_id"]:
            per = sorted(counts["Stratum"].items(), key=lambda kv: -kv[1])
            st.caption(
                "Routes per stratum with the other picks: "
                + "; ".join(f"{v.label('Stratum', c)}: {n}" for c, n in per)
            )
        rt["route_ids"] = _pick(
            "Route ids (only routes that fit the states, BCRs and strata)",
            options["route_id"],
            chosen["route_id"],
            "ui_route_ids",
            lambda r: f"{r} · {route_info[r]['RouteName']}",
            help="Pick individual routes. Picking routes also limits the other lists to "
            "theirs. Empty = every route that passes the filters above.",
        )


FIFTY_STOP_FIRST_YEAR = 1997
SOURCE_LABELS = {"10_stop": "10-stop (1966+)", "hybrid": "Hybrid", "50_stop": "50-stop (1997+)"}
LAYOUT_LABELS = {
    "route_total": "Route total",
    "ten_stop_bins": "10-stop bins",
    "stops": "All 50 stops",
}
# The radios list these in this order; they must name exactly the profile's choices
assert set(SOURCE_LABELS) == set(OBSERVATION_SOURCES)
assert set(LAYOUT_LABELS) == set(STOP_LAYOUTS)


def _switch_choice(section: dict[str, Any], field: str, key: str, value: Any) -> None:
    """Move a choice widget to a still-valid value when an earlier choice removed its option."""
    section[field] = value
    if key in st.session_state:
        st.session_state[key] = value


def _code_toggle(label: str, current: list[int], key: str, help: str) -> list[int]:
    """A 0/1 code filter as a toggle: on = [1] only, off = no filter.

    A profile holding another mix (e.g. [0], only non-standard runs) gets a multiselect
    instead, so opening it never rewrites the filter.
    """
    if sorted(current) not in ([], [1], [0, 1]):
        return st.multiselect(f"{label} (codes)", [0, 1], current, key=f"{key}_codes", help=help)
    on = st.toggle(label, current == [1], key=key, help=help)
    if on:
        return [1]
    return current if sorted(current) == [0, 1] else []  # [0, 1] also means no filter


def _no_one_year_rolling() -> None:
    """on_change: typing 1 becomes 2 before the rerun (0 = off, 2 or more = a mean)."""
    if st.session_state.get("ui_rolling") == 1:
        st.session_state["ui_rolling"] = 2
        st.session_state["rolling_note"] = True


def _survey_card(p: dict[str, Any], v: ProfileValues | None) -> None:
    """When and how counted: years, source, stop layout, run filters; the rest under More."""
    rn, obs = p["runs"], p["observations"]
    st.subheader(_heading("Survey Period & Protocol"))
    first, last = v.years if (v and v.years) else (1966, latest_allowed_year())
    years = (min(max(rn["start_year"], first), last), max(min(rn["end_year"], last), first))
    if years != (rn["start_year"], rn["end_year"]):
        _show(
            "info",
            f"Years set to {years[0]}–{years[1]}: this release covers {first}–{last}.",
            icon=":material/date_range:",
        )
        if "ui_years" in st.session_state:
            st.session_state["ui_years"] = years
    rn["start_year"], rn["end_year"] = st.slider(
        "Years",
        first,
        last,
        years,
        key="ui_years",
        help=f"Survey years to keep (inclusive). This release covers {first}–{last}.",
    )
    sources, layouts = list(SOURCE_LABELS), list(LAYOUT_LABELS)
    start_year = rn["start_year"]
    if start_year < FIFTY_STOP_FIRST_YEAR:  # 50-stop counts only exist from 1997
        sources.remove("50_stop")
        if obs["source"] == "50_stop":
            _switch_choice(obs, "source", "ui_obs_source", "10_stop")
            _show(
                "info",
                f"Source switched to 10-stop: the years start in {start_year}, and "
                f"50-stop data only exist from {FIFTY_STOP_FIRST_YEAR}.",
                icon=":material/sync_alt:",
            )
    obs["source"] = st.radio(
        "Source",
        sources,
        sources.index(obs["source"]),
        format_func=SOURCE_LABELS.get,
        horizontal=True,
        key="ui_obs_source",
        help="10-stop: 10-stop summaries, 1966 on (the widest coverage). Hybrid: both, "
        "harmonised to 10-stop bins. 50-stop: per-stop counts, 1997 on only; offered "
        "when the years start in 1997 or later.",
    )
    if obs["source"] != "50_stop":  # per-stop layout needs per-stop counts
        layouts.remove("stops")
        if obs["stops"] == "stops":
            _switch_choice(obs, "stops", "ui_stops", "ten_stop_bins")
            _show(
                "info",
                "Stop layout switched to 10-stop bins: all 50 stops need the 50-stop source.",
                icon=":material/sync_alt:",
            )
    obs["stops"] = st.radio(
        "Stop layout",
        layouts,
        layouts.index(obs["stops"]),
        format_func=LAYOUT_LABELS.get,
        horizontal=True,
        key="ui_stops",
        help="Route total: one count per run. 10-stop bins: five counts per run "
        "(stops 1–10, 11–20, ...). All 50 stops: needs the 50-stop source.",
    )
    rn["run_types"] = _code_toggle(
        "Standard runs only (RunType 1)",
        rn["run_types"],
        "ui_run_types",
        "Keep only runs that met all standard BBS criteria, as most trend analyses do. "
        "Off = every run.",
    )
    if rn["run_types"] != [1]:
        st.caption(
            ":orange[:material/warning:] With this off, about 100 route-years in the full "
            "release have a repeat or non-standard run besides the standard one; Inspect "
            "and Run stop if any fall in your selection."
        )
    rn["quality_current_ids"] = _code_toggle(
        "Passed quality check only (QualityCurrentID 1)",
        rn["quality_current_ids"],
        "ui_quality_ids",
        "Keep only runs that met the weather, time, date, and route-completion criteria. "
        "Off = every run.",
    )
    shown = st.session_state.get("ui_min_continuity", rn["min_continuity"])
    st.caption(f"Routes need a kept run in at least {shown:.0%} of years (change under More).")
    with st.expander(
        "More: continuity, observer first year, zero-fill, rolling mean", key="ui_more_survey"
    ):
        rn["min_continuity"] = st.slider(
            "Minimum continuity (share of non-cancelled years surveyed)",
            0.0,
            1.0,
            float(rn["min_continuity"]),
            0.05,
            key="ui_min_continuity",
            help="Drop routes with a surviving run in less than this share of the "
            "non-cancelled years in range. 0 = keep all; default 0.8 = at least 80%.",
        )
        rn["drop_observer_first_year"] = st.checkbox(
            "Drop each observer's first year on a route",
            rn["drop_observer_first_year"],
            key="ui_drop_first_year",
            help="Counts are lower in an observer's first year on a route (the start-up "
            "effect USGS trend analyses account for). Tick to leave those runs out, or "
            "keep them and join the observer table's is_first_year column to model it.",
        )
        obs["zero_fill"] = st.checkbox(
            "Zero-fill every species ever recorded on the route",
            obs["zero_fill"],
            key="ui_zero_fill",
            help="Add a 0 count for each species seen on the route in any year but not on "
            "this run. Needed for most abundance models.",
        )
        if not obs["zero_fill"] and obs["rolling_years"]:
            _switch_choice(obs, "rolling_years", "ui_rolling", 0)
            _show(
                "info",
                "Rolling mean turned off: it needs zero-fill, or the mean would cover only "
                "the years a species was seen.",
                icon=":material/sync_alt:",
            )
        one_year = obs["rolling_years"] == 1  # a saved 1; typing 1 is caught on_change
        if one_year:
            _switch_choice(obs, "rolling_years", "ui_rolling", 2)
        if st.session_state.pop("rolling_note", False) or one_year:
            _show(
                "info",
                "Rolling mean set to 2 years: 1 year is not a window.",
                icon=":material/sync_alt:",
            )
        obs["rolling_years"] = int(
            st.number_input(
                "Rolling mean over N calendar years (0 = off, 2 or more = on)",
                0,
                60,
                obs["rolling_years"],
                key="ui_rolling",
                on_change=_no_one_year_rolling,
                disabled=not obs["zero_fill"],
                help="Smooth each route's counts with a moving average over this many "
                "years. Needs zero-fill.",
            )
        )


def _species_card(p: dict[str, Any], v: ProfileValues | None) -> None:
    """Which birds: species and the guild file; names, taxonomy and guild options under More."""
    obs, sp, g = p["observations"], p["species"], p["guilds"]
    st.subheader(_heading("Species & Guilds"))
    st.caption("Empty keeps every species. Species lists combine with OR; guilds then narrow.")
    names = {s["AOU"]: s["English_Common_Name"] for s in v.species} if v else {}
    sp["aous"] = _pick(
        "Species (AOU)",
        list(names) if v else None,
        sp["aous"],
        "ui_aous",
        lambda a: f"{a} · {names[a]}",
    )
    g["file"] = st.text_input(
        "Guild file (CSV; see docs/guild_file.md)",
        g["file"] or "",
        key="ui_guild_file",
        help="Optional CSV that tags species with traits (habitat, diet, ...). Lets you "
        "filter by trait and adds the traits as output columns.",
    )
    traits = v.guild_traits if (v and g["file"]) else {}
    filters: dict[str, list[str]] = {}
    if g["file"]:
        st.caption("Guild filters: OR within a trait, AND across traits and with species.")
        for trait, values in traits.items():
            if not values:
                st.caption(f"`{trait}`: no values in the file yet")
                continue
            chosen = _pick(trait, values, g["filters"].get(trait, []), f"ui_guild_{trait}")
            if chosen:
                filters[trait] = chosen
    with st.expander(
        "More: common names, families, orders, subspecies, guild options", key="ui_more_species"
    ):
        sp["common_names"] = _pick(
            "Common names",
            sorted(set(names.values())) if v else None,
            sp["common_names"],
            "ui_common_names",
        )
        sp["families"] = _pick("Families", v.families if v else None, sp["families"], "ui_families")
        sp["orders"] = _pick("Orders", v.orders if v else None, sp["orders"], "ui_orders")
        obs["lump_subspecies"] = st.checkbox(
            "Count subspecies and forms under their species",
            obs["lump_subspecies"],
            key="ui_lump",
            help="E.g. fold Dark-eyed Junco forms into Dark-eyed Junco.",
        )
        units = ["report", "error"]
        g["unmatched"] = st.selectbox(
            "Guild rows that match no BBS species",
            units,
            units.index(g["unmatched"]),
            key="ui_guild_unmatched",
        )
        if g["file"]:
            other = {t: vals for t, vals in g["filters"].items() if t not in traits}
            filters.update(
                _key_values(
                    st.text_area(
                        "Other trait filters (trait=value1, value2 per line; for traits "
                        "without a pick list, such as free-text columns)",
                        "\n".join(f"{t}={_joined(vals)}" for t, vals in other.items()),
                        key="ui_guild_other_filters",
                    ),
                    "Other trait filters",
                    split_values=True,
                )
            )
    g["filters"] = filters if g["file"] else {}


JOIN_TABLE_HELP: dict[str, str] = {
    "routes": "Route details: name, start coordinates, stratum, BCR.",
    "weather": "Conditions on each run: temperature, wind, sky, times, RunType, "
    "QualityCurrentID, observer id.",
    "observer": "Observer id (ObsN) and is_first_year: the observer's first year on the route.",
    "vehicle": "Cars and noise counted during each run.",
    "species": "Taxonomy: common and scientific names, family, order.",
    "guilds": "Traits from your guild file.",
}
JOIN_MODES = ("None", "Some", "All")

# label, extension, what it is for
OUTPUT_FORMATS: tuple[tuple[str, str, str], ...] = (
    ("CSV", ".csv", "opens in Excel, R, or any spreadsheet"),
    ("Parquet", ".parquet", "compact and fast, for R or Python"),
    ("GeoPackage", ".gpkg", "GIS layer of route start points (ArcGIS, QGIS)"),
    (
        "GeoParquet",
        ".geoparquet",
        "Parquet with route start points; for ArcGIS Pro, rename to .parquet",
    ),
    ("FlatGeobuf", ".fgb", "fast GIS layer of route start points (QGIS; ArcGIS Pro can't read it)"),
    (
        "GeoJSON",
        ".geojson",
        "web-map layer of route start points (ArcGIS Pro: use JSON To Features)",
    ),
)
VECTOR_EXTENSIONS = frozenset({".gpkg", ".geoparquet", ".fgb", ".geojson"})

# Common output coordinate systems; anything else via "Other"
CRS_CHOICES: dict[str, str] = {
    "EPSG:4326": "Latitude/longitude, WGS 84 (GPS and web maps)",
    "EPSG:4269": "Latitude/longitude, NAD83 (what BBS route coordinates use)",
    "EPSG:5070": "Albers equal-area, lower 48 US (meters; for areas and distances)",
    "EPSG:32119": "North Carolina State Plane, NAD83 (meters)",
    "EPSG:3857": "Web Mercator (web tile maps; distorts area)",
}
OTHER_CRS = "Other (enter an EPSG code)"
# Projections added with "Add to my list"; shown in every profile after the built-ins
PROJECTIONS_FILE = Path("projections.toml")


JOIN_TABLE_TITLES: dict[str, str] = {
    "routes": "Routes",
    "weather": "Weather",
    "observer": "Observer",
    "vehicle": "Vehicle",
    "species": "Species",
    "guilds": "Guild Traits",
}


def _join_picker(p: dict[str, Any], table: str, options: list[str] | None) -> None:
    """None / Some / All for one table (stacked radios); "Some" opens a column picker."""
    current = p["joins"][table]
    mode_now = "All" if current == ["*"] else ("Some" if current else "None")
    with st.container(border=True, height="stretch"):
        mode = st.radio(
            JOIN_TABLE_TITLES.get(table, table),
            JOIN_MODES,
            JOIN_MODES.index(mode_now),
            key=f"ui_join_mode_{table}",
            help=JOIN_TABLE_HELP.get(table),
        )
        if mode == "All":
            p["joins"][table] = ["*"]
        elif mode == "Some":
            p["joins"][table] = _pick(
                f"{JOIN_TABLE_TITLES.get(table, table)} columns",
                options,
                [c for c in current if c != "*"],
                f"ui_join_{table}",
            )
        else:
            p["joins"][table] = []


def _output_path_picker(out: dict[str, Any]) -> str:
    """Folder + file name + format list; returns the chosen extension ('' if none)."""
    path = Path(out["path"])
    extensions = [ext for _, ext, _ in OUTPUT_FORMATS]
    suffix = path.suffix.lower()
    if suffix not in extensions:
        _show("warning", f"'{path.name}' has no supported format; choose one below.")
    c1, c2 = st.columns(2)  # folder and name side by side, format below (Kyle, 2026-11-09)
    folder = c1.text_input(
        "Folder", str(path.parent), key="ui_output_folder", help="Created if it doesn't exist."
    )
    stem = c2.text_input(
        "File name",
        path.stem if suffix in extensions else path.name,
        key="ui_output_name",
        help="Without the extension; the format adds it.",
    )
    labels = {ext: f"{name} ({ext}): {use}" for name, ext, use in OUTPUT_FORMATS}
    ext = st.selectbox(
        "Format",
        extensions,
        extensions.index(suffix) if suffix in extensions else None,
        format_func=labels.get,
        key="ui_output_format",
        help="GIS formats include each route's start point; CSV and Parquet are plain tables.",
    )
    if not stem.strip():
        _input_error("Output: enter a file name")
    if ext is None:
        _input_error("Output: choose a format")
        return ""
    out["path"] = str(Path(folder.strip() or ".") / f"{stem.strip()}{ext}")
    st.caption(f"Writes `{out['path']}`")
    return ext


def _saved_projections() -> dict[str, str]:
    """{code: label} from PROJECTIONS_FILE's [projections] table; {} when there is none."""
    if not PROJECTIONS_FILE.is_file():
        return {}
    try:
        data = tomllib.loads(PROJECTIONS_FILE.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        _show(
            "error",
            f"{PROJECTIONS_FILE} is not valid TOML, so saved projections are not shown: {exc}",
        )
        return {}
    table = data.get("projections", {})
    return {str(code): str(label) for code, label in table.items()}


def _write_projections(saved: dict[str, str]) -> None:
    lines = [
        '# Projections saved in the editor (Settings page, or "Add to my list").',
        "[projections]",
        *(f"{json.dumps(c)} = {json.dumps(text, ensure_ascii=False)}" for c, text in saved.items()),
    ]
    PROJECTIONS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _save_projection(code: str, label: str) -> None:
    _write_projections({**_saved_projections(), code: label})


def _epsg_code(raw: str) -> str:
    """'26917', 'epsg:26917' -> 'EPSG:26917'."""
    code = raw.strip().upper()
    return f"EPSG:{code}" if code.isdigit() else code


def _rename_projection(code: str) -> None:
    """on_change for a saved projection's name box: write the new name at once."""
    label = st.session_state[f"ui_proj_name_{code}"].strip()
    saved = _saved_projections()
    if label and code in saved:
        saved[code] = label
        _write_projections(saved)
        st.toast(f"Renamed {code}")


@st.cache_data(show_spinner=False)
def _epsg_catalog() -> dict[str, tuple[str, str]]:
    """{"EPSG:26917": (name, area of use)} for current EPSG projected and lat/long systems."""
    from pyproj.database import query_crs_info
    from pyproj.enums import PJType

    infos = query_crs_info(
        auth_name="EPSG", pj_types=[PJType.PROJECTED_CRS, PJType.GEOGRAPHIC_2D_CRS]
    )
    return {
        f"EPSG:{i.code}": (i.name, i.area_of_use.name if i.area_of_use else "not recorded")
        for i in sorted(infos, key=lambda i: int(i.code))
        if not i.deprecated
    }


LOG_ENTRIES_SHOWN = 20


def _log_entries() -> list[tuple[str, str]]:
    """(heading, traceback) for each entry in ERROR_LOG, newest first."""
    if not ERROR_LOG.is_file():
        return []
    entries: list[tuple[str, list[str]]] = []
    for line in ERROR_LOG.read_text(encoding="utf-8").splitlines():
        if line.startswith("--- "):
            entries.append((line[4:], []))
        elif entries:
            entries[-1][1].append(line)
    return [(head, "\n".join(body).strip()) for head, body in reversed(entries)]


def _log_viewer() -> None:
    """Settings page: read, download and clear the editor's error log."""
    st.subheader(_heading("Error Log"))
    entries = _log_entries()
    if not entries:
        st.caption("No errors logged. Failures (fetch, inspect, run, unexpected) appear here.")
        return
    shown = entries[:LOG_ENTRIES_SHOWN]
    labels = {
        n: f"{head} · {trace.splitlines()[-1] if trace else ''}"[:160]
        for n, (head, trace) in enumerate(shown)
    }
    more = f", showing the latest {LOG_ENTRIES_SHOWN}" if len(entries) > LOG_ENTRIES_SHOWN else ""
    with st.container(horizontal=True, vertical_alignment="bottom"):
        chosen = st.selectbox(
            f"Logged errors ({len(entries)}, newest first{more})",
            list(labels),
            index=None,
            format_func=labels.get,
            key="ui_log_entry",
            placeholder="Choose an error to see its details",
            width=640,
        )
        st.download_button(
            "Download log",
            ERROR_LOG.read_text(encoding="utf-8"),
            file_name=ERROR_LOG.name,
            mime="text/plain",
            key="btn_log_download",
            icon=":material/download:",
        )
        with st.popover("Clear log", icon=":material/delete:"):
            st.caption("Deletes every logged error. This can't be undone.")
            if st.button("Clear all errors", key="btn_log_clear", type="primary"):
                _activity("action", "Clear error log")
                ERROR_LOG.unlink(missing_ok=True)
                st.toast("Error log cleared")
                st.rerun()
    if chosen is not None:
        st.code(shown[chosen][1], language=None)


def _projections_manager() -> None:
    """Settings page: list, rename, remove and add the projections offered in every profile."""
    st.subheader(_heading("Saved Projections"))
    st.caption(
        "Offered in the projection list for every profile, after the built-ins. "
        "Changes save at once; no profile Save needed."
    )
    saved = _saved_projections()
    if not saved:
        st.caption("None saved yet.")
    for code, label in saved.items():
        with st.container(horizontal=True, vertical_alignment="bottom"):
            st.text_input(
                f"Name for {code}",
                label,
                key=f"ui_proj_name_{code}",
                on_change=_rename_projection,
                args=(code,),
                help="Press Enter to save the new name.",
            )
            if st.button("Remove", key=f"btn_proj_remove_{code}", icon=":material/delete:"):
                _activity("action", "Remove projection", code=code)
                _write_projections({c: t for c, t in saved.items() if c != code})
                st.toast(f"Removed {code}")
                st.rerun()
    catalog = _epsg_catalog()
    picked = st.selectbox(
        "Add a projection",
        list(catalog),
        index=None,
        format_func=lambda c: f"{c} · {catalog[c][0]}",
        key="ui_proj_new_code",
        placeholder="Search by code or name, e.g. 26917 or UTM zone 17N",
        help="Every current EPSG projection and lat/long system, from the copy of the "
        "EPSG database that comes with pyproj (no internet needed).",
    )
    raw = picked or ""
    code = _epsg_code(raw) if raw.strip() else ""
    name = _crs_name(code) if code else None
    label = st.text_input(
        "Name in my list", name or "", key=f"ui_proj_new_name_{code}", disabled=not name
    )
    add = st.button(
        "Add", key="btn_proj_add", icon=":material/add:", disabled=not name or code in saved
    )
    if code and name is None:
        st.caption(f"`{raw.strip()}` is not a known EPSG code.")
    elif code in saved:
        st.caption(f"{code} is already in your list.")
    elif code in CRS_CHOICES:
        st.caption(f"{code} is already a built-in choice; adding it gives it your own name.")
    elif name:
        st.caption(f"{code}: {name}")
    if code in catalog:
        st.caption(f"Where it applies: {catalog[code][1]}")
        st.link_button(
            f"More about {code} on epsg.io",
            f"https://epsg.io/{code.split(':')[1]}",
            icon=":material/open_in_new:",
        )
    if add and name:
        _activity("action", "Add projection", code=code, name=label.strip() or name)
        _save_projection(code, label.strip() or name)
        st.toast(f"Added {code}")
        st.session_state.pop("ui_proj_new_code", None)
        st.rerun()


def _crs_name(code: str) -> str | None:
    """The official name of an EPSG code (e.g. 'NAD83 / UTM zone 17N, metre'), or None."""
    try:
        crs = pyproj.CRS.from_user_input(code)
    except pyproj.exceptions.CRSError:
        return None
    unit = crs.axis_info[0].unit_name if crs.axis_info else ""
    return f"{crs.name}, {unit}" if unit else crs.name


def _crs_picker(out: dict[str, Any]) -> None:
    current = out["crs"]
    choices = {**CRS_CHOICES, **_saved_projections()}
    options = [*choices, OTHER_CRS]
    if "pending_crs" in st.session_state:  # just added: select it before the list is drawn
        st.session_state["ui_crs_choice"] = st.session_state.pop("pending_crs")
    choice = st.selectbox(
        "Map coordinate system (projection)",
        options,
        options.index(current) if current in choices else len(options) - 1,
        format_func=lambda c: c if c == OTHER_CRS else f"{choices[c]} · {c}",
        key="ui_crs_choice",
        help="How route locations are stored in the GIS file. Pick latitude/longitude "
        "unless your analysis needs meters (e.g. Albers for areas and distances). "
        'Codes you add with "Add to my list" appear here in every profile.',
    )
    if choice != OTHER_CRS:
        out["crs"] = choice
        return
    out["crs"] = st.text_input(
        "EPSG code",
        current,
        key="ui_crs",
        help="E.g. EPSG:26917 (UTM zone 17N). To search every code by name, use Add a "
        "projection on the Settings page.",
    )
    code = out["crs"].strip().upper()
    if code.isdigit():
        code = f"EPSG:{code}"
    name = _crs_name(code)
    if name is None:
        st.caption(f"`{out['crs']}` is not a known EPSG code.")
        if st.button(
            "Search every code (Settings)", key="btn_crs_search", icon=":material/search:"
        ):
            st.switch_page(PAGES["settings"])
        return
    st.caption(f"{code}: {name}")
    if code.startswith("EPSG:"):
        st.link_button(
            f"More about {code} on epsg.io",
            f"https://epsg.io/{code.split(':')[1]}",
            icon=":material/open_in_new:",
        )
    with st.container(horizontal=True, vertical_alignment="bottom"):
        label = st.text_input(
            "Name in my list",
            name,
            key=f"ui_crs_label_{code}",  # per code, so a new code gets its own name
            help="How it will appear in the list.",
        )
        if st.button("Add to my list", key="btn_add_crs", icon=":material/bookmark_add:"):
            _save_projection(code, label.strip() or name)
            st.toast(f"Added {code} to {PROJECTIONS_FILE}")
            st.session_state["pending_crs"] = code
            st.rerun()


def _joins_card(p: dict[str, Any], v: ProfileValues | None) -> None:
    """Joined Columns: None / Some / All per table; its own card above Output."""
    st.subheader(_heading("Joined Columns"))
    st.caption("Extra columns added to every row. Inspect shows the exact columns you'll get.")
    joins = p["joins"]
    if not p["guilds"]["file"] and joins["guilds"] not in ([], ["*"]):
        _show(
            "info",
            f"Guild trait columns removed ({', '.join(joins['guilds'])}): there is no guild "
            "file. Choose one under Species & Guilds to join its traits.",
            icon=":material/sync_alt:",
        )
        joins["guilds"] = ["*"]  # the default: every trait column, once a file is chosen
    shown: list[tuple[str, list[str] | None]] = []
    for table in JOIN_TABLES:
        options = v.join_columns.get(table, []) if v else None
        if table == "guilds" and not p["guilds"]["file"]:
            options = []  # the pick lists may predate clearing the file this rerun
        if options is not None and not options:
            # Leave the saved value alone (e.g. guilds = ["*"] without a guild file):
            # clearing it marked every such profile "Unsaved changes" as soon as it opened
            st.caption(f"{JOIN_TABLE_TITLES.get(table, table)}: nothing to add in this profile")
            continue
        shown.append((table, options))
    if shown:
        for column, (table, options) in zip(st.columns(len(shown)), shown, strict=True):
            with column:
                _join_picker(p, table, options)


def _output_card(p: dict[str, Any]) -> None:
    """The file to write, its shape, and GIS options."""
    out = p["output"]
    st.subheader(_heading("Output"))
    shape_col, file_col, _ = st.columns([1, 2, 2], gap="large")
    with shape_col:
        shapes = ["long", "wide"]
        out["shape"] = st.radio(
            "Shape",
            shapes,
            shapes.index(out["shape"]),
            format_func={
                "long": "Long (one row per count)",
                "wide": "Wide (a column per year)",
            }.get,
            key="ui_shape",
            help="Long: one row per run and species; suits most statistics. Wide: one row "
            "per route and species, a column per year; suits spreadsheets and maps.",
        )
        rolling_on = p["observations"]["rolling_years"] >= 2
        if out["wide_value"] == "rolling_mean" and not rolling_on:
            _switch_choice(out, "wide_value", "ui_wide_value", "route_total")
            _show(
                "info",
                "Year columns switched to the count: the rolling mean is off.",
                icon=":material/sync_alt:",
            )
        if out["shape"] == "wide":
            wide_values = ["route_total", "rolling_mean"] if rolling_on else ["route_total"]
            out["wide_value"] = st.selectbox(
                "Value in each year column",
                wide_values,
                wide_values.index(out["wide_value"]),
                format_func={
                    "route_total": "That year's count",
                    "rolling_mean": "Rolling mean (N under Survey Period & Protocol)",
                }.get,
                key="ui_wide_value",
            )
    with file_col:
        ext = _output_path_picker(out)
        out["manifest"] = st.checkbox(
            "Write manifest",
            out["manifest"],
            key="ui_manifest",
            help="Write <file>.manifest.json beside the output: the profile, release, code "
            "version, and the counts after each filter, so the file can be traced and "
            "rebuilt.",
        )
        with st.expander("More: build in parts", key="ui_more_parts"):
            if ext == ".geojson":
                out["part_rows"] = 0
                st.caption(
                    "GeoJSON is written in one pass; use GeoPackage or Parquet for "
                    "builds too big for memory."
                )
            else:
                out["part_rows"] = int(
                    st.number_input(
                        "Rows per part",
                        min_value=0,
                        value=int(out.get("part_rows", 0)),
                        step=500_000,
                        key="ui_part_rows",
                        help="0 = automatic: a build too big for memory is built and written "
                        "in parts, a range of routes at a time, with the same file as one "
                        "pass. Set a number to always use parts of at most that many rows.",
                    )
                )

    if ext in VECTOR_EXTENSIONS:
        with st.expander(f"Projection, layer name and overlays · {out['crs']}", key="ui_more_gis"):
            _crs_picker(out)
            if ext == ".gpkg":
                out["layer_name"] = st.text_input(
                    "Layer name",
                    out["layer_name"],
                    key="ui_layer_name",
                    help="The layer's name inside the GeoPackage, as GIS software lists it.",
                )
            _overlays_editor(out)


def _show_result(res: dict[str, Any]) -> None:
    metrics = res["funnel_metrics"]
    st.caption(f"Data source: {metrics['data_source']}")
    if st.session_state.get("last_usage"):
        parts = res.get("output_parts", 1)
        built = f" Built in {parts} parts." if parts > 1 else ""
        st.caption(st.session_state["last_usage"] + built)
    stages = pl.DataFrame(
        {
            "stage": [label for _, label in STAGE_LABELS] + ["rows in output file"],
            "count": [metrics[k] for k, _ in STAGE_LABELS] + [res["output_rows"]],
        }
    )
    st.dataframe(stages, hide_index=True)
    st.markdown(f"**Output columns ({len(res['output_columns'])})**")
    st.code(", ".join(res["output_columns"]), language=None)
    report = res.get("guild_report")
    if report:
        st.markdown(f"**Guild file**: {report['matched_rows']} of {report['rows']} rows matched")
        if report["unmatched_rows"]:
            _show("warning", f"{len(report['unmatched_rows'])} guild rows match no BBS species")
            st.dataframe(pl.DataFrame(report["unmatched_rows"]), hide_index=True)
        if report["species_without_guild"]:
            _show(
                "info", f"{len(report['species_without_guild'])} recorded species have no guild row"
            )
            st.dataframe(pl.DataFrame(report["species_without_guild"]), hide_index=True)
    if res.get("preview_records"):
        st.markdown("**Preview (first 50 rows)**")
        st.dataframe(pl.DataFrame(res["preview_records"]), hide_index=True)
    for number, path in enumerate(res.get("exported_files", [])):
        written = Path(path)
        with st.container(horizontal=True, vertical_alignment="center"):
            st.success(f"Wrote {path}", width="stretch")
            if written.is_file() and written.stat().st_size > DOWNLOAD_LIMIT_BYTES:
                st.caption(
                    f"{written.stat().st_size / 1e6:,.0f} MB: too big to download here; "
                    "open it from the path above.",
                    width="content",
                )
            elif written.is_file():
                st.download_button(
                    f"Download {written.name}",
                    written.read_bytes(),
                    file_name=written.name,
                    key=f"btn_download_output_{number}",
                    icon=":material/download:",
                )


def _log_result(action: str, res: dict[str, Any]) -> None:
    """The counts after each filter, output size, files written, time and memory."""
    usage = res.get("usage") or {}
    _activity(
        "result",
        f"{action}: {res.get('output_rows')} rows, {len(res.get('output_columns', []))} "
        f"columns; {usage.get('elapsed_s')} s, peak {usage.get('peak_rss_gb')} GB",
        usage=usage,
        funnel=res.get("funnel_metrics"),
        output_columns=res.get("output_columns"),
        exported_files=res.get("exported_files"),
        guild_report=res.get("guild_report"),
        output_parts=res.get("output_parts", 1),
    )


def _store_result(current: str | None, result: dict[str, Any], usage: Any) -> None:
    st.session_state["last_result"] = result
    st.session_state["last_result_for"] = current
    st.session_state["last_usage"] = usage.summary()


def _keep_standard_runs() -> None:
    """on_click: set RunType to [1] in the draft and its widget (fix for MultipleRunsError)."""
    _draft()["runs"]["run_types"] = [1]
    st.session_state["ui_run_types"] = True
    if "ui_run_types_codes" in st.session_state:
        st.session_state["ui_run_types_codes"] = [1]
    _activity("action", "Keep standard runs only")


def _inspect_run_section(profile: RunProfile | None, stamp: tuple) -> None:
    """Inspect (writes nothing) and Run (writes the file, then offers it as a download).

    Results stay on screen after edits, marked out of date until the next Inspect or Run.
    """
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader(_heading("Inspect & Run"), width="stretch")
        inspect_clicked = st.button(
            "Inspect", key="btn_inspect", icon=":material/search:", disabled=profile is None
        )
        run_clicked = st.button(
            "Run",
            key="btn_run_pipeline",
            type="primary",
            icon=":material/play_arrow:",
            disabled=profile is None,
        )
    current = profile.model_dump_json() if profile is not None else None
    try:
        if run_clicked and profile is not None:
            _action("Run")
            note = st.empty()

            def _part(line: str) -> None:  # a build in parts: say which part, and log it
                note.caption(f"Building {line}…")
                _activity("progress", f"Run: {line}")

            with st.spinner("Running..."), measure(_memory_sampler("Run")) as usage:
                result = run_profile(profile, progress=_part).model_dump(mode="json")
            note.empty()
            _store_result(current, {**result, "usage": usage.as_dict()}, usage)
            st.session_state["ran"] = True
            _log_result("Run", st.session_state["last_result"])
        elif inspect_clicked and profile is not None:
            _action("Inspect")
            with measure(_memory_sampler("Inspect")) as usage:
                result = _inspect(current, stamp)
            _store_result(current, {**result, "usage": usage.as_dict()}, usage)
            _log_result("Inspect", st.session_state["last_result"])
    except MultipleRunsError as exc:  # a settings problem with a known fix, not a crash
        action = "Run" if run_clicked else "Inspect"
        _log_warning(action, str(exc))
        _show(
            "warning",
            f"{exc.count} route-year(s) in your selection have more than one run: repeat "
            f"or non-standard runs (e.g. {exc.examples}). The pipeline won't pick one or "
            "add them together. Keep standard runs only, then try again.",
            title=f"{action} stopped",
            icon=":material/warning:",
        )
        st.button(
            "Keep standard runs only",
            key="btn_fix_multi_run",
            icon=":material/build:",
            on_click=_keep_standard_runs,
        )
        return
    except MemoryEstimateError as exc:  # stopped on purpose before running out of memory
        action = "Run" if run_clicked else "Inspect"
        _log_warning(action, str(exc))
        _show("warning", str(exc), title=f"{action} stopped: too big", icon=":material/memory:")
        return
    except Exception as exc:  # shown and logged, not swallowed
        _show_failure("Run" if run_clicked else "Inspect", exc)
        return
    if profile is None:
        _show("info", "Fix the problems shown at the top of the page to inspect or run.")
    result = st.session_state.get("last_result")
    if result is None:
        st.caption(
            "Inspect shows how many routes, runs and rows survive each filter, and a "
            "preview; it writes nothing. Run writes the output file and offers it as a "
            "download."
        )
        return
    if st.session_state.get("last_result_for") != current:
        _show(
            "warning",
            "Settings changed since the last Inspect or Run: these results are out of "
            "date. Inspect again to update them.",
            icon=":material/history:",
        )
    _show_result(result)


# --- profile files -------------------------------------------------------------------


def _looks_like_profile(path: Path) -> bool:
    """A TOML file whose top-level sections are all run-profile sections (not pyproject)."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return False
    return set(data) <= set(SECTION_ORDER)


def _found_profiles() -> list[str]:
    found = {str(p) for d in PROFILE_DIRS for p in Path(d).glob("*.toml") if _looks_like_profile(p)}
    return sorted(found)


EXAMPLES_DIR = Path("examples")


def _example_profiles() -> dict[str, str]:
    """{path: description} for example profiles; the description is the first comment line."""
    examples: dict[str, str] = {}
    for path in sorted(EXAMPLES_DIR.glob("*.toml")):
        if not _looks_like_profile(path):
            continue
        first = next(
            (ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.startswith("#")),
            "",
        )
        examples[str(path)] = first.lstrip("# ").strip() or path.stem
    return examples


def _example_picker(key: str) -> None:
    """Start a new, unsaved draft from an example (the example file is never overwritten)."""
    examples = _example_profiles()
    if not examples:
        st.caption(f"No example profiles in `{EXAMPLES_DIR}/`.")
        return
    with st.container(horizontal=True, vertical_alignment="bottom"):
        choice = st.selectbox(
            "Start from an example",
            list(examples),
            format_func=lambda e: f"{Path(e).stem}: {examples[e]}",
            key=f"{key}_choice",
            help="Copies the example into a new, unsaved profile. Use Save as to keep it.",
        )
        if st.button("Use example", key=f"btn_{key}", icon=":material/content_copy:"):
            _activity("action", "Start from example", target=choice)
            _switch_to(None, load_profile(Path(choice)).model_dump(mode="json"))


def _switch_to(path: Path | None, draft: dict[str, Any]) -> None:
    """Make ``path`` (None = a new, unsaved profile) current and reset every field."""
    for key in [k for k in st.session_state if k.startswith(("ui_", "sb_"))]:
        del st.session_state[key]
    st.session_state.pop("last_result", None)
    st.session_state.pop("last_result_for", None)
    st.session_state.pop("logged_draft", None)  # a new profile is not a list of edits
    st.session_state.pop("ran", None)
    if path is not None or "opened_manifest_pending" not in st.session_state:
        st.session_state.pop("opened_manifest", None)
    st.session_state.pop("opened_manifest_pending", None)
    st.session_state["profile_path"] = str(path) if path is not None else None
    st.session_state["draft"] = draft
    st.rerun()


def _profile_menu(path: Path | None, profile: RunProfile | None) -> None:
    """The header's Profile menu: Open, New, examples, Save as, and the resolved TOML."""
    with st.expander("What is a profile?", icon=":material/help:"):
        st.markdown(
            "A profile is one `.toml` file holding every setting for one extraction: "
            "the release, which routes and runs, species, extra columns, and the output "
            "file. Keep one per project, e.g. `examples/wood_thrush_story_map.toml`.\n\n"
            "- The Build and Settings pages edit the open profile.\n"
            "- Your edits are a **draft**. Inspect and Run use the draft right away; "
            "**Save profile** writes it to the file.\n"
            "- The command line runs the same file: `uv run bbs run --config "
            "profile.toml`.\n\n"
            "The old pipeline took these settings as options every time you ran it; a "
            "profile keeps them in a file you can save, reopen, share, and rerun."
        )
    with st.expander("Save as", expanded=path is None):
        target = st.text_input(
            "Save as file", value=str(path or "profiles/new_profile.toml"), key="sb_save_as"
        )
        overwrite = st.checkbox("Overwrite if it exists", key="sb_overwrite")
        if st.button("Save as", key="btn_save_as", disabled=profile is None):
            new_path = Path(target.strip())
            if new_path.suffix.lower() != ".toml":
                _show("error", "A profile file name must end in .toml")
            elif new_path.exists() and not overwrite and new_path != path:
                _show("error", f"{new_path} exists; tick 'Overwrite if it exists' to replace it.")
            else:
                assert profile is not None
                _action("Save as", target=str(new_path))
                save_profile(profile, new_path)
                st.session_state["profile_path"] = str(new_path)
                st.session_state.pop("opened_manifest", None)
                st.toast(f"Saved {new_path}")
                st.rerun()

    with st.expander("Open / new"):
        found = _found_profiles()
        choice = st.selectbox("Profiles in this project", ["", *found], key="sb_open_choice")
        typed = st.text_input(
            "…or a file path",
            key="sb_open_path",
            help="A profile (.toml), or a run's .manifest.json to rerun that build. A "
            "manifest opens as a new, unsaved profile; Save as keeps it as .toml.",
        )
        if st.button("Open", key="btn_open", disabled=not (typed.strip() or choice)):
            target_path = Path(typed.strip() or choice)
            _activity("action", "Open", target=str(target_path))
            try:
                opened = load_profile(target_path)
            except ProfileError as exc:
                _show("error", str(exc))
            else:
                if is_manifest(target_path):  # Save would write TOML over the manifest
                    st.session_state["opened_manifest"] = str(target_path)
                    st.session_state["opened_manifest_pending"] = True
                    _switch_to(None, opened.model_dump(mode="json"))
                _switch_to(target_path, opened.model_dump(mode="json"))
        if st.button("New profile (defaults)", key="btn_new"):
            _activity("action", "New profile (defaults)")
            _switch_to(None, RunProfile().model_dump(mode="json"))
        _example_picker("sb_example")

    if profile is not None:
        with st.expander("Profile TOML (what `bbs validate` prints)"):
            text = dump_profile(profile)
            st.code(text, language="toml")
            st.download_button(
                "Download .toml",
                text,
                file_name=(path.name if path else "profile.toml"),
                mime="application/toml",
                key="btn_download_toml",
            )


# --- page ----------------------------------------------------------------------------


# --- guild file page (docs/instructions/GUILD_WIZARD_PLAN.md) -------------------------

GUILD_STEPS: tuple[tuple[str, str], ...] = (
    ("Start", "blank, starter or existing"),
    ("Traits", "columns and their values"),
    ("Add Species", "search, study area, paste"),
    ("Classify & Check", "assign, check, save"),
)
START_CHOICES = {
    "blank": "Blank file",
    "starter": "USGS Patuxent starter",
    "csv": "Open an existing CSV",
}
# Names a trait can't take: they are already output columns
RESERVED_COLUMNS = frozenset(
    {
        "RouteDataID",
        "route_id",
        "Year",
        "AOU",
        "route_total",
        "is_zero_filled",
        "Family",
        "Order",
        "Genus",
        "Species",
        "English_Common_Name",
        "RouteName",
        "StateNum",
        "Route",
    }
)


@st.cache_resource(show_spinner="Reading the species list...")
def _species_index(
    release: str, raw_dir: str, cache_dir: str, _stamp: float | None
) -> SpeciesIndex:
    """The release's species list for matching; ``_stamp`` = the cache manifest's mtime."""
    profile = profile_from_data(
        {
            "source": {
                "release": release,
                "raw_dir": raw_dir,
                "cache_dir": cache_dir,
                "offline": True,
            }
        }
    )
    tables = load_sources(profile.to_bundle().protocol).tables
    return SpeciesIndex.from_species(tables["species"].collect())


@st.cache_data(show_spinner="Finding species recorded in the study area...")
def _recorded(profile_json: str, _stamp: tuple) -> list[dict[str, Any]]:
    return recorded_species(RunProfile.model_validate_json(profile_json)).to_dicts()


def _gw() -> dict[str, Any]:
    """The wizard's state: step, start choice, paths, the draft, pasted matches."""
    return st.session_state.setdefault(
        "gw",
        {
            "step": 1,
            "start": "starter",
            "save_path": "guilds/my_guilds.csv",
            "open_path": "",
            "draft": None,
            "started_from": None,
            "matches": None,
            "recorded": None,
        },
    )


def _guild_page() -> None:
    gw = _gw()
    p = _draft()
    try:
        index = _species_index(
            p["source"]["release"],
            p["source"]["raw_dir"],
            p["source"]["cache_dir"],
            _mtime(str(Path(p["source"]["cache_dir"]) / CACHE_MANIFEST)),
        )
    except Exception as exc:  # no release yet
        _log_failure("Guild File: reading the species list", exc)
        _show("warning", f"Fetch the release on the Settings page first: {exc}")
        return
    # One slim bar: heading, stepper, Back/Next (mock-up v2: no scrolling to navigate)
    with st.container(border=True, horizontal=True, vertical_alignment="center"):
        st.subheader(
            _heading("Guild File"),
            width="content",
            help="Make or edit a guild file: a CSV that tags species with your traits "
            "(habitat, forest guild, nest type…). The Build page can then filter on those "
            "traits and add them as columns. Format: docs/guild_file.md.",
        )
        for i, (name, sub) in enumerate(GUILD_STEPS, start=1):
            done = gw["draft"] is not None and i < gw["step"]
            if st.button(
                f"{'✓' if done else i}  {name}",
                key=f"gw_step_{i}",
                help=sub,
                type="primary" if i == gw["step"] else "secondary",
                disabled=i > 1 and gw["draft"] is None,
                width="stretch",
            ):
                gw["step"] = i
                st.rerun()
        if st.button("Back", key="gw_back", disabled=gw["step"] == 1):
            gw["step"] -= 1
            st.rerun()
        if st.button(
            "Next",
            key="gw_next",
            type="primary",
            disabled=gw["draft"] is None or gw["step"] == len(GUILD_STEPS),
        ):
            gw["step"] += 1
            st.rerun()
    with st.container(border=True):
        [_gw_start, _gw_traits, _gw_add, _gw_check][gw["step"] - 1](gw, index)


def _gw_start(gw: dict[str, Any], index: SpeciesIndex) -> None:
    choose, files = st.columns([3, 1], gap="large")
    with choose:
        gw["start"] = st.radio(
            "Start from",
            list(START_CHOICES),
            list(START_CHOICES).index(gw["start"]),
            format_func=START_CHOICES.get,
            horizontal=True,
            key="gw_start_choice",
            captions=[
                "Only the traits you define.",
                "412 species with breeding habitat, nest type, migration and nest location "
                "(USGS Patuxent groupings). Add your traits on top.",
                "Continue a guild file you started earlier.",
            ],
        )
        if gw["draft"] is not None:
            _show(
                "info",
                f"Working on: {gw['started_from']}, {len(gw['draft']['rows'])} rows. "
                "Starting again replaces it.",
                icon=":material/edit_note:",
            )
    with files:
        if gw["start"] == "csv":
            gw["open_path"] = st.text_input(
                "CSV to open",
                gw["open_path"],
                key="gw_open_path",
                placeholder="guilds/my_guilds.csv",
            )
        gw["save_path"] = st.text_input(
            "Save as",
            gw["save_path"],
            key="gw_save_path",
            help="Where Save writes the guild file. The starter itself is never overwritten.",
        )
        sure = gw["draft"] is None or st.checkbox(
            "Replace the current working copy", key="gw_replace"
        )
        if st.button("Start", key="gw_begin", type="primary", disabled=not sure):
            try:
                if gw["start"] == "blank":
                    draft, origin = blank_draft(), "a blank file"
                elif gw["start"] == "starter":
                    draft, origin = draft_from_csv(STARTER, index), f"the starter ({STARTER.name})"
                else:
                    path = Path(gw["open_path"].strip())
                    draft, origin = draft_from_csv(path, index), str(path)
                    gw["save_path"] = str(path)
                    st.session_state["gw_save_path"] = str(path)
            except (OSError, ValueError) as exc:
                _show("error", str(exc))
                return
            gw.update(draft=draft, started_from=origin, step=2, matches=None)
            st.session_state.pop("gw_replace", None)
            _activity(
                "action",
                "Guild File: start",
                start=gw["start"],
                source=origin,
                rows=len(draft["rows"]),
            )
            st.rerun()


TRAIT_COLUMNS = 3  # trait cards per row (Streamlit has no auto-fill grid)


def _gw_traits(gw: dict[str, Any], index: SpeciesIndex) -> None:
    draft = gw["draft"]
    st.caption(
        "Each trait is a column with a fixed list of values, so a typo can't make a new "
        "guild. Type a new value and press Enter; values are stored lower case with "
        "underscores (`Interior Edge` → `interior_edge`)."
    )
    names = list(draft["traits"])
    cells = [*names, None]  # None = the "new trait" card
    for start in range(0, len(cells), TRAIT_COLUMNS):
        cols = st.columns(TRAIT_COLUMNS)
        for col, name in zip(cols, cells[start : start + TRAIT_COLUMNS], strict=False):
            with col.container(border=True):
                if name is None:
                    _gw_new_trait(draft)
                else:
                    _gw_trait_card(draft, name)


def _gw_trait_card(draft: dict[str, Any], name: str) -> None:
    with st.container(horizontal=True, vertical_alignment="center"):
        new = st.text_input(
            "Trait name", name, key=f"gw_tn_{name}", label_visibility="collapsed"
        ).strip()
        filled = sum(1 for r in draft["rows"] if r.get(name))
        st.caption(f"{filled} rows", width="content")
        if st.button(
            "", key=f"gw_tr_{name}", icon=":material/delete:", help=f"Remove trait {name}"
        ):
            remove_trait(draft, name)
            _activity("edit", "Guild File: remove trait", trait=name)
            st.rerun()
    if new and new != name:
        if (
            new in draft["traits"]
            or new in draft["notes"]
            or new in RESERVED_COLUMNS
            or new in IDENTIFIER_COLUMNS
        ):
            st.error(f"'{new}' is taken; pick another name.")
        else:
            rename_trait(draft, name, new)
            _activity("edit", "Guild File: rename trait", old=name, new=new)
            st.rerun()
    values = st.multiselect(
        f"Allowed values of {name}",
        draft["traits"][name],
        draft["traits"][name],
        key=f"gw_tv_{name}",
        accept_new_options=True,
        label_visibility="collapsed",
        placeholder="Type a value and press Enter",
    )
    cleaned = list(dict.fromkeys(clean_value(v) for v in values if v.strip()))
    if cleaned != draft["traits"][name]:
        draft["traits"][name] = cleaned
        st.session_state.pop(f"gw_tv_{name}", None)
        st.rerun()


def _gw_new_trait(draft: dict[str, Any]) -> None:
    new = st.text_input("New trait", key="gw_new_trait", placeholder="e.g. forest_guild")
    if st.button("Add trait", key="gw_add_trait", disabled=not new.strip(), width="stretch"):
        name = new.strip()
        if (
            name in draft["traits"]
            or name in draft["notes"]
            or name in RESERVED_COLUMNS
            or name in IDENTIFIER_COLUMNS
        ):
            _show("error", f"'{name}' is already a column; pick another name.")
        else:
            draft["traits"][name] = []
            for row in draft["rows"]:
                row.setdefault(name, "")
            _activity("edit", "Guild File: add trait", trait=name)
            st.session_state.pop("gw_new_trait", None)
            st.rerun()


def _species_label(index: SpeciesIndex, aou: str) -> str:
    row = index.by_aou.get(aou)
    return f"{aou} · {row['English_Common_Name']} · {row['scientific_name']}" if row else aou


def _gw_add(gw: dict[str, Any], index: SpeciesIndex) -> None:
    draft = gw["draft"]
    search, area, paste = st.tabs(
        ["Search the release", "Recorded in my study area", "Paste a list from a paper"]
    )
    with search:
        left, _right = st.columns([1, 2], gap="large")
        with left:
            options = [a for a in index.by_aou if not has_row(draft, a)]
            picked = st.multiselect(
                "Species (search by common name, scientific name or AOU)",
                options,
                key="gw_search",
                format_func=lambda a: _species_label(index, a),
                help="A species already in the file is not offered.",
            )
            if st.button("Add selected", key="gw_add_search", type="primary", disabled=not picked):
                add_species(draft, picked, index)
                _activity("action", "Guild File: add from search", aous=picked)
                st.session_state.pop("gw_search", None)
                st.toast(f"Added {len(picked)} species")
                st.rerun()
    with area:
        _gw_area(gw, draft, index)
    with paste:
        _gw_paste(gw, draft, index)


def _gw_area(gw: dict[str, Any], draft: dict[str, Any], index: SpeciesIndex) -> None:
    left, right = st.columns([1, 2], gap="large")
    with left:
        profile = _validated(st.container())
        if profile is None:
            st.caption("Fix the open profile on the Build page to use its study area.")
            return
        r = profile.routes
        where = ", ".join(str(s) for s in r.states) or "all states"
        st.caption(
            f"From the open profile: {where}, {profile.runs.start_year}–"
            f"{profile.runs.end_year}, its run filters and continuity. Species recorded on "
            "those runs that have no row yet."
        )
        if st.button("Find recorded species", key="gw_find_area"):
            gw["recorded"] = _recorded(profile.model_dump_json(), _value_source(profile)[1])
            _activity("action", "Guild File: recorded species", found=len(gw["recorded"]))
        if gw["recorded"] is None:
            return
        missing = [s for s in gw["recorded"] if not has_row(draft, s["AOU"])]
        if not missing:
            st.success("Every species recorded in the study area has a row.")
            return
    with right:
        table = st.data_editor(
            pl.DataFrame(missing)
            .with_columns(pl.lit(True).alias("add"))
            .select("add", "AOU", "English_Common_Name", "runs"),
            key="gw_area_table",
            hide_index=True,
            height=420,
            disabled=["AOU", "English_Common_Name", "runs"],
            column_config={"runs": st.column_config.NumberColumn("Runs recorded on")},
        )
    chosen = [a for a, keep in zip(table["AOU"], table["add"], strict=True) if keep]
    with left:
        if st.button("Add selected", key="gw_add_area", type="primary", disabled=not chosen):
            add_species(draft, chosen, index)
            _activity("action", "Guild File: add from study area", aous=chosen)
            st.toast(f"Added {len(chosen)} species from the study area")
            st.rerun()


# Download reads the whole file into memory; bigger outputs show the path only
# (Kyle, 2026-12-08; STATUS.md Decisions).
DOWNLOAD_LIMIT_BYTES = 100_000_000
EMPTY = "—"  # shown for an empty trait cell (Streamlit shows "" as "None")
KIND_LABELS = {
    "exact": "match",
    "old": "old name",
    "spelling": "check spelling",
    "none": "no match",
}


def _gw_paste(gw: dict[str, Any], draft: dict[str, Any], index: SpeciesIndex) -> None:
    left, right = st.columns([1, 2], gap="large")
    with left:
        _gw_paste_input(gw, index)
    if gw["matches"]:
        with right:
            _gw_paste_results(gw, draft, index)


def _gw_paste_input(gw: dict[str, Any], index: SpeciesIndex) -> None:
    text = st.text_area(
        "One species per line: common or scientific name, old or current, or AOU",
        key="gw_paste_text",
        height=320,
        placeholder="Wood Thrush\nDendroica cerulea\n06740",
    )
    if st.button("Match names", key="gw_match", type="primary", disabled=not text.strip()):
        gw["matches"] = [m.__dict__ for m in match_names(text.splitlines(), index)]
        _activity(
            "action",
            "Guild File: match names",
            lines=len(gw["matches"]),
            kinds=[m["kind"] for m in gw["matches"]],
        )


def _gw_paste_results(gw: dict[str, Any], draft: dict[str, Any], index: SpeciesIndex) -> None:
    rows = [
        {
            "use": m["kind"] == "exact",
            "pasted": m["text"],
            "match": "; ".join(_species_label(index, a) for a in m["aous"]) or "—",
            "status": KIND_LABELS[m["kind"]] + (f": {m['why']}" if m["why"] else ""),
        }
        for m in gw["matches"]
    ]
    table = st.data_editor(
        pl.DataFrame(rows),
        key=f"gw_match_table_{len(rows)}_{hash(tuple(r['pasted'] for r in rows))}",
        hide_index=True,
        height=min(36 * (len(rows) + 1) + 3, 360),
        disabled=["pasted", "match", "status"],
        column_config={"use": st.column_config.CheckboxColumn("Use", help="Tick to confirm")},
    )
    use = [
        a
        for m, keep in zip(gw["matches"], table["use"], strict=True)
        if keep and m["aous"]
        for a in m["aous"]
    ]
    unconfirmed = sum(
        1
        for m, keep in zip(gw["matches"], table["use"], strict=True)
        if m["kind"] in ("old", "spelling") and not keep
    )
    nomatch = [m["text"] for m in gw["matches"] if m["kind"] == "none"]
    if nomatch:
        st.caption(
            f"Not in this release's species list (search for them, or leave out): "
            f"{', '.join(nomatch)}"
        )
    with st.container(border=True):
        st.markdown("**Assign to the ticked species**")
        c1, c2, c3 = st.columns([1, 1, 2])
        traits = list(draft["traits"])
        trait = c1.selectbox("Trait", ["(none)", *traits], key="gw_bulk_trait")
        values = draft["traits"].get(trait, [])
        value = c2.selectbox("Value", values, key="gw_bulk_value", disabled=not values)
        note = c3.text_input(
            "Note / citation", key="gw_bulk_note", placeholder="Whitcomb et al. 1981"
        )
        assign = {trait: value} if trait != "(none)" and value else {}
        unique = list(dict.fromkeys(use))
        st.caption(
            f"{len(unique)} species"
            + (f" get {trait} = {value}" if assign else "")
            + (f"; {unconfirmed} suggestion(s) not ticked are left out" if unconfirmed else "")
        )
        clash = would_overwrite(draft, unique, assign)
        ok = True
        if clash:
            st.warning(
                "These already have a different value:\n"
                + "\n".join(f"- {index.label(a)}: {t} {old} → {new}" for a, t, old, new in clash)
            )
            ok = st.checkbox("Replace those values", key="gw_bulk_overwrite")
        if st.button(
            "Add and assign", key="gw_add_paste", type="primary", disabled=not unique or not ok
        ):
            add_species(draft, unique, index, assign=assign, note=note.strip())
            _activity(
                "action",
                "Guild File: add pasted list",
                aous=unique,
                assign=assign,
                note=note.strip(),
                overwrote=len(clash),
            )
            st.toast(f"Added or updated {len(unique)} species")
            st.rerun()


def _gw_check(gw: dict[str, Any], index: SpeciesIndex) -> None:
    draft = gw["draft"]
    table = draft_table(draft)
    checks = check_guild_rows(
        table,
        index,
        allowed=draft["traits"],
        recorded=[s["AOU"] for s in gw["recorded"]] if gw["recorded"] is not None else None,
    )
    main, side = st.columns([3, 1], gap="large")
    with side:
        _gw_check_side(gw, draft, index, checks)
    with main:
        _gw_check_table(draft)


def _gw_check_side(
    gw: dict[str, Any], draft: dict[str, Any], index: SpeciesIndex, checks: Any
) -> None:
    """Checks as compact badges, problems, then File / Save / Download (always in view)."""
    outside = sum(len(v) for v in checks.outside_values.values())
    if gw["recorded"] is None:
        recorded = ("recorded species: not checked yet (step 3, study area)", None)
    else:
        n = len(checks.recorded_without_row)
        recorded = (f"{n} recorded species without a row", bool(n))
    for text, bad in (
        (f"{checks.matched} of {checks.rows} rows match the release", bool(checks.unmatched)),
        (f"{checks.empty_trait_rows} rows with an empty trait (allowed)", False),
        recorded,
        (f"{outside} values outside a trait's list", bool(outside)),
    ):
        st.badge(
            text,
            color="gray" if bad is None else "orange" if bad else "green",
            icon=":material/schedule:"
            if bad is None
            else ":material/warning:"
            if bad
            else ":material/check:",
        )
    for row in checks.unmatched:
        _show("warning", f"Matches no species in this release: {row}. Fix the name or remove it.")
    for aou, n in checks.duplicates.items():
        _show("error", f"{n} rows for {index.label(aou)}: keep one.")
    for trait, bad in checks.outside_values.items():
        _show(
            "error", f"{trait}: {bad} not in its allowed values. Pick a value, or add it on step 2."
        )
    if checks.recorded_without_row:
        _show(
            "warning",
            "Recorded in the study area but not in this file: "
            + ", ".join(index.label(a) for a in checks.recorded_without_row),
        )

    _gw_save_controls(gw, draft, checks)


def _gw_check_table(draft: dict[str, Any]) -> None:
    show = st.radio(
        "Show",
        ["All rows", "Rows with an empty trait", "Rows added this session"],
        horizontal=True,
        key="gw_filter",
    )
    rows = draft["rows"]
    if show == "Rows with an empty trait":
        rows = [r for r in rows if any(not r.get(t) for t in draft["traits"])]
    elif show == "Rows added this session":
        rows = [r for r in rows if r["aou"] in draft["added"]]
    columns = ["aou", "common_name", "scientific_name", *draft["traits"], *draft["notes"]]
    view = pl.DataFrame(
        [
            {"_row": i, **{c: r.get(c) or (EMPTY if c in draft["traits"] else "") for c in columns}}
            for i, r in enumerate(rows)
        ],
        schema={"_row": pl.Int64, **dict.fromkeys(columns, pl.String)},
    )
    config: dict[str, Any] = {
        "_row": None,  # hidden; ties each table row to its draft row
        **{
            t: st.column_config.SelectboxColumn(t, options=[EMPTY, *v])
            for t, v in draft["traits"].items()
        },
    }
    edited = st.data_editor(
        view,
        key=f"gw_table_{show}_{len(rows)}",
        hide_index=True,
        num_rows="delete",
        disabled=["aou", "common_name", "scientific_name"],
        column_config=config,
        height=min(38 * (len(rows) + 1) + 3, 560),
    )
    _apply_table_edits(draft, rows, edited)


def _gw_save_controls(gw: dict[str, Any], draft: dict[str, Any], checks: Any) -> None:
    gw["save_path"] = st.text_input("File", gw["save_path"], key="gw_save_path2")
    use = st.checkbox("Use it in the open profile", value=True, key="gw_use_in_profile")
    if st.button(
        "Save guild file",
        key="gw_save",
        type="primary",
        disabled=checks.blocking,
        help="Fix the problems shown in red first." if checks.blocking else None,
    ):
        try:
            path = write_draft(draft, Path(gw["save_path"].strip()))
        except (OSError, ValueError) as exc:
            _show("error", str(exc))
        else:
            if use:
                _draft()["guilds"]["file"] = str(path)
                st.session_state.pop("ui_guild_file", None)
            _activity(
                "action",
                "Guild File: save",
                path=str(path),
                rows=checks.rows,
                use_in_profile=use,
            )
            st.toast(f"Saved {path}" + (" · set as the profile's guild file" if use else ""))
    st.download_button(
        "Download CSV",
        draft_table(draft).sort("aou").write_csv(),
        file_name=Path(gw["save_path"]).name or "guilds.csv",
        mime="text/csv",
        key="gw_download",
    )


def _apply_table_edits(
    draft: dict[str, Any], shown: list[dict[str, Any]], edited: pl.DataFrame
) -> None:
    """Copy the table's edits back into the draft; rows deleted in the table are removed."""
    removed, changed = apply_table_edits(draft, shown, edited.to_dicts(), EMPTY)
    if removed:
        _activity("edit", "Guild File: remove rows", aous=removed)
    if changed:
        st.rerun()


PAGES: dict[str, Any] = {}  # "build" / "settings" / "guilds" -> st.Page, set in render_editor


def _header(
    path: Path | None, profile: RunProfile | None, saved: RunProfile | None, page: str
) -> None:
    """Title, release status, the open profile, Save, the Profile menu, and page switch."""
    p = _draft()
    with st.container(horizontal=True, vertical_alignment="center"):
        st.title(_heading("BBS Dataset Builder"), width="stretch")
        if page == "build":
            if st.button("Guild File", key="btn_to_guilds", icon=":material/category:"):
                st.switch_page(PAGES["guilds"])
            if st.button("Settings", key="btn_to_settings", icon=":material/settings:"):
                st.switch_page(PAGES["settings"])
        elif st.button("Back to builder", key="btn_to_build", icon=":material/arrow_back:"):
            st.switch_page(PAGES["build"])
    fetched, status = _release_status(p)
    with st.container(horizontal=True, vertical_alignment="center"):
        st.badge(
            f"Release {status}" if fetched else "No release fetched",
            icon=":material/check:" if fetched else ":material/warning:",
            color="green" if fetched else "orange",
        )
        manifest = st.session_state.get("opened_manifest") if path is None else None
        if manifest:
            st.markdown(f"**Profile:** from manifest `{manifest}`, not saved yet")
        else:
            st.markdown(f"**Profile:** `{path}`" if path else "**Profile:** new, not saved yet")
        if profile is not None:
            dirty = saved is None or profile != saved
            st.badge("Unsaved changes" if dirty else "Saved", color="orange" if dirty else "gray")
            if path is not None and st.button(
                "Save profile", key="btn_save", disabled=not dirty, type="primary"
            ):
                _action("Save", target=str(path))
                save_profile(profile, path)
                st.toast(f"Saved {path}")
                st.rerun()
        with st.popover("Profile", icon=":material/folder_open:"):
            _profile_menu(path, profile)


def _build_page() -> None:
    p = _draft()
    alerts = st.container()  # filled after the tabs, once the draft has been validated
    if not _release_status(p)[0]:
        with st.container(border=True):
            st.subheader(_heading("Fetch the BBS Release"))
            st.caption(
                "Pick lists and runs need the USGS release on disk. Fetch it once per "
                "release (about once a year) on the Settings page."
            )
    values: ProfileValues | None = None
    values_error = None
    try:
        values = _values(*_value_source(_pick_list_profile(_with_pending_edits(p))))
    except Exception as exc:  # no release yet, or an unreadable guild file
        values_error = str(exc)
        if st.session_state.get("logged_values_error") != values_error:  # once, not per rerun
            st.session_state["logged_values_error"] = values_error
            _log_failure("Reading pick lists", exc)
    if values_error:
        _show_in(
            alerts,
            "warning",
            f"Fetch the release or fix the release directory on the Settings page: {values_error}",
            title="Pick lists unavailable, using text boxes",
        )

    area, survey, birds = st.columns(3, border=True)
    with area:
        _study_area_card(p, values)
    with survey:
        _survey_card(p, values)
    with birds:
        _species_card(p, values)
    with st.container(border=True):
        _joins_card(p, values)
    with st.container(border=True):
        _output_card(p)
    profile = _validated(alerts)
    with st.container(border=True):
        stamp = _value_source(profile)[1] if profile is not None else ()
        _inspect_run_section(profile, stamp)


def _settings_page() -> None:
    alerts = st.container()
    _settings_page_body(_draft())
    _validated(alerts)


def _validated(alerts: Any) -> RunProfile | None:
    """The draft as a profile, or None with the reasons shown in ``alerts``."""
    problems = st.session_state["input_errors"]
    if problems:
        _show_in(alerts, "error", "\n".join(f"- {m}" for m in problems), title="Fix these entries")
        return None
    try:
        return profile_from_data(_draft(), origin="from the editor")
    except ProfileError as exc:
        _show_in(alerts, "error", str(exc), title="This profile can't be inspected or run yet")
        return None


def render_editor() -> None:
    st.set_page_config(
        page_title="BBS Dataset Builder", page_icon=":material/travel_explore:", layout="wide"
    )
    if "profile_path" not in st.session_state:
        st.session_state["profile_path"] = os.environ.get("BBS_PROFILE", "profile.toml")
    path = Path(st.session_state["profile_path"]) if st.session_state["profile_path"] else None
    saved = load_profile(path) if path is not None and path.exists() else None
    if "draft" not in st.session_state:
        st.session_state["draft"] = (saved or RunProfile()).model_dump(mode="json")
    st.session_state["input_errors"] = []

    PAGES["build"] = st.Page(_build_page, title="Build", url_path="build", default=True)
    PAGES["settings"] = st.Page(_settings_page, title="Settings", url_path="settings")
    PAGES["guilds"] = st.Page(_guild_page, title="Guild File", url_path="guilds")
    page = st.navigation(list(PAGES.values()), position="hidden")
    header = st.container()  # filled after the page, once the draft has been validated
    st.session_state["page_name"] = (
        page.url_path if page.url_path in ("settings", "guilds") else "build"
    )
    page.run()
    _log_draft_edits()
    st.session_state["shown_before"] = st.session_state.pop("shown_now", set())
    profile: RunProfile | None = None
    if not st.session_state["input_errors"]:
        try:
            profile = profile_from_data(_draft(), origin="from the editor")
        except ProfileError:
            profile = None  # the page already shows why
    with header:
        _header(path, profile, saved, "build" if page.url_path in ("", "build") else page.url_path)
        if path is None and st.session_state.get("opened_manifest"):
            _show(
                "info",
                "Opened a run manifest: these are the exact settings of that build. Run "
                f"writes to `{_draft()['output']['path']}`, the original file; change the "
                "output path first to keep both and compare.",
                icon=":material/history:",
            )


try:
    render_editor()
except Exception as exc:  # st.rerun/st.stop are BaseException, so they pass through
    _log_failure("Unexpected error", exc)
    raise  # Streamlit still shows it on the page
