"""PAYROLL INTELLIGENCE & AUDIT SYSTEM - Streamlit entry point.

Run:  streamlit run app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import streamlit as st

st.set_page_config(page_title="Payroll Intelligence & Audit System", page_icon="🛡️", layout="wide", initial_sidebar_state="expanded")

try:
    import pais_services as services
    import ui_page_analytics as page_analytics
    import ui_page_core as page_core
    import ui_page_data as page_data
    import ui_page_ops as page_ops
    import ui_state as state
    import ui_theme as theme
except ModuleNotFoundError as _e:  # hosted platforms redact tracebacks, so say plainly what is missing
    _root = Path(__file__).resolve().parent
    st.error(f"Startup failed: Python module **`{_e.name}`** was not found.")
    if str(_e.name).startswith(("pais_", "ui_")):
        st.write("A project file is missing. All `pais_*.py` and `ui_*.py` files must be in the SAME folder as `app.py`.")
    else:
        st.write("A dependency is not installed. Make sure `requirements.txt` is next to `app.py` and the platform finished installing it.")
    st.write("Files found next to app.py:", sorted(p.name for p in _root.iterdir()))
    st.stop()

PAGES = {
    "Executive Dashboard": (page_core.dashboard, True),
    "Employee Master": (page_core.employee_master, True),
    "Payroll Register": (page_core.payroll_register, True),
    "Attendance": (page_core.attendance, True),
    "Overtime Intelligence": (page_analytics.overtime, True),
    "CTC Analysis": (page_analytics.ctc, True),
    "Payroll Reconciliation": (page_analytics.reconciliation, True),
    "Fraud & Anomaly": (page_analytics.fraud, True),
    "Statutory Compliance": (page_analytics.statutory_page, True),
    "Audit Exception Center": (page_ops.exception_center, True),
    "Financial Impact": (page_analytics.financial_impact, True),
    "Management Reports": (page_ops.reports_page, True),
    "Data Hub": (page_data.render, False),
    "Settings & Audit Trail": (page_ops.settings_page, False),
}


def login():
    theme.inject()
    _, mid, _ = st.columns([1, 1.1, 1])
    with mid:
        st.write("")
        st.write("")
        st.markdown('<div class="pais-brand">PAYROLL INTELLIGENCE & AUDIT SYSTEM</div><div class="pais-title">Sign in</div><div class="pais-sub">Financial-control terminal</div>', unsafe_allow_html=True)
        eng, creds = state.get_engine_and_creds()
        with st.form("login"):
            u = st.text_input("Username")
            p = st.text_input("Password", type="password")
            if st.form_submit_button("Sign in", type="primary", width="stretch"):
                user, err = services.authenticate(eng, u, p)
                if user:
                    st.session_state["user"] = user
                    st.rerun()
                else:
                    st.error(err)
        import pais_config as config
        if (config.data_dir() / "FIRST_RUN_CREDENTIALS.txt").exists():
            st.info("First run: initial passwords for the admin, hr, finance and auditor accounts were generated and saved in "
                    f"`{config.data_dir() / 'FIRST_RUN_CREDENTIALS.txt'}`. Change them after signing in, then delete that file.")


def main():
    if not state.user():
        login()
        return
    theme.inject()
    u = state.user()
    data = state.bundle()
    with st.sidebar:
        st.markdown('<div class="pais-brand">PAYROLL INTELLIGENCE<br>& AUDIT SYSTEM</div>', unsafe_allow_html=True)
        st.caption(f"{u['full_name'] or u['username']} · {u['role']}")
        page = st.radio("Navigate", list(PAGES), key="nav", label_visibility="collapsed")
        st.divider()
    fn, uses_filters = PAGES[page]
    f = state.filter_sidebar(data) if uses_filters else {}
    with st.sidebar:
        if uses_filters and st.button("Clear filters", key="clr", width="stretch"):
            state.clear_filters()
            st.rerun()
        st.divider()
        if st.button("Sign out", key="signout", width="stretch"):
            import pais_db as db
            db.log_audit(state.engine(), u["username"], u["role"], "logout", "auth", {})
            st.session_state.clear()
            st.rerun()
    if u.get("must_change_password") and page != "Settings & Audit Trail":
        st.warning("You are using an initial password. Open **Settings & Audit Trail → My account** and change it.")
    if page not in ("Data Hub", "Settings & Audit Trail") and not state.can("view_dashboards"):
        st.error("Access denied.")
        return
    try:
        if page == "Data Hub":
            fn()
        else:
            fn(f)
    except services.PermissionDenied as e:
        st.error(str(e))
    except Exception as e:  # never show a raw traceback to business users; log it for support
        from pais_logging_setup import get_logger
        get_logger("pais.ui").exception("Unhandled error on page %s", page)
        st.error(f"Something went wrong on this page: {type(e).__name__}: {e}. Details were written to the application log.")


main()
