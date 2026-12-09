"""Projections: the EPSG catalog, saved projections (projections.toml), and the CRS picker."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

import pyproj
import streamlit as st
from editor.common import PAGES, _activity, _heading, _show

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
        f"EPSG:{i.code}": (
            i.name,
            (i.area_of_use.name if i.area_of_use else None) or "not recorded",
        )
        for i in sorted(infos, key=lambda i: int(i.code))
        if not i.deprecated
    }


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
