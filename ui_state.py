"""Session state, cached data loading and the global filter bar."""
from __future__ import annotations

import pandas as pd
import streamlit as st

import pais_analytics as an
import pais_db as db
import pais_security as security
import pais_services as services


@st.cache_resource(show_spinner=False)
def get_engine_and_creds():
    engine, creds = services.init_system()
    return engine, creds


def engine():
    return get_engine_and_creds()[0]


def user() -> dict | None:
    return st.session_state.get("user")


def can(permission: str) -> bool:
    u = user()
    return bool(u) and security.can(u["role"], permission)


def require_perm(permission: str, message: str | None = None) -> bool:
    if can(permission):
        return True
    st.warning(message or f"Your role ({user()['role'] if user() else 'none'}) does not have access to this function.")
    return False


@st.cache_data(show_spinner="Loading data…", max_entries=4)
def _load_bundle(version: int):
    eng = engine()
    return services.load_data(eng)


def bundle() -> dict:
    return _load_bundle(db.data_version(engine()))


@st.cache_data(show_spinner=False, max_entries=4)
def _exceptions(version: int) -> pd.DataFrame:
    return services.load_exceptions(engine())


def exceptions() -> pd.DataFrame:
    return _exceptions(db.data_version(engine()))


def rules() -> dict:
    return services.get_rules(engine())


def filters_from_session() -> dict:
    return {k: st.session_state.get(f"flt_{k}") for k in ("period_from", "period_to", "departments", "grades", "employees")}


def clear_filters():
    for k in ("period_from", "period_to", "departments", "grades", "employees"):
        st.session_state[f"flt_{k}"] = None if k.startswith("period") else []


def filter_sidebar(data: dict) -> dict:
    """Render the global filters; returns the active filter dict (empty selections = no restriction)."""
    opts = an.filter_options(data)
    st.sidebar.markdown("**FILTERS**")
    if not opts["periods"]:
        st.sidebar.caption("Filters appear once payroll, attendance or overtime data is loaded.")
        return {}
    ps = opts["periods"]
    c1, c2 = st.sidebar.columns(2)
    pf = c1.selectbox("From", ps, index=0, key="flt_period_from")
    pt = c2.selectbox("To", ps, index=len(ps) - 1, key="flt_period_to")
    if pf > pt:
        st.sidebar.error("'From' is after 'To'; the range is swapped.")
        pf, pt = pt, pf
    depts = st.sidebar.multiselect("Department", opts["departments"], key="flt_departments")
    grades = st.sidebar.multiselect("Grade", opts["grades"], key="flt_grades")
    emps = st.sidebar.multiselect("Employee ID", opts["employees"], key="flt_employees")
    return {"period_from": pf, "period_to": pt, "departments": depts, "grades": grades, "employees": emps}


def active_filter_text(f: dict) -> dict:
    return {"Period": f"{f.get('period_from')} to {f.get('period_to')}" if f.get("period_from") else None, "Department": f.get("departments"),
            "Grade": f.get("grades"), "Employee": f.get("employees")}


def filtered(data: dict, f: dict) -> dict:
    return an.apply_filters(data, f)


# ----------------------------------------------------------------------------------------
# Filtered, cached views (keyed on data version + filter selection)
# ----------------------------------------------------------------------------------------
import json


def _fkey(f: dict) -> str:
    return json.dumps(f or {}, sort_keys=True, default=str)


@st.cache_data(show_spinner=False, max_entries=16)
def _view(version: int, fkey: str) -> pd.DataFrame:
    f = json.loads(fkey)
    fd = an.apply_filters(_load_bundle(version), f)
    return an.payroll_view(fd, services.get_rules(engine()))


def view(f: dict) -> pd.DataFrame:
    return _view(db.data_version(engine()), _fkey(f))


def filter_exceptions(exc: pd.DataFrame, f: dict, data: dict) -> pd.DataFrame:
    """Apply the global filters to the exception list (period '—' means not period specific and is kept)."""
    if exc is None or len(exc) == 0 or not f:
        return exc
    out = exc.copy()
    if f.get("period_from"):
        out = out[(out["period"] == "—") | (out["period"] >= f["period_from"])]
    if f.get("period_to"):
        out = out[(out["period"] == "—") | (out["period"] <= f["period_to"])]
    if f.get("departments"):
        out = out[out["department"].isin(f["departments"])]
    if f.get("employees"):
        out = out[out["employee_id"].isin(f["employees"])]
    if f.get("grades"):
        dim = an.employee_dim(data)
        g = out["employee_id"].map(dim["grade"]) if "grade" in dim else pd.Series(index=out.index, dtype=object)
        out = out[g.isin(f["grades"])]
    return out
