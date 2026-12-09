"""Shared editor state: the draft, pick lists, messages, and the activity and error logs."""

from __future__ import annotations

import json
import os
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import streamlit as st

from bbs_pipeline import pipeline  # called as pipeline.run_profile so tests can stub it
from bbs_pipeline.config import (
    ProfileError,
    RunProfile,
    dump_profile,
    profile_from_data,
)
from bbs_pipeline.sources.cache import CACHE_MANIFEST
from bbs_pipeline.usage import GB, total_memory_bytes
from bbs_pipeline.values import ProfileValues, collect_values

PROFILE_DIRS: tuple[str, ...] = (".", "examples", "profiles")
# BBS_UI_ERROR_LOG lets the test suite log elsewhere; its deliberate failures used to
# fill the real log with errors nobody hit (2 per test run).
# Read when used, not at import: this module is imported once per process, and the
# tests point the logs elsewhere per test (tests/conftest.py).


def error_log() -> Path:
    """Where failures are logged with their tracebacks."""
    return Path(os.environ.get("BBS_UI_ERROR_LOG") or Path("logs") / "ui_errors.log")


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
    return pipeline.run_profile(
        RunProfile.model_validate_json(profile_json), export=False
    ).model_dump(mode="json")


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
    filter_mode: Literal["fuzzy", "contains", "prefix"] = "fuzzy",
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
        filter_mode=filter_mode,
    )


# The activity log: everything that happens in the editor, one JSON line per event, so
# Kyle can say "something happened, check the log" and it can be reconstructed without
# screenshots (Kyle, 2026-11-09). The Error Log on Settings stays errors and warnings.
def activity_log() -> Path:
    """Where the activity log is written; read when used (see ``error_log``)."""
    return Path(os.environ.get("BBS_UI_ACTIVITY_LOG") or Path("logs") / "ui_activity.log")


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
    path = activity_log()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.stat().st_size > ACTIVITY_MAX_BYTES:
        path.replace(path.with_suffix(".log.1"))
    with path.open("a", encoding="utf-8") as log:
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
    error_log().parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().isoformat(timespec="seconds")
    with error_log().open("a", encoding="utf-8") as log:
        log.write(
            f"--- {stamp} Warning: {action} (profile: {st.session_state.get('profile_path')})\n"
        )
        log.write(f"{message}\n\n")


def _log_failure(action: str, exc: BaseException) -> None:
    """Append the full traceback to the error log, so nothing has to be copied off the screen."""
    error_log().parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().isoformat(timespec="seconds")
    trace = "".join(traceback.format_exception(exc))
    _activity("error", f"{action} failed: {exc}", traceback=trace, profile_toml=_draft_toml())
    with error_log().open("a", encoding="utf-8") as log:
        log.write(f"--- {stamp} {action} (profile: {st.session_state.get('profile_path')})\n")
        log.write(trace + "\n")


def _show_failure(action: str, exc: BaseException) -> None:
    """An error box with the message, the traceback on demand, and where it was logged."""
    _log_failure(action, exc)
    _show("error", f"{exc}\n\nFull details saved to `{error_log()}`.", title=f"{action} failed")
    with st.expander("Technical details"):
        st.code("".join(traceback.format_exception(exc)), language=None)


def _heading(text: str) -> str:
    """A page or section heading: muted gold via the theme's yellow (plan U17)."""
    return f":yellow[{text}]"


def _draft() -> dict[str, Any]:
    return st.session_state["draft"]


# Download reads the whole file into memory; bigger outputs show the path only
# (Kyle, 2026-12-08; STATUS.md Decisions).
DOWNLOAD_LIMIT_BYTES = 100_000_000

PAGES: dict[str, Any] = {}  # "build" / "settings" / "guilds" -> st.Page, set in render_editor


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
