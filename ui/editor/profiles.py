"""Profile files: finding, opening, starting from an example, and the Profile menu."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import streamlit as st
from editor.common import PROFILE_DIRS, _action, _activity, _show

from bbs_pipeline.config import (
    SECTION_ORDER,
    ProfileError,
    RunProfile,
    dump_profile,
    is_manifest,
    load_profile,
    save_profile,
)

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
