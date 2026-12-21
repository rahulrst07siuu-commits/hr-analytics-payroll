"""Headless UI tests with Streamlit's AppTest: every page renders without errors and the sidebar filters change what is displayed."""
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import pais_services as services
from conftest import ADMIN

APP = str(Path(__file__).resolve().parent / "app.py")
PAGES = ["Executive Dashboard", "Employee Master", "Payroll Register", "Attendance", "Overtime Intelligence", "CTC Analysis", "Payroll Reconciliation",
         "Fraud & Anomaly", "Statutory Compliance", "Audit Exception Center", "Financial Impact", "Management Reports", "Data Hub", "Settings & Audit Trail"]


@pytest.fixture(autouse=True)
def _fresh_streamlit_caches():
    import streamlit as st
    st.cache_resource.clear()
    st.cache_data.clear()
    yield
    st.cache_resource.clear()
    st.cache_data.clear()


def app(page, user=ADMIN):
    at = AppTest.from_file(APP, default_timeout=180)
    at.session_state["user"] = dict(user)
    at.session_state["nav"] = page
    return at


def charts_sig(at):
    """Serialised specs of every chart on the page (Plotly 7 binary-encodes arrays, so compare whole specs)."""
    return [c.proto.spec for c in at.get("plotly_chart")]


def test_login_screen_rejects_bad_credentials(datadir):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    at.text_input[0].set_value("admin")
    at.text_input[1].set_value("wrong-password")
    at.button[0].click().run()
    assert any("Invalid username or password" in e.value for e in at.error)


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_with_data(loaded, page):
    at = app(page)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_with_no_data(engine, page):
    at = app(page)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]


def test_filters_change_dashboard_charts(loaded):
    at = app("Executive Dashboard")
    at.run()
    base = charts_sig(at)
    assert len(base) == 10 and all(len(x) > 200 for x in base)
    at.sidebar.multiselect(key="flt_departments").select("Production").run()
    assert not at.exception
    dept = charts_sig(at)
    assert dept != base and sum(a != b for a, b in zip(base, dept)) >= 5      # most charts respond to a department filter
    at.sidebar.multiselect(key="flt_departments").unselect("Production").run()
    assert charts_sig(at) == base                                            # clearing the filter restores the original charts
    at.sidebar.selectbox(key="flt_period_from").select("2025-08").run()
    assert charts_sig(at) != base
    at.sidebar.selectbox(key="flt_period_from").select("2025-04").run()
    at.sidebar.multiselect(key="flt_grades").select("G5").run()
    assert charts_sig(at) != base


def test_filters_change_tables_on_payroll_page(loaded):
    at = app("Payroll Register")
    at.run()
    full = len(at.dataframe[0].value)
    at.sidebar.multiselect(key="flt_employees").select("E1001").run()
    assert len(at.dataframe[0].value) < full


def test_role_restrictions_in_ui(loaded):
    hr = {"username": "hr", "role": "HR", "full_name": "HR", "must_change_password": False}
    at = app("Employee Master", hr)
    at.run()
    assert not at.exception
    at = app("Management Reports", hr)
    at.run()
    assert any("does not have access" in w.value for w in at.warning)
    fin = {"username": "finance", "role": "Finance", "full_name": "F", "must_change_password": False}
    at = app("Employee Master", fin)
    at.run()
    shown = [c for df in at.dataframe for c in df.value.columns]
    assert "employee_name" not in shown and "pan_masked" not in shown and "bank_account_masked" not in shown
