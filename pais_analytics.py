"""Deterministic analytics: payroll view, filters, KPIs, overtime, CTC, bridges, budgets.

Every number shown in the UI or reports is produced by functions in this module (or in
audit_engine.py); there is no hard-coded KPI and no AI involvement in calculations.
"""
from __future__ import annotations

import calendar
from typing import Iterable

import numpy as np
import pandas as pd

import pais_schema as schema
import pais_statutory as statutory

KINDS = list(schema.DATASETS.keys())


# ----------------------------------------------------------------------------------------
# Basic structures
# ----------------------------------------------------------------------------------------
def empty_frame(kind: str) -> pd.DataFrame:
    cols = {}
    for name, spec in schema.fields(kind).items():
        if spec.get("pii"):
            cols[f"{name}_masked"] = pd.Series(dtype="object")
            cols[f"{name}_hash"] = pd.Series(dtype="object")
        elif spec["type"] == "number":
            cols[name] = pd.Series(dtype="float64")
        elif spec["type"] == "date":
            cols[name] = pd.Series(dtype="datetime64[ns]")
        else:
            cols[name] = pd.Series(dtype="object")
    cols["_row_id"] = pd.Series(dtype="int64")
    cols["_source"] = pd.Series(dtype="object")
    return pd.DataFrame(cols)


def empty_data() -> dict[str, pd.DataFrame]:
    return {k: empty_frame(k) for k in KINDS}


def has_data(data: dict, kind: str) -> bool:
    return kind in data and len(data[kind]) > 0


def period_start(p: str) -> pd.Timestamp:
    return pd.Timestamp(year=int(p[:4]), month=int(p[5:7]), day=1)


def period_end(p: str) -> pd.Timestamp:
    y, m = int(p[:4]), int(p[5:7])
    return pd.Timestamp(year=y, month=m, day=calendar.monthrange(y, m)[1])


def days_in(p: str) -> int:
    return calendar.monthrange(int(p[:4]), int(p[5:7]))[1]


def all_periods(data: dict) -> list[str]:
    ps: set[str] = set()
    for k in ("payroll_register", "attendance", "overtime", "bonus_register"):
        if has_data(data, k):
            ps |= set(data[k]["period"].dropna().astype(str))
    return sorted(ps)


# ----------------------------------------------------------------------------------------
# Employee dimension and payroll view
# ----------------------------------------------------------------------------------------
def employee_dim(data: dict) -> pd.DataFrame:
    """One row per employee_id (first record wins; duplicates are reported by the audit engine, never dropped from storage)."""
    m = data.get("employee_master", empty_frame("employee_master"))
    cols = ["employee_id", "employee_name", "department", "grade", "designation", "manager", "location", "join_date",
            "exit_date", "last_working_date", "status", "pan_hash", "bank_account_hash"]
    cols = [c for c in cols if c in m.columns]
    dim = m[cols].drop_duplicates("employee_id", keep="first").copy()
    perf = data.get("performance_grade")
    if perf is not None and len(perf):
        pe = perf[perf["employee_id"].notna() & perf["grade"].notna()].drop_duplicates("employee_id", keep="last")
        gmap = pe.set_index("employee_id")["grade"]
        if "grade" in dim:
            dim["grade"] = dim["grade"].where(dim["grade"].notna(), dim["employee_id"].map(gmap))
    dim["employee_status"] = dim["status"].map(lambda s: None if pd.isna(s) else ("exited" if any(
        w in str(s).lower() for w in ("resign", "exit", "terminat", "left", "inactive", "separat", "abscond", "relieved", "retire")) else "active"))
    dim["effective_exit"] = dim["last_working_date"].where(dim["last_working_date"].notna(), dim["exit_date"]) \
        if {"last_working_date", "exit_date"} <= set(dim.columns) else pd.NaT
    return dim.set_index("employee_id", drop=False)


def structure_latest(struct: pd.DataFrame) -> pd.DataFrame:
    if struct is None or len(struct) == 0:
        return empty_frame("salary_structure").set_index("employee_id", drop=False)
    s = struct.copy()
    s["_eff"] = s["effective_from"].fillna(pd.Timestamp("1900-01-01"))
    s = s.sort_values(["employee_id", "_eff", "_row_id"]).drop_duplicates("employee_id", keep="last")
    return s.set_index("employee_id", drop=False)


def attach_structure(pay: pd.DataFrame, struct: pd.DataFrame) -> pd.DataFrame:
    """Attach the salary-structure row effective on each payroll row's period end (columns prefixed s_)."""
    scols = ["annual_ctc", "basic", "hra", "allowances", "variable_pay", "effective_from"]
    out = pay.copy()
    for c in scols:
        out[f"s_{c}"] = np.nan if c != "effective_from" else pd.NaT
    if struct is None or len(struct) == 0 or len(pay) == 0:
        return out
    s = struct[["employee_id"] + scols].copy()
    s["_eff"] = s["effective_from"].fillna(pd.Timestamp("1900-01-01")).astype("datetime64[ns]")
    s = s.sort_values("_eff")
    left = out.drop(columns=[f"s_{c}" for c in scols]).copy()
    left["_pe"] = left["period_end"].astype("datetime64[ns]")
    left["_order"] = np.arange(len(left))
    left = left.sort_values("_pe")
    merged = pd.merge_asof(left, s.rename(columns={c: f"s_{c}" for c in scols}), left_on="_pe", right_on="_eff",
                           by="employee_id", direction="backward")
    merged = merged.sort_values("_order").drop(columns=["_pe", "_order", "_eff"])
    # employees whose first structure row starts after the period: fall back to their earliest structure
    miss = merged["s_annual_ctc"].isna() & merged["employee_id"].isin(s["employee_id"])
    if miss.any():
        first = s.sort_values("_eff").drop_duplicates("employee_id", keep="first").set_index("employee_id")
        for c in scols:
            merged.loc[miss, f"s_{c}"] = merged.loc[miss, "employee_id"].map(first[c])
    merged.index = out.index
    return merged


def payroll_view(data: dict, rules: dict, dedupe: bool = False) -> pd.DataFrame:
    """Payroll register enriched with employee attributes, calendar fields, statutory costs and total cost."""
    pay = data.get("payroll_register", empty_frame("payroll_register")).copy()
    if len(pay) == 0:
        for c in ("department", "grade", "manager", "cal_days", "fixed_pay", "per_day", "employer_pf_final", "employer_esi_final",
                  "gratuity_provision", "total_cost", "in_master", "period_start", "period_end", "dup_seq"):
            pay[c] = pd.Series(dtype="float64" if c not in ("department", "grade", "manager") else "object")
        return pay
    dim = employee_dim(data)
    pay["dup_seq"] = pay.groupby(["employee_id", "period"]).cumcount()
    if dedupe:
        pay = pay[pay["dup_seq"] == 0].copy()
    pay["in_master"] = pay["employee_id"].isin(dim.index)
    for c in ("department", "grade", "manager"):
        pay[c] = pay["employee_id"].map(dim[c]) if c in dim else np.nan
    pay["department"] = pay["department"].fillna("Unmapped")
    pay["period_start"] = pay["period"].map(period_start)
    pay["period_end"] = pay["period"].map(period_end)
    pay["cal_days"] = pay["period"].map(days_in)
    pay = attach_structure(pay, data.get("salary_structure"))
    comp = pay[["basic", "hra", "allowances"]]
    fixed = comp.fillna(0).sum(axis=1)
    resid = (pay["gross_pay"].fillna(0) - pay["bonus"].fillna(0) - pay["overtime_pay"].fillna(0) - pay["other_earnings"].fillna(0))
    pay["fixed_pay"] = np.where(comp.notna().any(axis=1), fixed, resid)
    pay["per_day"] = np.where(pay["paid_days"].fillna(0) > 0, pay["fixed_pay"] / pay["paid_days"].replace(0, np.nan), np.nan)
    pay["employer_pf_final"] = pay["employer_pf"].where(pay["employer_pf"].notna(),
                                                        statutory.expected_pf_employer(pay["basic"].fillna(0), rules))
    esi_ex = pd.Series(statutory.expected_esi_employer(pay["gross_pay"].fillna(0), rules), index=pay.index)
    pay["employer_esi_final"] = pay["employer_esi"].where(pay["employer_esi"].notna(), esi_ex)
    pay["gratuity_provision"] = statutory.gratuity_provision(pay["basic"].fillna(0), rules)
    pay["total_cost"] = pay["gross_pay"].fillna(0) + pay["employer_pf_final"].fillna(0) + pay["employer_esi_final"].fillna(0) \
        + pay["gratuity_provision"].fillna(0)
    return pay


# ----------------------------------------------------------------------------------------
# Filters
# ----------------------------------------------------------------------------------------
def filter_options(data: dict) -> dict:
    dim = employee_dim(data)
    periods = all_periods(data)
    return {
        "periods": periods,
        "departments": sorted(set(dim["department"].dropna())) if len(dim) else [],
        "grades": sorted(set(dim["grade"].dropna())) if len(dim) and "grade" in dim else [],
        "employees": sorted(set(dim["employee_id"].dropna())) if len(dim) else [],
    }


def apply_filters(data: dict, f: dict | None) -> dict:
    """Return a filtered copy of the dataset bundle. f: period_from, period_to, departments, grades, employees."""
    if not f:
        return data
    out = {k: v for k, v in data.items()}
    dim = employee_dim(data)
    restrict = any(f.get(k) for k in ("departments", "grades", "employees"))
    ids = None
    if restrict:
        mask = pd.Series(True, index=dim.index)
        if f.get("departments"):
            mask &= dim["department"].isin(f["departments"])
        if f.get("grades"):
            mask &= dim["grade"].isin(f["grades"])
        if f.get("employees"):
            mask &= dim["employee_id"].isin(f["employees"])
        ids = set(dim.index[mask])
    for k, df in data.items():
        if not isinstance(df, pd.DataFrame) or len(df) == 0:
            continue
        d = df
        if "employee_id" in d.columns and ids is not None:
            if k == "performance_grade":                       # band rows (no employee) stay
                d = d[d["employee_id"].isna() | d["employee_id"].isin(ids)]
            else:
                d = d[d["employee_id"].isin(ids)]
        if "period" in d.columns:
            if f.get("period_from"):
                d = d[d["period"] >= f["period_from"]]
            if f.get("period_to"):
                d = d[d["period"] <= f["period_to"]]
        out[k] = d
    return out


# ----------------------------------------------------------------------------------------
# Cost analytics
# ----------------------------------------------------------------------------------------
def monthly_cost(view: pd.DataFrame) -> pd.DataFrame:
    if len(view) == 0:
        return pd.DataFrame(columns=["period", "gross_pay", "employer_cost", "total_cost", "net_pay", "headcount"])
    g = view.groupby("period").agg(gross_pay=("gross_pay", "sum"), net_pay=("net_pay", "sum"), total_cost=("total_cost", "sum"),
                                   er_pf=("employer_pf_final", "sum"), er_esi=("employer_esi_final", "sum"),
                                   gratuity=("gratuity_provision", "sum"), headcount=("employee_id", "nunique")).reset_index()
    g["employer_cost"] = g["er_pf"] + g["er_esi"] + g["gratuity"]
    return g


def dept_cost(view: pd.DataFrame) -> pd.DataFrame:
    if len(view) == 0:
        return pd.DataFrame(columns=["department", "gross_pay", "total_cost", "headcount"])
    return view.groupby("department").agg(gross_pay=("gross_pay", "sum"), total_cost=("total_cost", "sum"),
                                          headcount=("employee_id", "nunique")).reset_index().sort_values("total_cost", ascending=False)


def variance_bridge(view: pd.DataFrame, p_from: str, p_to: str) -> pd.DataFrame:
    """Gross payroll bridge between two periods. Steps always reconcile exactly to the closing total."""
    def agg(p):
        v = view[view["period"] == p]
        return v.groupby("employee_id").agg(gross=("gross_pay", "sum"), fixed=("fixed_pay", "sum"), ot=("overtime_pay", "sum"),
                                            bonus=("bonus", "sum"), other=("other_earnings", "sum"))
    a, b = agg(p_from), agg(p_to)
    cont = a.index.intersection(b.index)
    joiners = b.index.difference(a.index)
    leavers = a.index.difference(b.index)
    steps = [("Opening gross · " + p_from, float(a["gross"].sum()), "total")]
    steps.append(("New to payroll", float(b.loc[joiners, "gross"].sum()), "delta"))
    steps.append(("Left payroll", -float(a.loc[leavers, "gross"].sum()), "delta"))
    steps.append(("Fixed pay change", float((b.loc[cont, "fixed"] - a.loc[cont, "fixed"]).sum()), "delta"))
    steps.append(("Overtime change", float((b.loc[cont, "ot"] - a.loc[cont, "ot"]).sum()), "delta"))
    steps.append(("Bonus change", float((b.loc[cont, "bonus"] - a.loc[cont, "bonus"]).sum()), "delta"))
    steps.append(("Other earnings change", float((b.loc[cont, "other"] - a.loc[cont, "other"]).sum()), "delta"))
    explained = sum(s[1] for s in steps[1:])
    closing = float(b["gross"].sum())
    resid = closing - float(a["gross"].sum()) - explained
    if abs(resid) > 0.5:
        steps.append(("Unclassified difference", resid, "delta"))
    steps.append(("Closing gross · " + p_to, closing, "total"))
    return pd.DataFrame(steps, columns=["step", "amount", "kind"])


def budget_vs_actual(view: pd.DataFrame, budgets: dict[str, float]) -> pd.DataFrame:
    """budgets: department -> monthly budget (INR). Returns dept x period actual vs budget."""
    if len(view) == 0 or not budgets:
        return pd.DataFrame(columns=["department", "period", "actual", "budget", "variance", "variance_pct"])
    g = view.groupby(["department", "period"], as_index=False)["total_cost"].sum().rename(columns={"total_cost": "actual"})
    g["budget"] = g["department"].map(budgets)
    g = g[g["budget"].notna()].copy()
    g["variance"] = g["actual"] - g["budget"]
    g["variance_pct"] = 100 * g["variance"] / g["budget"]
    return g


# ----------------------------------------------------------------------------------------
# Overtime analytics
# ----------------------------------------------------------------------------------------
def overtime_frame(data: dict, rules: dict, view: pd.DataFrame) -> pd.DataFrame:
    ot = data.get("overtime", empty_frame("overtime"))
    reg = ot.groupby(["employee_id", "period"], as_index=False).agg(
        ot_hours=("ot_hours", "sum"), approved_hours=("approved_hours", "sum"), reg_rate=("ot_rate", "mean"),
        reg_amount=("ot_amount", "sum")) if len(ot) else pd.DataFrame(columns=["employee_id", "period", "ot_hours", "approved_hours", "reg_rate", "reg_amount"])
    if len(view):
        v = view[view["dup_seq"] == 0] if "dup_seq" in view else view
        pay = v[["employee_id", "period", "overtime_pay", "basic", "paid_days", "gross_pay", "department", "manager", "grade", "cal_days"]].rename(
            columns={"overtime_pay": "payroll_ot_pay", "basic": "pay_basic"})
    else:
        pay = pd.DataFrame(columns=["employee_id", "period", "payroll_ot_pay", "pay_basic", "paid_days", "gross_pay", "department", "manager", "grade", "cal_days"])
    fr = reg.merge(pay, on=["employee_id", "period"], how="outer")
    for _c in ("ot_hours", "approved_hours", "reg_rate", "reg_amount", "payroll_ot_pay", "pay_basic", "paid_days", "gross_pay", "cal_days"):
        fr[_c] = pd.to_numeric(fr[_c], errors="coerce")
    dim = employee_dim(data)
    for c in ("department", "manager", "grade"):
        fr[c] = fr[c].where(fr[c].notna(), fr["employee_id"].map(dim[c]) if c in dim and len(dim) else np.nan)
    fr["department"] = fr["department"].fillna("Unmapped")
    fr["cal_days"] = fr["cal_days"].where(fr["cal_days"].notna(), fr["period"].map(lambda p: days_in(p) if isinstance(p, str) else np.nan))
    st = structure_latest(data.get("salary_structure"))
    frac = (fr["paid_days"] / fr["cal_days"]).where(fr["paid_days"].fillna(0) > 0)
    pay_basic_full = fr["pay_basic"] / frac.fillna(1.0)
    basic = (fr["employee_id"].map(st["basic"]) if len(st) else pd.Series(np.nan, index=fr.index))
    basic = basic.where(basic.notna(), pay_basic_full)
    computed_rate = basic / (fr["cal_days"] * rules["standard_hours_per_day"]) * rules["overtime_multiplier"]
    fr["rate_used"] = fr["reg_rate"].where(fr["reg_rate"].notna(), computed_rate)
    hours = fr["ot_hours"].fillna(0)
    fr["ot_cost"] = np.where(fr["payroll_ot_pay"].fillna(0) > 0, fr["payroll_ot_pay"],
                             np.where(fr["reg_amount"].fillna(0) > 0, fr["reg_amount"], hours * fr["rate_used"].fillna(0)))
    fr["cost_basis"] = np.where(fr["payroll_ot_pay"].fillna(0) > 0, "payroll register",
                                np.where(fr["reg_amount"].fillna(0) > 0, "overtime register amount",
                                         np.where(hours > 0, "hours x rate (computed)", "none")))
    fr["ot_hours"] = hours
    return fr


def overtime_summary(fr: pd.DataFrame, view: pd.DataFrame) -> dict:
    gross = float(view["gross_pay"].sum()) if len(view) else 0.0
    cost = float(fr["ot_cost"].sum()) if len(fr) else 0.0
    return {"total_hours": float(fr["ot_hours"].sum()) if len(fr) else 0.0, "total_cost": cost,
            "pct_of_payroll": (100 * cost / gross) if gross else None, "payroll_gross": gross}


def _ot_group(fr: pd.DataFrame, view: pd.DataFrame, key: str) -> pd.DataFrame:
    if len(fr) == 0:
        return pd.DataFrame(columns=[key, "ot_hours", "ot_cost", "employees_with_ot", "payroll_gross", "ot_pct_of_payroll"])
    g = fr.groupby(key).agg(ot_hours=("ot_hours", "sum"), ot_cost=("ot_cost", "sum"),
                            employees_with_ot=("employee_id", lambda s: s[fr.loc[s.index, "ot_hours"] > 0].nunique())).reset_index()
    if len(view) and key in view:
        pg = view.groupby(key)["gross_pay"].sum()
        g["payroll_gross"] = g[key].map(pg).fillna(0)
        g["ot_pct_of_payroll"] = np.where(g["payroll_gross"] > 0, 100 * g["ot_cost"] / g["payroll_gross"], np.nan)
    else:
        g["payroll_gross"], g["ot_pct_of_payroll"] = np.nan, np.nan
    return g.sort_values("ot_cost", ascending=False)


def overtime_by_department(fr, view):
    return _ot_group(fr, view, "department")


def overtime_by_manager(fr, view):
    fr = fr.copy()
    fr["manager"] = fr["manager"].fillna("Unassigned")
    v = view.copy()
    v["manager"] = v["manager"].fillna("Unassigned") if len(v) else v.get("manager")
    return _ot_group(fr, v, "manager")


def overtime_by_employee(fr, view=None):
    if len(fr) == 0:
        return pd.DataFrame(columns=["employee_id", "department", "ot_hours", "ot_cost", "months_with_ot", "max_month_hours"])
    g = fr.groupby("employee_id").agg(department=("department", "first"), ot_hours=("ot_hours", "sum"), ot_cost=("ot_cost", "sum"),
                                      months_with_ot=("ot_hours", lambda s: int((s > 0).sum())), max_month_hours=("ot_hours", "max")).reset_index()
    return g.sort_values("ot_cost", ascending=False)


def overtime_monthly(fr):
    if len(fr) == 0:
        return pd.DataFrame(columns=["period", "ot_hours", "ot_cost"])
    return fr.groupby("period", as_index=False).agg(ot_hours=("ot_hours", "sum"), ot_cost=("ot_cost", "sum"))


def flag_high_overtime_departments(by_dept: pd.DataFrame, summary: dict, rules: dict) -> pd.DataFrame:
    """A department is flagged when its overtime / payroll ratio exceeds the company-wide ratio by the configured multiple."""
    d = by_dept.copy()
    overall = summary.get("pct_of_payroll")
    ratio = rules["high_overtime_ratio_vs_company"]
    if overall is None or overall <= 0 or len(d) == 0:
        d["high_overtime"] = False
        d["ratio_vs_company"] = np.nan
        return d
    d["ratio_vs_company"] = d["ot_pct_of_payroll"] / overall
    d["high_overtime"] = d["ratio_vs_company"] >= ratio
    return d


def absence_days(att: pd.DataFrame) -> pd.Series:
    cal = att["calendar_days"].where(att["calendar_days"].notna(), att["period"].map(lambda p: days_in(p) if isinstance(p, str) else np.nan))
    derived = cal - att["days_present"].fillna(0) - att["paid_leave"].fillna(0) - att["weekly_off_holidays"].fillna(0)
    return att["lop_days"].where(att["lop_days"].notna(), derived.clip(lower=0))


def overtime_vs_absenteeism(data: dict, fr: pd.DataFrame) -> tuple[pd.DataFrame, float | None]:
    att = data.get("attendance", empty_frame("attendance"))
    if len(att) == 0 or len(fr) == 0:
        return pd.DataFrame(columns=["employee_id", "department", "ot_hours", "absent_days"]), None
    a = att.copy()
    a["absent_days"] = absence_days(a)
    ag = a.groupby("employee_id", as_index=False)["absent_days"].sum()
    og = fr.groupby("employee_id", as_index=False).agg(ot_hours=("ot_hours", "sum"), department=("department", "first"))
    m = og.merge(ag, on="employee_id", how="inner")
    corr = None
    if len(m) >= 5 and m["ot_hours"].std() > 0 and m["absent_days"].std() > 0:
        corr = float(m["ot_hours"].corr(m["absent_days"]))
    return m, corr


def overtime_vs_exits(data: dict, fr: pd.DataFrame, f: dict | None = None) -> pd.DataFrame:
    dim = employee_dim(data)
    if len(dim) == 0 or len(fr) == 0:
        return pd.DataFrame(columns=["department", "ot_hours_per_employee", "exits", "headcount", "attrition_pct"])
    ex = dim[(dim["employee_status"] == "exited") | dim["effective_exit"].notna()]
    pf, pt = (f or {}).get("period_from"), (f or {}).get("period_to")
    if pf:
        ex = ex[ex["effective_exit"].isna() | (ex["effective_exit"] >= period_start(pf))]
    if pt:
        ex = ex[ex["effective_exit"].isna() | (ex["effective_exit"] <= period_end(pt))]
    exits = ex.groupby("department").size()
    hc = fr.groupby("department")["employee_id"].nunique()
    oth = fr.groupby("department")["ot_hours"].sum()
    d = pd.DataFrame({"headcount": hc, "ot_hours": oth}).reset_index().rename(columns={"index": "department"})
    d["exits"] = d["department"].map(exits).fillna(0).astype(int)
    d["ot_hours_per_employee"] = d["ot_hours"] / d["headcount"].replace(0, np.nan)
    d["attrition_pct"] = 100 * d["exits"] / d["headcount"].replace(0, np.nan)
    return d


# ----------------------------------------------------------------------------------------
# CTC analytics
# ----------------------------------------------------------------------------------------
def band_table(data: dict) -> pd.DataFrame:
    perf = data.get("performance_grade", empty_frame("performance_grade"))
    if len(perf) == 0:
        return pd.DataFrame(columns=["grade", "band_min", "band_mid", "band_max"])
    b = perf[perf["band_min"].notna() | perf["band_mid"].notna() | perf["band_max"].notna()]
    return b.drop_duplicates("grade", keep="last")[["grade", "band_min", "band_mid", "band_max"]].reset_index(drop=True)


def ctc_table(data: dict, rules: dict) -> pd.DataFrame:
    """Latest salary structure per employee with CTC components, employer contributions and compa-ratio."""
    st = structure_latest(data.get("salary_structure"))
    if len(st) == 0:
        return pd.DataFrame()
    dim = employee_dim(data)
    t = st[["employee_id", "annual_ctc", "basic", "hra", "allowances", "variable_pay"]].copy().reset_index(drop=True)
    t["department"] = t["employee_id"].map(dim["department"]) if len(dim) else np.nan
    t["grade"] = t["employee_id"].map(dim["grade"]) if len(dim) and "grade" in dim else np.nan
    t["department"] = t["department"].fillna("Unmapped")
    t["monthly_ctc"] = t["annual_ctc"] / 12.0
    t["monthly_gross"] = t[["basic", "hra", "allowances"]].sum(axis=1, min_count=1)
    t["employer_pf"] = np.where(t["basic"].notna(), statutory.expected_pf_employer(t["basic"].fillna(0), rules), np.nan)
    t["employer_esi"] = np.where(t["monthly_gross"].notna(), statutory.expected_esi_employer(t["monthly_gross"].fillna(0), rules), np.nan)
    t["gratuity_provision"] = np.where(t["basic"].notna(), statutory.gratuity_provision(t["basic"].fillna(0), rules), np.nan)
    t["variable_annual"] = t["variable_pay"].fillna(0)
    t["components_annual"] = 12 * (t["monthly_gross"].fillna(0) + t["employer_pf"].fillna(0) + t["employer_esi"].fillna(0)
                                   + t["gratuity_provision"].fillna(0)) + t["variable_annual"]
    t["ctc_gap"] = t["annual_ctc"] - t["components_annual"]
    bands = band_table(data)
    if len(bands):
        bm = bands.set_index("grade")
        t["band_min"], t["band_mid"], t["band_max"] = (t["grade"].map(bm[c]) for c in ("band_min", "band_mid", "band_max"))
        t["compa_ratio"] = t["annual_ctc"] / t["band_mid"]
        t["band_position"] = np.select([t["annual_ctc"] < t["band_min"], t["annual_ctc"] > t["band_max"],
                                        t["band_min"].notna() & t["band_max"].notna()], ["Below band", "Above band", "Within band"], "No band")
    else:
        t["band_min"] = t["band_mid"] = t["band_max"] = t["compa_ratio"] = np.nan
        t["band_position"] = "No band"
    return t


def ctc_budget_vs_actual(view: pd.DataFrame, struct_attached: pd.DataFrame | None = None) -> pd.DataFrame:
    """Budget CTC (annual CTC / 12 x paid-days fraction from the structure effective each month) vs actual payroll cost."""
    if len(view) == 0 or "s_annual_ctc" not in view:
        return pd.DataFrame(columns=["department", "period", "budget_ctc", "actual_cost", "variance"])
    v = view[view["dup_seq"] == 0].copy()
    frac = (v["paid_days"] / v["cal_days"]).clip(0, 1).fillna(1.0)
    v["budget_ctc"] = v["s_annual_ctc"] / 12.0 * frac
    v = v[v["s_annual_ctc"].notna()]
    g = v.groupby(["department", "period"], as_index=False).agg(budget_ctc=("budget_ctc", "sum"), actual_cost=("total_cost", "sum"))
    g["variance"] = g["actual_cost"] - g["budget_ctc"]
    return g


def ctc_composition(ct: pd.DataFrame) -> pd.DataFrame:
    if len(ct) == 0:
        return pd.DataFrame(columns=["component", "annual_amount"])
    rows = [("Basic", 12 * ct["basic"].sum()), ("HRA", 12 * ct["hra"].sum()), ("Allowances", 12 * ct["allowances"].sum()),
            ("Employer PF", 12 * ct["employer_pf"].sum()), ("Employer ESI", 12 * ct["employer_esi"].sum()),
            ("Gratuity provision", 12 * ct["gratuity_provision"].sum()), ("Variable pay", ct["variable_annual"].sum())]
    d = pd.DataFrame(rows, columns=["component", "annual_amount"])
    return d[d["annual_amount"] > 0]


# ----------------------------------------------------------------------------------------
# Headline KPIs - values are None when the underlying data does not exist (never invented)
# ----------------------------------------------------------------------------------------
def headline_kpis(data: dict, view: pd.DataFrame, exceptions: pd.DataFrame | None) -> dict:
    k: dict = {"headcount": None, "latest_period": None, "latest_gross": None, "latest_total_cost": None,
               "total_gross": None, "total_cost": None, "ot_cost": None, "open_exceptions": None, "open_exposure": None,
               "critical_open": None, "recovered": None}
    if len(view):
        latest = view["period"].max()
        lv = view[view["period"] == latest]
        k.update(headcount=int(lv["employee_id"].nunique()), latest_period=latest, latest_gross=float(lv["gross_pay"].sum()),
                 latest_total_cost=float(lv["total_cost"].sum()), total_gross=float(view["gross_pay"].sum()),
                 total_cost=float(view["total_cost"].sum()))
        k["ot_cost"] = float(view["overtime_pay"].sum()) if view["overtime_pay"].notna().any() else None
    if exceptions is not None and len(exceptions):
        act = exceptions[exceptions["active"].astype(bool) & exceptions["status"].isin(["Pending", "Verified"])]
        k["open_exceptions"] = int(len(act))
        k["open_exposure"] = float(act["financial_impact"].sum())
        k["critical_open"] = int((act["severity"] == "Critical").sum())
        k["recovered"] = float(exceptions["recovered_amount"].fillna(0).sum())
    return k


def mask_names(df: pd.DataFrame, allow_names: bool) -> pd.DataFrame:
    if not allow_names and "employee_name" in df.columns:
        return df.drop(columns=["employee_name"])
    return df
