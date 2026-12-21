"""Executive Dashboard, Employee Master, Payroll Register, Attendance Management."""
from __future__ import annotations

import numpy as np
import pandas as pd
import streamlit as st

import pais_analytics as an
import pais_charts as charts
import pais_services as services
import ui_state as state
import ui_theme as theme


def _need_data(data: dict, *kinds: str) -> bool:
    missing = [k for k in kinds if not an.has_data(data, k)]
    if missing:
        theme.empty_state("Required data not loaded: " + ", ".join(k.replace("_", " ") for k in missing) + ".")
        return False
    return True


# ----------------------------------------------------------------------------------------
def dashboard(f: dict):
    theme.page_header("Executive Dashboard", "Payroll cost, controls and exposure - every figure is calculated from imported data and responds to the filters")
    data = state.bundle()
    if not an.has_data(data, "payroll_register"):
        theme.empty_state("No payroll register loaded.")
        return
    rules = state.rules()
    fd = state.filtered(data, f)
    view = state.view(f)
    exc = state.filter_exceptions(state.exceptions(), f, data)
    k = an.headline_kpis(fd, view, exc if len(exc) else None)
    audit_run = len(state.exceptions()) > 0
    theme.kpi_row([
        ("Headcount (latest)", f"{k['headcount']:,}" if k["headcount"] is not None else None, f"period {k['latest_period']}" if k["latest_period"] else ""),
        ("Gross payroll (latest)", theme.money(k["latest_gross"]), "month"),
        ("Total employer cost", theme.money(k["total_cost"]), "selected periods"),
        ("Overtime paid", theme.money(k["ot_cost"]), "from payroll register"),
        ("Open exceptions", f"{k['open_exceptions']:,}" if k["open_exceptions"] is not None else ("run audit" if not audit_run else "0"),
         "pending + verified", "red" if k["open_exceptions"] else ""),
        ("Open exposure", theme.money(k["open_exposure"]), "see Financial Impact", "amber" if k["open_exposure"] else ""),
    ])
    st.write("")
    t1, t2, t3, t4 = st.tabs(["Cost & headcount", "Overtime & CTC", "Controls & exposure", "Budget"])
    periods = sorted(view["period"].unique()) if len(view) else []
    with t1:
        c1, c2 = st.columns(2)
        c1.plotly_chart(charts.monthly_cost_chart(view), width="stretch", key="d_mc")
        c2.plotly_chart(charts.headcount_vs_cost(view), width="stretch", key="d_hc")
        c3, c4 = st.columns(2)
        c3.plotly_chart(charts.dept_payroll_chart(view), width="stretch", key="d_dp")
        if len(periods) >= 2:
            a, b = st.columns(2)
            p1 = a.selectbox("Bridge from", periods, index=len(periods) - 2, key="d_bf")
            p2 = b.selectbox("Bridge to", periods, index=len(periods) - 1, key="d_bt")
            c4.plotly_chart(charts.variance_bridge_chart(an.variance_bridge(view, p1, p2) if p1 != p2 else None), width="stretch", key="d_vb")
        else:
            c4.plotly_chart(charts.variance_bridge_chart(None), width="stretch", key="d_vb")
    with t2:
        fr = an.overtime_frame(fd, rules, view)
        c1, c2 = st.columns(2)
        c1.plotly_chart(charts.overtime_trend_chart(an.overtime_monthly(fr)), width="stretch", key="d_ot")
        ct = an.ctc_table(fd, rules)
        c2.plotly_chart(charts.ctc_composition_chart(an.ctc_composition(ct)), width="stretch", key="d_ctc")
        st.plotly_chart(charts.salary_band_chart(ct), width="stretch", key="d_band")
    with t3:
        c1, c2 = st.columns(2)
        c1.plotly_chart(charts.leakage_by_rule(exc), width="stretch", key="d_leak")
        c2.plotly_chart(charts.severity_chart(exc), width="stretch", key="d_sev")
        if not audit_run:
            theme.note("The audit has not been run yet. Use 'Audit Exception Center' to run it - these charts stay empty rather than showing invented values.")
    with t4:
        bud = services.get_budgets(state.engine())
        bva = an.budget_vs_actual(view, bud)
        st.plotly_chart(charts.budget_vs_actual_chart(bva), width="stretch", key="d_bva")
        if not bud:
            theme.note("No department budgets are configured. Add them under Settings → Budgets (they are your numbers, not defaults).")


# ----------------------------------------------------------------------------------------
def employee_master(f: dict):
    theme.page_header("Employee Master Management", "Headcount structure, status and data completeness")
    data = state.bundle()
    if not _need_data(data, "employee_master"):
        return
    fd = state.filtered(data, f)
    m = fd["employee_master"]
    if len(m) == 0:
        theme.empty_state("No employees match the filters.", "Clear the department / grade / employee filters in the sidebar.")
        return
    dim = an.employee_dim(fd)
    exited = int((dim["employee_status"] == "exited").sum())
    dup = int(m["employee_id"].duplicated().sum())
    theme.kpi_row([("Employees (unique IDs)", f"{m['employee_id'].nunique():,}"), ("Active", f"{int((dim['employee_status'] == 'active').sum()):,}", "", "green"),
                   ("Exited", f"{exited:,}", "", "amber" if exited else ""), ("Duplicate ID rows", f"{dup:,}", "", "red" if dup else "green"),
                   ("Departments", f"{m['department'].nunique():,}")])
    st.write("")
    c1, c2 = st.columns(2)
    hc = m.drop_duplicates("employee_id").groupby("department").size().reset_index(name="employees").sort_values("employees")
    import plotly.graph_objects as go
    fig = go.Figure(go.Bar(y=hc["department"], x=hc["employees"], orientation="h", marker_color=charts.TEAL))
    c1.plotly_chart(charts._base(fig, "Headcount by department", 320), width="stretch", key="em_hc")
    if "grade" in m and m["grade"].notna().any():
        g = m.drop_duplicates("employee_id").groupby("grade").size().reset_index(name="employees")
        fig2 = go.Figure(go.Bar(x=g["grade"], y=g["employees"], marker_color="#38BDF8"))
        c2.plotly_chart(charts._base(fig2, "Headcount by grade", 320), width="stretch", key="em_gr")
    show_names = state.can("view_names")
    cols = ["employee_id", "employee_name", "department", "grade", "designation", "manager", "location", "join_date", "exit_date", "last_working_date", "status"]
    if show_names:
        cols += ["pan_masked", "bank_account_masked"]
    df = m[[c for c in cols if c in m.columns]].copy()
    if not show_names:
        df = df.drop(columns=["employee_name"], errors="ignore")
        st.caption("Names, PAN and bank details are hidden for your role.")
    else:
        st.caption("PAN and bank account numbers are stored only masked (last 4 visible).")
    for c in ("join_date", "exit_date", "last_working_date"):
        if c in df:
            df[c] = df[c].dt.strftime("%Y-%m-%d")
    theme.table(df, "em_tbl", 460)


# ----------------------------------------------------------------------------------------
def payroll_register(f: dict):
    theme.page_header("Payroll Register", "Line-level payroll with employer cost, statutory contributions and master-data linkage")
    data = state.bundle()
    if not _need_data(data, "payroll_register"):
        return
    view = state.view(f)
    if len(view) == 0:
        theme.empty_state("No payroll rows match the filters.", "Widen the period range or clear the other filters.")
        return
    mc = an.monthly_cost(view)
    theme.kpi_row([("Payroll lines", f"{len(view):,}"), ("Gross pay", theme.money(view["gross_pay"].sum())), ("Net pay", theme.money(view["net_pay"].sum()) if view["net_pay"].notna().any() else None),
                   ("Employer cost (PF/ESI/gratuity)", theme.money(mc["employer_cost"].sum())), ("Total cost", theme.money(view["total_cost"].sum())),
                   ("Not in master", f"{int((~view['in_master']).sum()):,}", "payroll lines", "red" if (~view["in_master"]).any() else "green")])
    st.write("")
    st.plotly_chart(charts.monthly_cost_chart(view), width="stretch", key="pr_mc")
    cols = ["employee_id", "department", "grade", "period", "paid_days", "basic", "hra", "allowances", "bonus", "overtime_pay", "other_earnings", "gross_pay",
            "pf_employee", "esi_employee", "professional_tax", "tds", "other_deductions", "net_pay", "employer_pf_final", "employer_esi_final", "gratuity_provision", "total_cost"]
    df = view[[c for c in cols if c in view.columns]].rename(columns={"employer_pf_final": "employer_pf", "employer_esi_final": "employer_esi"})
    if state.can("view_names"):
        dim = an.employee_dim(data)
        df.insert(1, "employee_name", df["employee_id"].map(dim["employee_name"]))
    st.caption("Employer PF / ESI shown are the register values, or statutory calculations (Settings rates) where the register has none. Gratuity is a provision at the configured % of basic.")
    mcols = tuple(c for c in df.columns if df[c].dtype.kind == "f")
    theme.table(df, "pr_tbl", 480, money_cols=mcols)
    st.markdown("##### Department × month gross pay")
    pv = view.pivot_table(index="department", columns="period", values="gross_pay", aggfunc="sum", margins=True, margins_name="Total").reset_index()
    st.dataframe(pv, width="stretch", hide_index=True)


# ----------------------------------------------------------------------------------------
def attendance(f: dict):
    theme.page_header("Attendance Management", "Attendance patterns, absence and reconciliation to paid days")
    data = state.bundle()
    if not _need_data(data, "attendance"):
        return
    fd = state.filtered(data, f)
    att = fd["attendance"].copy()
    if len(att) == 0:
        theme.empty_state("No attendance rows match the filters.")
        return
    dim = an.employee_dim(data)
    att["department"] = att["employee_id"].map(dim["department"]).fillna("Unmapped") if len(dim) else "Unmapped"
    att["absent_days"] = an.absence_days(att)
    att["cal"] = att["calendar_days"].where(att["calendar_days"].notna(), att["period"].map(an.days_in))
    working = att["cal"] - att["weekly_off_holidays"].fillna(0)
    absence_rate = 100 * att["absent_days"].sum() / working.sum() if working.sum() else None
    theme.kpi_row([("Attendance rows", f"{len(att):,}"), ("Employees", f"{att['employee_id'].nunique():,}"),
                   ("LOP / absent days", f"{att['absent_days'].sum():,.0f}"), ("Absence rate", f"{absence_rate:.2f}%" if absence_rate is not None else None, "of working days"),
                   ("Paid leave days", f"{att['paid_leave'].sum():,.0f}" if att["paid_leave"].notna().any() else None)])
    st.write("")
    import plotly.graph_objects as go
    c1, c2 = st.columns(2)
    m = att.groupby("period", as_index=False)["absent_days"].sum()
    c1.plotly_chart(charts._base(go.Figure(go.Bar(x=m["period"], y=m["absent_days"], marker_color=charts.AMBER)).update_yaxes(title="Days"), "Absent / LOP days by month", 320), width="stretch", key="at_m")
    d = att.groupby("department", as_index=False)["absent_days"].sum().sort_values("absent_days")
    c2.plotly_chart(charts._base(go.Figure(go.Bar(y=d["department"], x=d["absent_days"], orientation="h", marker_color=charts.TEAL)), "Absent / LOP days by department", 320), width="stretch", key="at_d")
    st.markdown("##### Payroll paid days versus attendance")
    pay = state.view(f)
    if len(pay) and att["lop_days"].notna().any():
        a = att.copy()
        a["att_paid_days"] = np.where(a["lop_days"].notna(), a["cal"] - a["lop_days"], a["days_present"].fillna(0) + a["paid_leave"].fillna(0) + a["weekly_off_holidays"].fillna(0))
        mm = pay[pay["dup_seq"] == 0][["employee_id", "period", "paid_days"]].merge(a.drop_duplicates(["employee_id", "period"])[["employee_id", "period", "att_paid_days", "department"]],
                                                                                    on=["employee_id", "period"], how="outer", indicator=True)
        mm["difference"] = mm["paid_days"] - mm["att_paid_days"]
        tol = state.rules()["attendance_tolerance_days"]
        bad = mm[(mm["difference"].abs() > tol) | (mm["_merge"] != "both")].copy()
        bad["issue"] = bad["_merge"].map({"left_only": "paid, no attendance row", "right_only": "attendance row, not paid", "both": "paid days differ"})
        st.caption(f"{len(bad)} employee-month(s) differ by more than {tol:g} day(s) or exist in only one register. Full reconciliation with financial impact: Payroll Reconciliation.")
        theme.table(bad.drop(columns="_merge"), "at_rec", 300)
    else:
        theme.note("Load the payroll register and an attendance register with 'LOP days' to compare paid days.")
    show = att.drop(columns=["cal", "_row_id", "_source"], errors="ignore")
    with st.expander("Attendance register rows"):
        theme.table(show, "at_tbl", 380)
