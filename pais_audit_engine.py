"""Configurable payroll audit rules.

Every exception carries: employee ID, department, payroll period, rule name, severity, financial
impact, explanation and recommended corrective action - plus a `calculation` string that makes the
financial impact traceable to its inputs, and an `impact_type`:

* leakage        - estimated overpayment / cost that should not have been incurred
* exposure       - amount at risk or non-compliance exposure (not yet proven to be a loss)
* underpayment   - employee may have been paid less than entitled
* info           - no monetary effect, a control or data gap

All calculations are deterministic Python. No AI is involved in raising or sizing an exception.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

import pais_analytics as an
import pais_statutory as statutory
from pais_utils import fmt_inr

SEVS = ["Low", "Medium", "High", "Critical"]

RULE_CATALOG: list[dict] = [
    dict(id="attendance_recon", name="Payroll vs attendance reconciliation", severity="High",
         description="Paid days in the payroll register compared with paid days implied by the attendance register.",
         requires=["payroll_register", "attendance"]),
    dict(id="employee_status", name="Active / exited employee verification", severity="High",
         description="Salary paid before joining, exited employees still paid, and active employees missing from payroll.",
         requires=["payroll_register", "employee_master"]),
    dict(id="salary_after_exit", name="Salary after last working date", severity="High",
         description="Payroll paid for periods (or days) after an employee's last working date.",
         requires=["payroll_register", "employee_master"]),
    dict(id="duplicate_salary", name="Duplicate salary payments", severity="High",
         description="More than one payroll line for the same employee and period, or a re-used payment reference.",
         requires=["payroll_register"]),
    dict(id="duplicate_identifiers", name="Duplicate employee / bank account / PAN", severity="High",
         description="Duplicate employee IDs in the master and PAN or bank account shared by different employee IDs.",
         requires=["employee_master"]),
    dict(id="unapproved_bonus", name="Unapproved bonus payments", severity="High",
         description="Bonus paid without an approved entry (or above the approved amount) in the bonus register.",
         requires=["payroll_register", "bonus_register"]),
    dict(id="salary_variation", name="Monthly salary variation above threshold", severity="Medium",
         description="Full-month-equivalent fixed pay moved by more than the configured percentage versus the previous month.",
         requires=["payroll_register"]),
    dict(id="overtime_limit", name="Overtime limit violations", severity="Medium",
         description="Monthly overtime above the configured limit, or overtime paid that the overtime register does not support.",
         requires=["payroll_register", "overtime"]),
    dict(id="paid_days", name="Incorrect paid days", severity="High",
         description="Paid days that are negative, above the days in the month, fractional beyond half-days or missing.",
         requires=["payroll_register"]),
    dict(id="ctc_recon", name="CTC vs payroll reconciliation", severity="Medium",
         description="Monthly fixed cost (pay + employer contributions + gratuity) above prorated CTC, and CTC that does not equal its components.",
         requires=["payroll_register", "salary_structure"]),
    dict(id="structure_mismatch", name="Salary structure mismatch", severity="Medium",
         description="Basic / HRA / allowances paid differ from the salary structure effective for the period (prorated for paid days).",
         requires=["payroll_register", "salary_structure"]),
    dict(id="missing_employee", name="Missing employee records", severity="High",
         description="Employee IDs in payroll, attendance, overtime, bonus or salary data that do not exist in the employee master.",
         requires=["employee_master"]),
    dict(id="statutory_mismatch", name="Statutory deduction mismatch (PF / ESI)", severity="Medium",
         description="PF and ESI recorded in payroll differ from the statutory calculation under the configured rates and ceilings.",
         requires=["payroll_register"]),
]
RULE_NAMES = {r["id"]: r["name"] for r in RULE_CATALOG}

EXC_COLUMNS = ["exception_key", "employee_id", "department", "period", "rule_id", "rule_name", "severity", "financial_impact",
               "impact_type", "explanation", "recommended_action", "calculation"]


class Skip(Exception):
    """Raised by a rule when the data it needs has not been loaded."""


@dataclass
class AuditResult:
    exceptions: pd.DataFrame
    skipped: dict = field(default_factory=dict)       # rule_id -> reason
    ran: list = field(default_factory=list)


def severity_for(base: str, impact: float, impact_type: str, rules: dict) -> str:
    idx = SEVS.index(base)
    if impact_type in ("leakage", "exposure"):
        if impact >= rules["severity_critical_impact"]:
            idx = 3
        elif impact >= rules["severity_high_impact"]:
            idx = max(idx, 2)
    return SEVS[idx]


class Ctx:
    def __init__(self, data: dict, rules: dict):
        self.data, self.rules = data, rules
        self.dim = an.employee_dim(data)
        self.pay_all = an.payroll_view(data, rules, dedupe=False)
        self.pay = self.pay_all[self.pay_all["dup_seq"] == 0].copy() if len(self.pay_all) else self.pay_all
        self.dept_map = self.dim["department"].to_dict() if len(self.dim) else {}
        self.out: list[dict] = []

    def dept(self, emp) -> str:
        d = self.dept_map.get(emp)
        return d if isinstance(d, str) and d else "Unmapped"

    def add(self, rule_id, emp, period, impact, impact_type, explanation, action, calc, base_sev=None, disc="", dept=None):
        rule = next(r for r in RULE_CATALOG if r["id"] == rule_id)
        impact = float(round(impact if impact is not None and not pd.isna(impact) else 0.0, 2))
        sev = severity_for(base_sev or rule["severity"], impact, impact_type, self.rules)
        key = hashlib.sha1(f"{rule_id}|{emp}|{period}|{disc}".encode()).hexdigest()[:16]
        self.out.append(dict(exception_key=key, employee_id=emp, department=dept or self.dept(emp), period=period, rule_id=rule_id,
                             rule_name=rule["name"], severity=sev, financial_impact=impact, impact_type=impact_type,
                             explanation=explanation, recommended_action=action, calculation=calc))


def _need(ctx: Ctx, *kinds: str):
    missing = [k.replace("_", " ") for k in kinds if not an.has_data(ctx.data, k)]
    if missing:
        raise Skip("Required dataset not loaded: " + ", ".join(missing) + ".")


def _latest_gross(ctx: Ctx) -> dict:
    if len(ctx.pay) == 0:
        return {}
    last = ctx.pay.sort_values("period").groupby("employee_id").tail(1)
    return last.set_index("employee_id")["gross_pay"].fillna(0).to_dict()


# ----------------------------------------------------------------------------------------
# Rules
# ----------------------------------------------------------------------------------------
def r_attendance(ctx: Ctx):
    _need(ctx, "payroll_register", "attendance")
    att = ctx.data["attendance"].copy()
    if att["lop_days"].isna().all() and att["weekly_off_holidays"].isna().all():
        raise Skip("Attendance register needs a 'loss of pay days' or 'weekly offs & holidays' column to derive expected paid days.")
    tol = ctx.rules["attendance_tolerance_days"]
    att["cal"] = att["calendar_days"].where(att["calendar_days"].notna(), att["period"].map(an.days_in))
    att["expected_paid"] = np.where(att["lop_days"].notna(), att["cal"] - att["lop_days"],
                                    att["days_present"].fillna(0) + att["paid_leave"].fillna(0) + att["weekly_off_holidays"].fillna(0))
    a1 = att.drop_duplicates(["employee_id", "period"], keep="first").set_index(["employee_id", "period"])
    att_periods = set(att["period"])
    for r in ctx.pay.itertuples():
        key = (r.employee_id, r.period)
        if key not in a1.index:
            if r.period in att_periods and (r.gross_pay or 0) > 0:
                ctx.add("attendance_recon", r.employee_id, r.period, r.gross_pay, "exposure",
                        f"Salary of {fmt_inr(r.gross_pay)} was paid but no attendance record exists for {r.period} although the register covers that month.",
                        "Obtain the attendance / leave approval for the month or recover the payment if the employee did not work.",
                        f"gross_pay {r.gross_pay:,.2f} with no attendance row", "Medium", disc="noatt", dept=r.department)
            continue
        exp = float(a1.loc[key, "expected_paid"])
        if pd.isna(r.paid_days):
            continue
        diff = float(r.paid_days) - exp
        if diff > tol:
            pd_rate = r.per_day if pd.notna(r.per_day) else 0.0
            impact = pd_rate * diff
            ctx.add("attendance_recon", r.employee_id, r.period, impact, "leakage",
                    f"Payroll paid {r.paid_days:g} days but attendance supports {exp:g} days ({diff:g} days paid without attendance).",
                    "Verify LOP / leave records; if confirmed, recover the excess days in the next payroll.",
                    f"fixed_pay/paid_days × excess_days = {pd_rate:,.2f} × {diff:g} = {impact:,.2f}", disc="over", dept=r.department)
        elif diff < -tol:
            pd_rate = r.per_day if pd.notna(r.per_day) else 0.0
            impact = pd_rate * (-diff)
            ctx.add("attendance_recon", r.employee_id, r.period, impact, "underpayment",
                    f"Payroll paid {r.paid_days:g} days but attendance supports {exp:g} days ({-diff:g} days short-paid).",
                    "Confirm the LOP treatment with HR; pay arrears if the employee was entitled to the days.",
                    f"fixed_pay/paid_days × short_days = {pd_rate:,.2f} × {-diff:g} = {impact:,.2f}", "Low", disc="under", dept=r.department)


def r_status(ctx: Ctx):
    _need(ctx, "payroll_register", "employee_master")
    dim, pay = ctx.dim, ctx.pay
    join = pay["employee_id"].map(dim["join_date"]) if "join_date" in dim else pd.Series(pd.NaT, index=pay.index)
    before = join.notna() & (pay["period_end"] < join) & (pay["gross_pay"].fillna(0) > 0)
    for r, j in zip(pay[before].itertuples(), join[before]):
        ctx.add("employee_status", r.employee_id, r.period, r.gross_pay, "leakage",
                f"Salary was paid for {r.period} but the employee joined on {j:%d-%b-%Y}.",
                "Stop payment, confirm the joining date with HR and recover the amount paid before joining.",
                f"gross_pay for a period ending {r.period_end:%d-%b-%Y} before join date {j:%d-%b-%Y} = {r.gross_pay:,.2f}",
                disc="prejoin", dept=r.department)
    exited_nodate = dim[(dim["employee_status"] == "exited") & dim["effective_exit"].isna()].index
    if len(exited_nodate) and len(pay):
        latest = pay["period"].max()
        for r in pay[(pay["period"] == latest) & pay["employee_id"].isin(exited_nodate)].itertuples():
            ctx.add("employee_status", r.employee_id, r.period, r.gross_pay, "exposure",
                    f"Employee is recorded as '{dim.loc[r.employee_id, 'status']}' but has no exit / last working date and is still paid in {r.period}.",
                    "HR to record the exit date; Finance to hold salary until the status is verified.",
                    f"latest-period gross_pay = {r.gross_pay:,.2f}", "Medium", disc="exitnodate", dept=r.department)
    periods = sorted(pay["period"].unique())
    paid = pay.groupby("period")["employee_id"].apply(set).to_dict()
    jd = dim["join_date"] if "join_date" in dim else pd.Series(pd.NaT, index=dim.index)
    ex = dim["effective_exit"]
    missing: dict[str, list[str]] = {}
    for p in periods:
        ps, pe = an.period_start(p), an.period_end(p)
        elig = dim[(dim["employee_status"] != "exited") & (jd.isna() | (jd <= pe)) & (ex.isna() | (ex >= ps))].index
        for e in elig:
            if e not in paid[p]:
                missing.setdefault(e, []).append(p)
    for e, ps_ in missing.items():
        ctx.add("employee_status", e, ps_[0], 0.0, "info",
                f"Active employee has no payroll line in {len(ps_)} period(s): {', '.join(ps_[:6])}{'…' if len(ps_) > 6 else ''}.",
                "Confirm whether salary was withheld, processed outside this register, or the employee should be marked inactive.",
                f"{len(ps_)} periods with no payroll row", "Low", disc="notpaid")


def r_after_exit(ctx: Ctx):
    _need(ctx, "payroll_register", "employee_master")
    dim, pay, tol = ctx.dim, ctx.pay, ctx.rules["attendance_tolerance_days"]
    lwd = pay["employee_id"].map(dim["effective_exit"])
    join = pay["employee_id"].map(dim["join_date"]) if "join_date" in dim else pd.Series(pd.NaT, index=pay.index)
    for r, l in zip(pay[lwd.notna()].itertuples(), lwd[lwd.notna()]):
        if (r.gross_pay or 0) <= 0:
            continue
        if r.period_start > l:
            ctx.add("salary_after_exit", r.employee_id, r.period, r.gross_pay, "leakage",
                    f"Salary was paid for {r.period}, which starts after the last working date {l:%d-%b-%Y}.",
                    "Stop further payments, validate any full-and-final settlement and recover amounts not covered by it.",
                    f"gross_pay {r.gross_pay:,.2f} for period after LWD {l:%d-%b-%Y}", "Critical", disc="after", dept=r.department)
        elif r.period_start <= l < r.period_end and pd.notna(r.paid_days):
            j = join[r.Index] if pd.notna(join[r.Index]) else r.period_start
            start = max(r.period_start, j)
            allowed = (l - start).days + 1
            excess = float(r.paid_days) - allowed
            if excess > tol:
                pdr = r.per_day if pd.notna(r.per_day) else 0.0
                ctx.add("salary_after_exit", r.employee_id, r.period, pdr * excess, "leakage",
                        f"Paid {r.paid_days:g} days in {r.period} but the last working date {l:%d-%b-%Y} allows only {allowed} days.",
                        "Recompute the final month's salary and recover the days paid after the last working date.",
                        f"fixed_pay/paid_days × excess_days = {pdr:,.2f} × {excess:g} = {pdr * excess:,.2f}", disc="partial", dept=r.department)


def r_dup_salary(ctx: Ctx):
    _need(ctx, "payroll_register")
    pa = ctx.pay_all
    for r in pa[pa["dup_seq"] > 0].itertuples():
        ctx.add("duplicate_salary", r.employee_id, r.period, r.gross_pay, "leakage",
                f"Payroll contains {r.dup_seq + 1} lines for the employee in {r.period}; line {r.dup_seq + 1} duplicates the salary payment.",
                "Hold or reverse the duplicate payment and confirm with the bank that only one credit was made.",
                f"gross_pay of duplicate line = {r.gross_pay:,.2f}", disc=f"dup{r.dup_seq}", dept=r.department)
    if pa["payment_ref"].notna().any():
        d = pa[pa["payment_ref"].notna() & (pa["dup_seq"] == 0)]
        grp = d.groupby("payment_ref")
        for ref, g in grp:
            if g[["employee_id", "period"]].drop_duplicates().shape[0] > 1:
                for r in g.iloc[1:].itertuples():
                    ctx.add("duplicate_salary", r.employee_id, r.period, r.gross_pay, "exposure",
                            f"Payment reference {ref} is used for more than one employee / period.",
                            "Check the bank advice for the payment reference and correct the register.",
                            f"gross_pay {r.gross_pay:,.2f} on re-used reference", "Medium", disc=f"ref{ref}", dept=r.department)


def r_identifiers(ctx: Ctx):
    _need(ctx, "employee_master")
    m = ctx.data["employee_master"]
    latest = _latest_gross(ctx)
    counts = m["employee_id"].value_counts()
    for e in counts[counts > 1].index:
        ctx.add("duplicate_identifiers", e, "—", latest.get(e, 0.0), "exposure",
                f"Employee ID appears {counts[e]} times in the employee master.",
                "HR to merge or remove the duplicate master record after confirming which one is valid.",
                f"latest-period gross_pay at risk of duplicate payment = {latest.get(e, 0.0):,.2f}", "Medium", disc="dupid")
    for col, label in (("pan_hash", "PAN"), ("bank_account_hash", "bank account")):
        pairs = m[["employee_id", col]].dropna()
        if col == "bank_account_hash" and an.has_data(ctx.data, "payroll_register"):
            pb = ctx.data["payroll_register"][["employee_id", "bank_account_hash"]].dropna()
            pairs = pd.concat([pairs, pb], ignore_index=True)
        pairs = pairs.drop_duplicates()
        multi = pairs.groupby(col)["employee_id"].apply(lambda s: sorted(set(s)))
        for h, ids in multi.items():
            if len(ids) > 1:
                for e in ids[1:]:
                    ctx.add("duplicate_identifiers", e, "—", latest.get(e, 0.0), "exposure",
                            f"The same {label} is recorded for employees {', '.join(ids)}.",
                            f"Verify both employees exist and that the {label} belongs to the right person; "
                            "hold payments to the duplicate until confirmed.",
                            f"latest-period gross_pay at risk = {latest.get(e, 0.0):,.2f}", "High", disc=f"{col}:{h}")


def _is_approved(status, approver, has_status: bool, has_approver: bool) -> bool:
    if has_status and pd.notna(status):
        t = str(status).lower()
        ok = ("approv" in t or t in {"yes", "y", "sanctioned", "ok", "cleared"}) and not any(
            w in t for w in ("not", "un", "reject", "pending", "declin", "denied", "await", "hold"))
    elif has_status:
        ok = False
    else:
        ok = True
    if ok and has_approver:
        ok = pd.notna(approver) and str(approver).strip() != ""
    return bool(ok)


def r_bonus(ctx: Ctx):
    _need(ctx, "payroll_register", "bonus_register")
    reg = ctx.data["bonus_register"].copy()
    has_s, has_a = reg["approval_status"].notna().any(), reg["approved_by"].notna().any()
    reg["approved"] = [_is_approved(s, a, has_s, has_a) for s, a in zip(reg["approval_status"], reg["approved_by"])]
    appr = reg[reg["approved"]].groupby(["employee_id", "period"])["bonus_amount"].sum()
    for r in ctx.pay[ctx.pay["bonus"].fillna(0) > 0].itertuples():
        approved_amt = float(appr.get((r.employee_id, r.period), 0.0))
        unapproved = r.bonus - approved_amt
        if unapproved > 1.0:
            rows = reg[(reg["employee_id"] == r.employee_id) & (reg["period"] == r.period)]
            if len(rows) == 0:
                why = "no entry exists in the bonus register"
            elif approved_amt == 0:
                why = f"the register status is '{rows['approval_status'].iloc[0]}', not approved" if has_s else "the register entry has no approver"
            else:
                why = f"the approved amount is only {fmt_inr(approved_amt)}"
            ctx.add("unapproved_bonus", r.employee_id, r.period, unapproved, "leakage",
                    f"Bonus of {fmt_inr(r.bonus)} was paid in {r.period} but {why}.",
                    "Obtain retrospective approval from the delegated authority or recover the unapproved amount.",
                    f"bonus paid {r.bonus:,.2f} − approved {approved_amt:,.2f} = {unapproved:,.2f}", dept=r.department)


def r_variation(ctx: Ctx):
    _need(ctx, "payroll_register")
    thr = ctx.rules["salary_variation_pct"]
    p = ctx.pay.copy()
    p["fme"] = np.where(p["paid_days"].fillna(0) > 0, p["per_day"] * p["cal_days"], np.nan)   # full-month equivalent
    p = p.sort_values(["employee_id", "period"])
    g = p.groupby("employee_id")
    p["prev_fme"], p["prev_period"], p["prev_struct"] = g["fme"].shift(), g["period"].shift(), g["s_effective_from"].shift()
    for r in p[p["prev_fme"].notna() & p["fme"].notna() & (p["prev_fme"] > 0)].itertuples():
        pct = 100 * (r.fme - r.prev_fme) / r.prev_fme
        revised = pd.notna(r.s_effective_from) and (pd.isna(r.prev_struct) or r.s_effective_from != r.prev_struct) \
            and r.s_effective_from > pd.Timestamp("1900-01-02")
        if revised:
            continue
        if pct > thr:
            sev = "High" if pct > 2 * thr else "Medium"
            ctx.add("salary_variation", r.employee_id, r.period, r.fme - r.prev_fme, "exposure",
                    f"Full-month fixed pay rose {pct:.1f}% versus {r.prev_period} (threshold {thr:g}%) with no salary-structure revision on record.",
                    "Obtain the approved revision letter; if none exists correct the pay and recover the difference.",
                    f"({r.fme:,.2f} − {r.prev_fme:,.2f}) = {r.fme - r.prev_fme:,.2f} per month ({pct:.1f}%)", sev, dept=r.department)
        elif pct < -thr and ctx.rules.get("flag_salary_decreases", True):
            ctx.add("salary_variation", r.employee_id, r.period, r.prev_fme - r.fme, "underpayment",
                    f"Full-month fixed pay fell {abs(pct):.1f}% versus {r.prev_period} (threshold {thr:g}%).",
                    "Confirm the reduction is authorised (demotion, LOP policy) or restore the correct pay.",
                    f"({r.prev_fme:,.2f} − {r.fme:,.2f}) = {r.prev_fme - r.fme:,.2f} per month", "Low", dept=r.department)


def r_overtime(ctx: Ctx):
    _need(ctx, "payroll_register")
    limit = ctx.rules["overtime_monthly_limit_hours"]
    fr = an.overtime_frame(ctx.data, ctx.rules, ctx.pay)
    if len(fr) == 0:
        raise Skip("No overtime or payroll data available.")
    have_reg = an.has_data(ctx.data, "overtime")
    for r in fr[fr["ot_hours"] > limit].itertuples():
        excess = r.ot_hours - limit
        rate = r.rate_used if pd.notna(r.rate_used) else 0.0
        ctx.add("overtime_limit", r.employee_id, r.period, excess * rate, "exposure",
                f"{r.ot_hours:g} overtime hours in {r.period} exceeds the monthly limit of {limit:g} hours by {excess:g} hours.",
                "Review the manager's approval and workload; confirm compliance with the applicable overtime law and policy.",
                f"(hours {r.ot_hours:g} − limit {limit:g}) × rate {rate:,.2f} = {excess * rate:,.2f}", "High", disc="limit", dept=r.department)
    if have_reg:
        for r in fr[fr["payroll_ot_pay"].fillna(0) > 0].itertuples():
            rate = r.rate_used if pd.notna(r.rate_used) else 0.0
            supported = r.reg_amount if pd.notna(r.reg_amount) and r.reg_amount > 0 else r.ot_hours * rate
            unsupported = r.payroll_ot_pay - supported
            if unsupported > max(1.0, 0.02 * r.payroll_ot_pay):
                why = "there is no overtime register entry" if r.ot_hours == 0 else f"the register supports only {fmt_inr(supported)}"
                ctx.add("overtime_limit", r.employee_id, r.period, unsupported, "leakage",
                        f"Overtime pay of {fmt_inr(r.payroll_ot_pay)} was paid in {r.period} but {why}.",
                        "Obtain approved overtime sheets or recover the unsupported overtime.",
                        f"payroll overtime {r.payroll_ot_pay:,.2f} − supported {supported:,.2f} = {unsupported:,.2f}", "High",
                        disc="unsupported", dept=r.department)


def r_paid_days(ctx: Ctx):
    _need(ctx, "payroll_register")
    for r in ctx.pay.itertuples():
        pdv = r.paid_days
        if pd.isna(pdv):
            if (r.gross_pay or 0) > 0 and ctx.pay["paid_days"].notna().any():
                ctx.add("paid_days", r.employee_id, r.period, 0.0, "info", "Salary was paid but the paid-days field is blank.",
                        "Populate paid days so the line can be reconciled to attendance.", "paid_days is blank", "Low", disc="blank", dept=r.department)
            continue
        if pdv > r.cal_days:
            pdr = r.per_day if pd.notna(r.per_day) else 0.0
            ex = pdv - r.cal_days
            ctx.add("paid_days", r.employee_id, r.period, pdr * ex, "leakage",
                    f"Paid days {pdv:g} exceed the {r.cal_days} days in {r.period}.",
                    "Correct the paid days and recover the excess.",
                    f"fixed_pay/paid_days × excess_days = {pdr:,.2f} × {ex:g} = {pdr * ex:,.2f}", disc="gt", dept=r.department)
        elif pdv < 0:
            ctx.add("paid_days", r.employee_id, r.period, 0.0, "info", f"Paid days are negative ({pdv:g}).",
                    "Correct the register entry.", f"paid_days = {pdv:g}", "Medium", disc="neg", dept=r.department)
        elif (pdv * 2) % 1 != 0:
            ctx.add("paid_days", r.employee_id, r.period, 0.0, "info", f"Paid days {pdv:g} are not a whole or half day.",
                    "Confirm the proration basis.", f"paid_days = {pdv:g}", "Low", disc="frac", dept=r.department)


def r_ctc(ctx: Ctx):
    _need(ctx, "payroll_register", "salary_structure")
    tol = ctx.rules["ctc_tolerance_pct"]
    p = ctx.pay[ctx.pay["s_annual_ctc"].notna() & (ctx.pay["paid_days"].fillna(0) > 0)]
    for r in p.itertuples():
        exp = (r.s_annual_ctc - (r.s_variable_pay if pd.notna(r.s_variable_pay) else 0.0)) / 12.0 * (r.paid_days / r.cal_days)
        actual = r.fixed_pay + (r.employer_pf_final or 0) + (r.employer_esi_final or 0) + (r.gratuity_provision or 0)
        diff = actual - exp
        if exp > 0 and diff > 1.0 and 100 * diff / exp > tol:
            ctx.add("ctc_recon", r.employee_id, r.period, diff, "leakage",
                    f"Fixed cost to company for {r.period} is {100 * diff / exp:.1f}% above the CTC entitlement (tolerance {tol:g}%).",
                    "Reconcile the payroll components with the approved CTC letter and recover or regularise the excess.",
                    f"actual fixed cost {actual:,.2f} − prorated CTC {exp:,.2f} = {diff:,.2f}", dept=r.department)
    ct = an.ctc_table(ctx.data, ctx.rules)
    if len(ct):
        has_comp = ct["basic"].notna() & ct["annual_ctc"].gt(0)
        for r in ct[has_comp].itertuples():
            if abs(r.ctc_gap) / r.annual_ctc * 100 > tol:
                ctx.add("ctc_recon", r.employee_id, "—", abs(r.ctc_gap), "exposure",
                        f"Declared annual CTC {fmt_inr(r.annual_ctc)} differs from the sum of its components {fmt_inr(r.components_annual)} "
                        f"by {abs(r.ctc_gap) / r.annual_ctc * 100:.1f}%.",
                        "Correct the salary-structure master so CTC equals its components.",
                        f"annual_ctc {r.annual_ctc:,.2f} − components {r.components_annual:,.2f} = {r.ctc_gap:,.2f}", "Low",
                        disc="gap", dept=r.department)


def r_structure(ctx: Ctx):
    _need(ctx, "payroll_register", "salary_structure")
    tp, ta = ctx.rules["structure_tolerance_pct"], ctx.rules["structure_tolerance_abs"]
    p = ctx.pay[ctx.pay["s_annual_ctc"].notna() & ctx.pay["paid_days"].notna()]
    for r in p.itertuples():
        frac = r.paid_days / r.cal_days
        comps = [("basic", r.basic, r.s_basic), ("HRA", r.hra, r.s_hra), ("allowances", r.allowances, r.s_allowances)]
        comps = [(n, a, s * frac) for n, a, s in comps if pd.notna(s) and pd.notna(a)]
        if not comps:
            continue
        exp_total = sum(c[2] for c in comps)
        act_total = sum(c[1] for c in comps)
        diff = act_total - exp_total
        if abs(diff) > max(ta, tp / 100 * exp_total):
            parts = "; ".join(f"{n} paid {a:,.0f} vs structure {s:,.0f}" for n, a, s in comps if abs(a - s) > max(1.0, 0.005 * s))
            ctx.add("structure_mismatch", r.employee_id, r.period, abs(diff), "leakage" if diff > 0 else "underpayment",
                    f"Fixed pay differs from the salary structure by {fmt_inr(diff)} ({parts}).",
                    "Compare with the approved structure; correct the payroll component or update the structure with approval.",
                    f"paid components {act_total:,.2f} − prorated structure {exp_total:,.2f} = {diff:,.2f}",
                    "Medium" if diff > 0 else "Low", dept=r.department)


def r_missing_employee(ctx: Ctx):
    _need(ctx, "employee_master")
    ids = set(ctx.dim.index)
    labels = {"payroll_register": "payroll register", "attendance": "attendance register", "overtime": "overtime register",
              "bonus_register": "bonus register", "salary_structure": "salary structure"}
    for kind, label in labels.items():
        if not an.has_data(ctx.data, kind):
            continue
        d = ctx.data[kind]
        bad = sorted(set(d["employee_id"].dropna()) - ids)
        for e in bad:
            if kind == "payroll_register":
                rows = ctx.pay_all[ctx.pay_all["employee_id"] == e]
                tot = float(rows["gross_pay"].sum())
                ctx.add("missing_employee", e, str(rows["period"].max()), tot, "exposure",
                        f"Employee ID is paid in the {label} ({len(rows)} line(s), {rows['period'].min()}–{rows['period'].max()}) "
                        "but has no record in the employee master.",
                        "Freeze payment, verify the existence and authorisation of the employee with HR, and recover if not genuine.",
                        f"sum of gross_pay on {len(rows)} payroll lines = {tot:,.2f}", "Critical", disc=kind, dept="Unmapped")
            else:
                n = int((d["employee_id"] == e).sum())
                ctx.add("missing_employee", e, "—", 0.0, "info",
                        f"Employee ID appears in the {label} ({n} row(s)) but not in the employee master.",
                        "HR to add the employee to the master or correct the ID in the source data.", f"{n} rows without master record",
                        "Medium", disc=kind, dept="Unmapped")


def r_statutory(ctx: Ctx):
    _need(ctx, "payroll_register")
    p = ctx.pay
    if not (p["pf_employee"].notna().any() or p["esi_employee"].notna().any() or p["employer_pf"].notna().any()):
        raise Skip("Payroll register has no PF / ESI columns to verify.")
    sc = statutory.statutory_check(p, ctx.rules)
    for r in sc[sc["non_compliant"]].itertuples():
        parts = []
        for lab, v in (("employee PF", r.pf_employee_variance), ("employer PF", r.employer_pf_variance),
                       ("employee ESI", r.esi_employee_variance), ("employer ESI", r.employer_esi_variance)):
            if pd.notna(v) and abs(v) > ctx.rules["statutory_tolerance_amount"]:
                parts.append(f"{lab} {'over' if v > 0 else 'under'} by {fmt_inr(abs(v))}")
        ctx.add("statutory_mismatch", r.employee_id, r.period, r.total_abs_variance, "exposure",
                "Recorded statutory amounts differ from the configured statutory calculation: " + "; ".join(parts) + ".",
                "Re-compute PF / ESI on the correct wage base, adjust in the next payroll and check challan filings.",
                f"sum of absolute variances = {r.total_abs_variance:,.2f}", dept=getattr(r, "department", None))


RULE_FUNCS = {
    "attendance_recon": r_attendance, "employee_status": r_status, "salary_after_exit": r_after_exit,
    "duplicate_salary": r_dup_salary, "duplicate_identifiers": r_identifiers, "unapproved_bonus": r_bonus,
    "salary_variation": r_variation, "overtime_limit": r_overtime, "paid_days": r_paid_days, "ctc_recon": r_ctc,
    "structure_mismatch": r_structure, "missing_employee": r_missing_employee, "statutory_mismatch": r_statutory,
}


def run_rule(rule_id: str, data: dict, rules: dict) -> pd.DataFrame:
    """Run a single rule (used by unit tests and the UI). Raises Skip when required data is missing."""
    ctx = Ctx(data, rules)
    RULE_FUNCS[rule_id](ctx)
    return _frame(ctx.out)


def _frame(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=EXC_COLUMNS)
    df = pd.DataFrame(rows, columns=EXC_COLUMNS)
    return df.drop_duplicates("exception_key").reset_index(drop=True)


def run_all(data: dict, rules: dict) -> AuditResult:
    ctx = Ctx(data, rules)
    skipped, ran = {}, []
    enabled = rules.get("enabled", {})
    for rule in RULE_CATALOG:
        rid = rule["id"]
        if not enabled.get(rid, True):
            skipped[rid] = "Disabled in settings."
            continue
        try:
            RULE_FUNCS[rid](ctx)
            ran.append(rid)
        except Skip as s:
            skipped[rid] = str(s)
    df = _frame(ctx.out)
    if len(df):
        df["_sev"] = df["severity"].map({s: i for i, s in enumerate(SEVS)})
        df = df.sort_values(["_sev", "financial_impact"], ascending=[False, False]).drop(columns="_sev").reset_index(drop=True)
    return AuditResult(exceptions=df, skipped=skipped, ran=ran)


def dedup_impact(exc: pd.DataFrame) -> pd.DataFrame:
    """Avoid double counting: when several rules flag the same employee-period, keep the largest impact per impact type."""
    if len(exc) == 0:
        return exc
    d = exc[exc["impact_type"].isin(["leakage", "exposure", "underpayment"])]
    idx = d.groupby(["employee_id", "period", "impact_type"])["financial_impact"].idxmax()
    return d.loc[idx]
