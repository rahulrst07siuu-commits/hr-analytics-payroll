"""Overtime Intelligence, CTC Analysis, Payroll Reconciliation, Fraud & Anomaly, Statutory Compliance, Financial Impact."""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import pais_analytics as an
import pais_anomaly as anomaly
import pais_audit_engine as audit_engine
import pais_charts as charts
import pais_services as services
import pais_statutory as statutory
from pais_utils import fmt_inr
import ui_state as state
import ui_theme as theme
from ui_page_core import _need_data


# ----------------------------------------------------------------------------------------
def overtime(f: dict):
    theme.page_header("Overtime Intelligence", "Hours, cost, concentration and links to absenteeism and attrition")
    data = state.bundle()
    if not (an.has_data(data, "overtime") or (an.has_data(data, "payroll_register") and state.view(f)["overtime_pay"].fillna(0).sum() > 0)):
        theme.empty_state("No overtime data: load an Overtime Register or a payroll register with an overtime pay column.")
        return
    rules = state.rules()
    fd = state.filtered(data, f)
    view = state.view(f)
    fr = an.overtime_frame(fd, rules, view)
    if len(fr) == 0:
        theme.empty_state("No overtime rows match the filters.")
        return
    summ = an.overtime_summary(fr, view)
    bd = an.flag_high_overtime_departments(an.overtime_by_department(fr, view), summ, rules)
    theme.kpi_row([("Total overtime hours", f"{summ['total_hours']:,.0f}"), ("Overtime cost", theme.money(summ["total_cost"])),
                   ("% of gross payroll", f"{summ['pct_of_payroll']:.2f}%" if summ["pct_of_payroll"] is not None else None, "needs payroll register"),
                   ("Employees with overtime", f"{fr.loc[fr['ot_hours'] > 0, 'employee_id'].nunique():,}"),
                   ("High-cost departments", f"{int(bd['high_overtime'].sum())}", f"≥ {rules['high_overtime_ratio_vs_company']:g}× company ratio", "red" if bd["high_overtime"].any() else "green")])
    st.write("")
    basis = fr[fr["ot_hours"] > 0]["cost_basis"].value_counts().to_dict() if (fr["ot_hours"] > 0).any() else {}
    if basis:
        st.caption("Cost basis: " + "; ".join(f"{n} rows from {b}" for b, n in basis.items()) +
                   f". Where cost is computed it uses basic ÷ (days × {rules['standard_hours_per_day']:g}h) × {rules['overtime_multiplier']:g}.")
    t1, t2, t3, t4, t5, t6 = st.tabs(["Department", "Manager", "Employee", "Trend", "vs Absenteeism", "vs Exits"])
    with t1:
        c1, c2 = st.columns([3, 2])
        c1.plotly_chart(charts.ot_department_chart(bd), width="stretch", key="ot_d")
        with c2:
            hi = bd[bd["high_overtime"]]
            if len(hi):
                st.markdown("**Unusually high overtime cost**")
                for r in hi.itertuples():
                    st.markdown(f"- **{r.department}**: {r.ot_pct_of_payroll:.2f}% of its payroll - {r.ratio_vs_company:.1f}× the company ratio ({summ['pct_of_payroll']:.2f}%)")
            else:
                st.success("No department exceeds the configured ratio versus the company overtime %.")
        theme.table(bd, "ot_dt", 300, money_cols=("ot_cost", "payroll_gross"), pct_cols=("ot_pct_of_payroll", "ratio_vs_company"), search=False)
    with t2:
        theme.table(an.overtime_by_manager(fr, view), "ot_m", 380, money_cols=("ot_cost", "payroll_gross"), pct_cols=("ot_pct_of_payroll",))
    with t3:
        emp = an.overtime_by_employee(fr)
        lim = rules["overtime_monthly_limit_hours"]
        emp["breach_months"] = emp["employee_id"].map(fr[fr["ot_hours"] > lim].groupby("employee_id").size()).fillna(0).astype(int)
        st.caption(f"'breach_months' counts months above the {lim:g}-hour limit (Settings).")
        theme.table(emp, "ot_e", 420, money_cols=("ot_cost",))
    with t4:
        st.plotly_chart(charts.overtime_trend_chart(an.overtime_monthly(fr)), width="stretch", key="ot_tr")
    with t5:
        m, corr = an.overtime_vs_absenteeism(fd, fr)
        if len(m) == 0:
            theme.note("Needs an attendance register with LOP / absence information.")
        else:
            st.plotly_chart(charts.scatter_chart(m, "ot_hours", "absent_days", "Overtime hours vs absent days (employee level)", "employee_id"), width="stretch", key="ot_ab")
            st.metric("Correlation coefficient", f"{corr:.2f}" if corr is not None else "n/a", help="Pearson correlation across employees; needs ≥5 employees with variation. Correlation is not causation.")
    with t6:
        ex = an.overtime_vs_exits(fd, fr, f)
        if len(ex) == 0 or ex["exits"].sum() == 0 and not an.has_data(fd, "employee_master"):
            theme.note("Needs an employee master with exit dates.")
        else:
            st.plotly_chart(charts.scatter_chart(ex, "ot_hours_per_employee", "attrition_pct", "Overtime per employee vs attrition % (department)", "department"), width="stretch", key="ot_ex")
            theme.table(ex, "ot_ex_t", 260, pct_cols=("attrition_pct", "ot_hours_per_employee"), search=False)
            st.caption("Attrition % = exited employees ÷ employees with overtime/payroll rows in the department. Small departments produce volatile percentages.")


# ----------------------------------------------------------------------------------------
def ctc(f: dict):
    theme.page_header("CTC Analysis", "Cost to company, component build-up, budget versus actual, salary bands and compa-ratio")
    data = state.bundle()
    if not _need_data(data, "salary_structure"):
        return
    rules = state.rules()
    fd = state.filtered(data, f)
    ct = an.ctc_table(fd, rules)
    view = state.view(f)
    if len(ct) == 0:
        theme.empty_state("No salary structures match the filters.")
        return
    actual = float(view["total_cost"].sum()) if len(view) else None
    theme.kpi_row([("Annual CTC (sum)", theme.money(ct["annual_ctc"].sum()), f"{len(ct)} employees"), ("Monthly CTC", theme.money(ct["monthly_ctc"].sum())),
                   ("Basic (monthly)", theme.money(ct["basic"].sum()) if ct["basic"].notna().any() else None), ("HRA (monthly)", theme.money(ct["hra"].sum()) if ct["hra"].notna().any() else None),
                   ("Allowances (monthly)", theme.money(ct["allowances"].sum()) if ct["allowances"].notna().any() else None)])
    st.write("")
    theme.kpi_row([("Employer PF (monthly)", theme.money(ct["employer_pf"].sum()) if ct["employer_pf"].notna().any() else None, f"{rules['pf_employer_rate']:g}% · ceiling ₹{rules['pf_wage_ceiling']:,.0f}"),
                   ("Employer ESI (monthly)", theme.money(ct["employer_esi"].sum()) if ct["employer_esi"].notna().any() else None, f"{rules['esi_employer_rate']:g}% where gross ≤ ₹{rules['esi_wage_ceiling']:,.0f}"),
                   ("Gratuity provision (monthly)", theme.money(ct["gratuity_provision"].sum()) if ct["gratuity_provision"].notna().any() else None, f"{rules['gratuity_pct_of_basic']:g}% of basic"),
                   ("Variable pay (annual)", theme.money(ct["variable_annual"].sum())), ("Actual payroll cost", theme.money(actual), "selected periods, from register")])
    st.write("")
    t1, t2, t3, t4 = st.tabs(["Composition & budget", "Salary bands", "Compa-ratio", "Employee CTC"])
    with t1:
        c1, c2 = st.columns(2)
        c1.plotly_chart(charts.ctc_composition_chart(an.ctc_composition(ct)), width="stretch", key="ctc_comp")
        bva = an.ctc_budget_vs_actual(view)
        c2.plotly_chart(charts.budget_vs_actual_chart(bva.rename(columns={}) if len(bva) else bva), width="stretch", key="ctc_bva")
        st.caption("Budget CTC = annual CTC from the salary structure ÷ 12, prorated for paid days (effective-dated). Actual = gross pay + employer PF/ESI + gratuity provision. "
                   "Annual variable pay in CTC is not paid monthly, so the monthly budget excludes nothing and a small positive variance can be bonus-related.")
        if len(bva):
            b = bva.groupby("department", as_index=False)[["budget_ctc", "actual_cost", "variance"]].sum()
            b["variance_pct"] = 100 * b["variance"] / b["budget_ctc"]
            theme.table(b, "ctc_bt", 260, money_cols=("budget_ctc", "actual_cost", "variance"), pct_cols=("variance_pct",), search=False)
        budgets = services.get_budgets(state.engine())
        if budgets and len(view):
            st.markdown("##### Against management budgets (Settings)")
            bb = an.budget_vs_actual(view, budgets)
            if len(bb):
                st.plotly_chart(charts.budget_vs_actual_chart(bb), width="stretch", key="ctc_bud")
    with t2:
        st.plotly_chart(charts.salary_band_chart(ct), width="stretch", key="ctc_band")
        if (ct["band_position"] != "No band").any():
            out = ct[ct["band_position"].isin(["Below band", "Above band"])][["employee_id", "department", "grade", "annual_ctc", "band_min", "band_max", "band_position"]]
            st.markdown(f"**{len(out)} employee(s) outside their band**")
            theme.table(out, "ctc_out", 260, money_cols=("annual_ctc", "band_min", "band_max"))
        else:
            theme.note("Load Performance and Grade Data with band minimum / midpoint / maximum to enable band analysis.")
    with t3:
        st.plotly_chart(charts.compa_ratio_chart(ct), width="stretch", key="ctc_cr")
        if ct["compa_ratio"].notna().any():
            g = ct.groupby("grade", as_index=False).agg(employees=("employee_id", "count"), avg_compa_ratio=("compa_ratio", "mean"), min_cr=("compa_ratio", "min"), max_cr=("compa_ratio", "max"))
            theme.table(g, "ctc_cg", 240, search=False)
            st.caption("Compa-ratio = annual CTC ÷ band midpoint (1.00 = at midpoint).")
    with t4:
        show = ct.drop(columns=[c for c in ("variable_pay",) if c in ct])
        theme.table(show, "ctc_t", 460, money_cols=tuple(c for c in show.columns if show[c].dtype.kind == "f" and c != "compa_ratio"))


# ----------------------------------------------------------------------------------------
def _run(rid: str, fd: dict, rules: dict):
    try:
        return audit_engine.run_rule(rid, fd, rules), None
    except audit_engine.Skip as s:
        return None, str(s)


def reconciliation(f: dict):
    theme.page_header("Payroll Reconciliation", "Live reconciliation of the filtered records - attendance, structure, CTC, paid days and arithmetic integrity")
    data = state.bundle()
    if not _need_data(data, "payroll_register"):
        return
    rules = state.rules()
    fd = state.filtered(data, f)
    view = state.view(f)
    t = st.tabs(["Arithmetic integrity", "Attendance", "Salary structure", "CTC", "Paid days", "Salary variation"])
    with t[0]:
        v = view[view["dup_seq"] == 0].copy()
        comps = v[["basic", "hra", "allowances", "bonus", "overtime_pay", "other_earnings"]].fillna(0).sum(axis=1)
        has_comp = v[["basic", "hra", "allowances"]].notna().any(axis=1)
        v["gross_diff"] = np.where(has_comp, v["gross_pay"] - comps, np.nan)
        ded = v[["pf_employee", "esi_employee", "professional_tax", "tds", "other_deductions"]].fillna(0).sum(axis=1)
        v["net_diff"] = np.where(v["net_pay"].notna(), v["net_pay"] - (v["gross_pay"] - ded), np.nan)
        bad = v[(v["gross_diff"].abs() > 1) | (v["net_diff"].abs() > 1)]
        theme.kpi_row([("Lines checked", f"{len(v):,}"), ("Gross ≠ sum of components", f"{int((v['gross_diff'].abs() > 1).sum()):,}", "", "red" if (v["gross_diff"].abs() > 1).any() else "green"),
                       ("Net ≠ gross − deductions", f"{int((v['net_diff'].abs() > 1).sum()):,}", "", "red" if (v["net_diff"].abs() > 1).any() else "green")])
        st.write("")
        if len(bad):
            theme.table(bad[["employee_id", "department", "period", "gross_pay", "gross_diff", "net_pay", "net_diff"]], "rc_ar", 300, money_cols=("gross_pay", "gross_diff", "net_pay", "net_diff"))
        else:
            st.success("Every line's gross equals the sum of its components and net equals gross less deductions (±₹1).")
    for tab, rid, label in zip(t[1:], ["attendance_recon", "structure_mismatch", "ctc_recon", "paid_days", "salary_variation"],
                               ["attendance", "salary structure", "CTC", "paid days", "salary variation"]):
        with tab:
            res, why = _run(rid, fd, rules)
            if why:
                theme.note(f"Not run: {why}")
                continue
            if len(res) == 0:
                st.success(f"No {label} differences found in the selected records.")
                continue
            theme.kpi_row([("Differences", f"{len(res):,}"), ("Financial impact", theme.money(res["financial_impact"].sum()), "see impact type"),
                           ("Employees", f"{res['employee_id'].nunique():,}")])
            st.write("")
            theme.table(res[["employee_id", "department", "period", "severity", "financial_impact", "impact_type", "explanation", "calculation"]], f"rc_{rid}", 380, money_cols=("financial_impact",))


# ----------------------------------------------------------------------------------------
def fraud(f: dict):
    theme.page_header("Fraud & Anomaly Detection", "Indicators for human review - a flag is never a finding of wrongdoing")
    data = state.bundle()
    if not _need_data(data, "payroll_register"):
        return
    rules = state.rules()
    fd = state.filtered(data, f)
    view = state.view(f)
    theme.note("Deterministic indicators come from the audit rules. The statistical model below only ranks unusual employee-months for review; "
               "it does not conclude that anyone has committed fraud, and nothing is removed or changed.")
    st.write("")
    ind = [("duplicate_identifiers", "Duplicate employee / PAN / bank"), ("duplicate_salary", "Duplicate salary payments"), ("missing_employee", "Payments without a master record"),
           ("salary_after_exit", "Salary after exit"), ("unapproved_bonus", "Unapproved bonus")]
    cols = st.columns(len(ind))
    results = {}
    for c, (rid, lab) in zip(cols, ind):
        res, why = _run(rid, fd, rules)
        results[rid] = (res, why)
        c.markdown(theme.kpi(lab, "not run" if why else f"{len(res)}", theme.money(res["financial_impact"].sum()) + " impact" if (res is not None and len(res) and res["financial_impact"].sum()) else (why or ""),
                             "red" if (res is not None and len(res)) else ""), unsafe_allow_html=True)
    st.write("")
    t = st.tabs(["Indicator detail", "Statistical anomaly ranking", "Amount outliers", "Digit analysis"])
    with t[0]:
        for rid, lab in ind:
            res, why = results[rid]
            if res is not None and len(res):
                st.markdown(f"**{lab}**")
                theme.table(res[["employee_id", "department", "period", "severity", "financial_impact", "explanation"]], f"fr_{rid}", 240, money_cols=("financial_impact",), search=False)
    with t[1]:
        cont = st.slider("Share of employee-months to flag", 1, 10, 3, key="fr_cont") / 100
        if len(view) < 30:
            theme.note("Needs at least 30 payroll lines for a meaningful model.")
        else:
            an_df = anomaly.payroll_anomalies(view, contamination=cont)
            st.caption(f"IsolationForest on scale-free ratios (gross vs own median, bonus %, overtime %, paid-day ratio, department z-score). {len(an_df)} employee-month(s) flagged.")
            theme.table(an_df, "fr_ml", 380, money_cols=("gross_pay",), pct_cols=("anomaly_score",))
    with t[2]:
        z = st.slider("Robust z-score threshold", 2.0, 6.0, 3.5, 0.5, key="fr_z")
        o = anomaly.amount_outliers(view, z)
        st.caption("Gross pay compared with department peers in the same month (median / MAD). Outliers are listed, never removed.")
        theme.table(o, "fr_out", 300, money_cols=("gross_pay",), pct_cols=("robust_z",))
    with t[3]:
        b = anomaly.benford_first_digit(view["net_pay"] if view["net_pay"].notna().any() else view["gross_pay"])
        if len(b) == 0:
            theme.note("Needs at least 50 payments.")
        else:
            fig = go.Figure()
            fig.add_bar(x=b["digit"], y=b["observed_pct"], name="Observed", marker_color=charts.TEAL)
            fig.add_scatter(x=b["digit"], y=b["expected_pct"], name="Benford expected", mode="lines+markers", line=dict(color=charts.AMBER))
            fig.update_xaxes(dtick=1, title="First digit")
            st.plotly_chart(charts._base(fig, "First-digit distribution of net pay"), width="stretch", key="fr_bf")
            st.caption("Salaries are administered, so payroll amounts often deviate from Benford legitimately. Use it only as a prompt for questions.")


# ----------------------------------------------------------------------------------------
def statutory_page(f: dict):
    theme.page_header("Statutory Compliance", "PF and ESI recorded in payroll versus the configured statutory calculation")
    data = state.bundle()
    if not _need_data(data, "payroll_register"):
        return
    rules = state.rules()
    view = state.view(f)
    v = view[view["dup_seq"] == 0]
    if not (v["pf_employee"].notna().any() or v["esi_employee"].notna().any() or v["employer_pf"].notna().any()):
        theme.empty_state("The payroll register has no PF / ESI columns.", "Map PF (employee), ESI (employee) or employer contribution columns in the Data Hub.")
        return
    sc = statutory.statutory_check(v, rules)
    bad = sc[sc["non_compliant"]]
    tot = lambda a, b: (sc[a].sum(skipna=True), sc[b].sum(skipna=True))  # noqa: E731
    theme.kpi_row([("Lines checked", f"{len(sc):,}"), ("Non-compliant lines", f"{len(bad):,}", f"tolerance ₹{rules['statutory_tolerance_amount']:g}", "red" if len(bad) else "green"),
                   ("Employee PF recorded", theme.money(sc["pf_employee_recorded"].sum())), ("Employee PF expected", theme.money(sc["pf_employee_expected"].sum())),
                   ("Absolute variance", theme.money(bad["total_abs_variance"].sum()) if len(bad) else "₹0", "", "amber" if len(bad) else "green")])
    st.write("")
    theme.note(f"Rules in force: PF employee {rules['pf_employee_rate']:g}% / employer {rules['pf_employer_rate']:g}% of basic"
               + (f" capped at ₹{rules['pf_wage_ceiling']:,.0f}" if rules["pf_apply_ceiling"] else " (no wage ceiling)")
               + f"; ESI employee {rules['esi_employee_rate']:g}% / employer {rules['esi_employer_rate']:g}% where gross ≤ ₹{rules['esi_wage_ceiling']:,.0f}. "
                 "Rates and ceilings change - confirm them in Settings against current law before relying on results.")
    st.write("")
    m = sc.groupby("period", as_index=False)[["pf_employee_recorded", "pf_employee_expected"]].sum()
    fig = go.Figure()
    fig.add_bar(x=m["period"], y=m["pf_employee_recorded"], name="Recorded", marker_color=charts.TEAL)
    fig.add_bar(x=m["period"], y=m["pf_employee_expected"], name="Expected", marker_color=charts.GRID)
    fig.update_layout(barmode="group")
    st.plotly_chart(charts._base(fig, "Employee PF: recorded vs expected", 320), width="stretch", key="st_pf")
    if len(bad):
        st.markdown("**Lines with differences**")
        theme.table(bad.drop(columns=["non_compliant"]), "st_bad", 360, money_cols=tuple(c for c in bad.columns if bad[c].dtype.kind == "f"))
    else:
        st.success("All lines agree with the statutory calculation within tolerance.")
    with st.expander("All lines"):
        theme.table(sc, "st_all", 360, money_cols=tuple(c for c in sc.columns if sc[c].dtype.kind == "f"))


# ----------------------------------------------------------------------------------------
def financial_impact(f: dict):
    theme.page_header("Financial Impact Analysis", "Leakage, exposure and recovery - every amount traces back to its calculation")
    data = state.bundle()
    exc = state.filter_exceptions(state.exceptions(), f, data)
    if len(exc) == 0:
        theme.empty_state("No exceptions available.", "Run the audit in 'Audit Exception Center' first.")
        return
    act = exc[exc["active"]]
    s = services.exception_summary(act)
    rec = float(exc["recovered_amount"].fillna(0).sum())
    theme.kpi_row([("Estimated leakage", theme.money(s["leakage"]), "probable overpayment", "red"), ("Amount at risk (exposure)", theme.money(s["exposure"]), "to be verified", "amber"),
                   ("Possible underpayment", theme.money(s["underpayment"]), "employee may be owed"), ("Recovered to date", theme.money(rec), "", "green"),
                   ("Leakage still to recover", theme.money(max(s["leakage"] - rec, 0)), "leakage − recovered")])
    st.write("")
    theme.note("Leakage, exposure and underpayment are different things and are not added together. When two rules flag the same employee-month, "
               "the de-duplicated view below keeps the larger amount per impact type so the same money is not counted twice.")
    st.write("")
    c1, c2 = st.columns(2)
    c1.plotly_chart(charts.leakage_by_rule(act), width="stretch", key="fi_rule")
    d = act[act["impact_type"].isin(["leakage", "exposure"])].groupby("department", as_index=False)["financial_impact"].sum().sort_values("financial_impact")
    c2.plotly_chart(charts._base(go.Figure(go.Bar(y=d["department"], x=d["financial_impact"], orientation="h", marker_color=charts.RED)).update_xaxes(tickformat=",.2s"),
                                 "Leakage + exposure by department", 400), width="stretch", key="fi_dept")
    t1, t2, t3 = st.tabs(["Largest items", "De-duplicated view", "Calculation trace"])
    with t1:
        theme.table(act.sort_values("financial_impact", ascending=False)[["employee_id", "department", "period", "rule_name", "severity", "impact_type", "financial_impact", "status"]].head(100),
                    "fi_top", 380, money_cols=("financial_impact",))
    with t2:
        dd = audit_engine.dedup_impact(act)
        raw_t = act[act["impact_type"].isin(["leakage", "exposure", "underpayment"])]["financial_impact"].sum()
        st.metric("Double-counting removed", fmt_inr(raw_t - dd["financial_impact"].sum()))
        g = dd.groupby("impact_type", as_index=False)["financial_impact"].sum()
        theme.table(g, "fi_dd", 160, money_cols=("financial_impact",), search=False)
    with t3:
        st.caption("Each exception stores the inputs and arithmetic behind its financial impact.")
        theme.table(act[["employee_id", "period", "rule_name", "financial_impact", "calculation"]].sort_values("financial_impact", ascending=False), "fi_calc", 420, money_cols=("financial_impact",))
