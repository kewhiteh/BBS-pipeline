"""The Build page cards: study area, survey, species, joins, output; Inspect and Run."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import polars as pl
import streamlit as st
from editor.common import (
    DOWNLOAD_LIMIT_BYTES,
    _action,
    _activity,
    _draft,
    _heading,
    _input_error,
    _inspect,
    _joined,
    _key_values,
    _log_warning,
    _memory_sampler,
    _pick,
    _show,
    _show_failure,
)
from editor.gis import _gis_file_picker, _overlays_editor
from editor.projections import _crs_picker

from bbs_pipeline import pipeline  # called as pipeline.run_profile so tests can stub it
from bbs_pipeline.cli import STAGE_LABELS
from bbs_pipeline.config import (
    OBSERVATION_SOURCES,
    STOP_LAYOUTS,
    RunProfile,
)
from bbs_pipeline.contracts import (
    FORMAT_BY_SUFFIX,
    JOIN_TABLES,
    VECTOR_FORMATS,
    latest_allowed_year,
)
from bbs_pipeline.sources.regions import resolve_states
from bbs_pipeline.stages.common import FIFTY_STOP_FIRST_YEAR
from bbs_pipeline.stages.runs import MultipleRunsError
from bbs_pipeline.usage import MemoryEstimateError, measure
from bbs_pipeline.values import ProfileValues, area_counts, area_options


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


def _area_choices(rt: dict[str, Any], names: dict[Any, Any], regions: Any) -> dict[str, list[Any]]:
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
                + "; ".join(f"{v.label('Stratum', cast(int, c))}: {n}" for c, n in per)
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
# Output extensions that are GIS files (get geometry, a projection and overlays)
VECTOR_EXTENSIONS = frozenset(
    suffix for suffix, fmt in FORMAT_BY_SUFFIX.items() if fmt in VECTOR_FORMATS
)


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
        format_func=lambda e: labels[e],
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
                format_func=lambda v: {
                    "route_total": "That year's count",
                    "rolling_mean": "Rolling mean (N under Survey Period & Protocol)",
                }[v],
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
                result = pipeline.run_profile(profile, progress=_part).model_dump(mode="json")
            note.empty()
            _store_result(current, {**result, "usage": usage.as_dict()}, usage)
            st.session_state["ran"] = True
            _log_result("Run", st.session_state["last_result"])
        elif inspect_clicked and profile is not None and current is not None:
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
