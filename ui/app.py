"""Streamlit editor for BBS run profiles (TOML): open, edit, inspect, save, and run.

    uv run streamlit run ui/app.py                       # open profiles from the header
    BBS_PROFILE=project.toml uv run streamlit run ui/app.py

Two pages: Build (the dataset settings, inspect and run) and Settings (the release,
folders, and download settings: the profile's [source] section, set about once a year).
The header on both pages shows the open profile, Save, and a Profile menu (open, new,
example, save as, TOML). Everything the CLI does is available here. Edits go into a
draft until a save. Pick lists come from the release cache; without a fetched release,
list fields fall back to text boxes. Layout plan: docs/instructions/UI_REDESIGN_PLAN.md.

This file is the entry point: the header, the three pages and navigation. The rest is
in ui/editor/ (imported as ``editor``, since Streamlit puts this folder on sys.path):
  common.py       the draft, pick lists, messages, activity and error logs
  cards.py        Build page cards (study area, survey, species, joins, output), Inspect/Run
  settings.py     Settings page cards and the error-log viewer
  projections.py  EPSG catalog, saved projections, the CRS picker
  gis.py          GIS file picker, uploads, overlays editor
  profiles.py     opening, examples and the Profile menu
  guild.py        the Guild File page
"""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st
from editor.cards import (
    _inspect_run_section,
    _joins_card,
    _output_card,
    _species_card,
    _study_area_card,
    _survey_card,
)
from editor.common import (
    PAGES,
    _action,
    _draft,
    _heading,
    _log_draft_edits,
    _log_failure,
    _pick_list_profile,
    _show,
    _show_in,
    _validated,
    _value_source,
    _values,
    _with_pending_edits,
)
from editor.guild import _guild_page
from editor.profiles import _profile_menu
from editor.settings import _release_status, _settings_page_body

from bbs_pipeline.config import (
    ProfileError,
    RunProfile,
    load_profile,
    profile_from_data,
    save_profile,
)
from bbs_pipeline.values import ProfileValues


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
