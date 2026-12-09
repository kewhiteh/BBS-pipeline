"""The Settings page: release, folders, download settings, and the error log viewer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import streamlit as st
from editor.common import _action, _activity, _heading, _show_failure, error_log
from editor.projections import _projections_manager

from bbs_pipeline.sources.cache import CACHE_MANIFEST
from bbs_pipeline.sources.release import RELEASE_JSON, fetch_release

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


LOG_ENTRIES_SHOWN = 20


def _log_entries() -> list[tuple[str, str]]:
    """(heading, traceback) for each entry in the error log, newest first."""
    if not error_log().is_file():
        return []
    entries: list[tuple[str, list[str]]] = []
    for line in error_log().read_text(encoding="utf-8").splitlines():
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
            format_func=lambda n: labels[n],
            key="ui_log_entry",
            placeholder="Choose an error to see its details",
            width=640,
        )
        st.download_button(
            "Download log",
            error_log().read_text(encoding="utf-8"),
            file_name=error_log().name,
            mime="text/plain",
            key="btn_log_download",
            icon=":material/download:",
        )
        with st.popover("Clear log", icon=":material/delete:"):
            st.caption("Deletes every logged error. This can't be undone.")
            if st.button("Clear all errors", key="btn_log_clear", type="primary"):
                _activity("action", "Clear error log")
                error_log().unlink(missing_ok=True)
                st.toast("Error log cleared")
                st.rerun()
    if chosen is not None:
        st.code(shown[chosen][1], language=None)
