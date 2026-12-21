"""Downloadable reports. Every figure comes from the deterministic analytics / audit modules."""
from __future__ import annotations

import io
from datetime import datetime

import numpy as np
import pandas as pd

import pais_analytics as an
import pais_audit_engine as audit_engine
import pais_cleaning as cleaning
import pais_services as services
from pais_utils import fmt_inr as _fmt_inr, sanitize_df


def fmt_inr(x, decimals: int = 0, symbol: bool = True) -> str:
    """PDF-safe rupee formatting: the built-in PDF fonts have no rupee glyph, so amounts are prefixed 'INR '."""
    s = _fmt_inr(x, decimals, symbol=False)
    return s if (s == 'n/a' or not symbol) else ('INR ' + s)


NAVY, TEAL, CHARCOAL = "#0B1B33", "#14B8A6", "#1F2937"
SEV_COL = {"Critical": "#B91C1C", "High": "#DC2626", "Medium": "#D97706", "Low": "#15803D"}


# ----------------------------------------------------------------------------------------
# Excel helpers
# ----------------------------------------------------------------------------------------
def _style_sheet(ws, df: pd.DataFrame, money_cols=(), pct_cols=()):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    fill = PatternFill("solid", fgColor="0B1B33")
    for c in ws[1]:
        c.fill, c.font, c.alignment = fill, Font(bold=True, color="FFFFFF"), Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    if len(df.columns):
        ws.auto_filter.ref = ws.dimensions
    for i, col in enumerate(df.columns, 1):
        width = min(max(len(str(col)), *(len(str(v)) for v in df[col].head(200))) + 2 if len(df) else len(str(col)) + 2, 60)
        ws.column_dimensions[get_column_letter(i)].width = max(width, 10)
        if col in money_cols:
            for cell in ws[get_column_letter(i)][1:]:
                cell.number_format = '#,##0.00'
        if col in pct_cols:
            for cell in ws[get_column_letter(i)][1:]:
                cell.number_format = '0.0'


def _write_book(sheets: list[tuple[str, pd.DataFrame, tuple, tuple]]) -> bytes:
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as xw:
        for name, df, money, pct in sheets:
            d = sanitize_df(df if len(df.columns) else pd.DataFrame({"info": ["No data available"]}))
            d = d.copy()
            for c in d.columns:
                if str(d[c].dtype).startswith("datetime"):
                    d[c] = d[c].dt.strftime("%Y-%m-%d")
            d.to_excel(xw, sheet_name=name[:31], index=False)
            _style_sheet(xw.sheets[name[:31]], d, money, pct)
    return bio.getvalue()


def _cover(title: str, filters: dict | None, notes: list[str]) -> pd.DataFrame:
    rows = [("Report", title), ("Generated", datetime.now().strftime("%d-%b-%Y %H:%M")), ("System", "Payroll Intelligence & Audit System")]
    if filters:
        for k, v in filters.items():
            if v:
                rows.append((f"Filter: {k}", ", ".join(map(str, v)) if isinstance(v, (list, tuple, set)) else str(v)))
    rows += [("Note", n) for n in notes]
    return pd.DataFrame(rows, columns=["Item", "Value"])


# ----------------------------------------------------------------------------------------
# Excel reports
# ----------------------------------------------------------------------------------------
def payroll_variance_excel(data: dict, rules: dict, view: pd.DataFrame, filters: dict | None = None) -> bytes:
    periods = sorted(view["period"].unique()) if len(view) else []
    mc = an.monthly_cost(view)
    if len(mc):
        mc["mom_change"] = mc["gross_pay"].diff()
        mc["mom_change_pct"] = 100 * mc["gross_pay"].pct_change()
    emp_var = pd.DataFrame()
    bridge = pd.DataFrame()
    if len(periods) >= 2:
        v = view[view["dup_seq"] == 0]
        pv = v.pivot_table(index=["employee_id", "department"], columns="period", values="gross_pay", aggfunc="sum").reset_index()
        pv["change_first_to_last"] = pv[periods[-1]].fillna(0) - pv[periods[0]].fillna(0)
        emp_var = pv.sort_values("change_first_to_last", key=abs, ascending=False)
        bridge = an.variance_bridge(view, periods[-2], periods[-1])
    dept = view.pivot_table(index="department", columns="period", values="gross_pay", aggfunc="sum").reset_index() if len(view) else pd.DataFrame()
    return _write_book([
        ("Cover", _cover("Payroll Variance Analysis", filters, ["Gross pay, INR. Bridge compares the two latest periods."]), (), ()),
        ("Monthly summary", mc, ("gross_pay", "net_pay", "total_cost", "employer_cost", "er_pf", "er_esi", "gratuity", "mom_change"), ("mom_change_pct",)),
        ("Variance bridge", bridge, ("amount",), ()),
        ("Department by month", dept, tuple(periods), ()),
        ("Employee variance", emp_var, tuple(periods) + ("change_first_to_last",), ()),
    ])


def overtime_excel(data: dict, rules: dict, view: pd.DataFrame, filters: dict | None = None) -> bytes:
    fr = an.overtime_frame(data, rules, view)
    summ = an.overtime_summary(fr, view)
    bd = an.overtime_by_department(fr, view)
    flagged = an.flag_high_overtime_departments(bd, summ, rules)
    mx, corr = an.overtime_vs_absenteeism(data, fr)
    ex = an.overtime_vs_exits(data, fr, filters)
    summary = pd.DataFrame([("Total overtime hours", summ["total_hours"]), ("Total overtime cost (INR)", summ["total_cost"]),
                            ("Overtime % of gross payroll", summ["pct_of_payroll"] if summ["pct_of_payroll"] is not None else "n/a"),
                            ("Correlation: overtime vs absence (employee level)", corr if corr is not None else "n/a (insufficient data)")],
                           columns=["Metric", "Value"])
    return _write_book([
        ("Cover", _cover("Overtime Analysis", filters, [f"High-overtime flag: department OT/payroll ratio >= {rules['high_overtime_ratio_vs_company']}x company ratio."]), (), ()),
        ("Summary", summary, (), ()),
        ("By department", flagged, ("ot_cost", "payroll_gross"), ("ot_pct_of_payroll", "ratio_vs_company")),
        ("By manager", an.overtime_by_manager(fr, view), ("ot_cost", "payroll_gross"), ("ot_pct_of_payroll",)),
        ("By employee", an.overtime_by_employee(fr), ("ot_cost",), ()),
        ("Monthly trend", an.overtime_monthly(fr), ("ot_cost",), ()),
        ("Overtime vs absence", mx, (), ()),
        ("Overtime vs exits", ex, (), ("attrition_pct",)),
        ("Detail", fr[["employee_id", "department", "period", "ot_hours", "ot_cost", "cost_basis", "rate_used"]] if len(fr) else fr, ("ot_cost", "rate_used"), ()),
    ])


def ctc_excel(data: dict, rules: dict, view: pd.DataFrame, filters: dict | None = None, budgets: dict | None = None) -> bytes:
    ct = an.ctc_table(data, rules)
    comp = an.ctc_composition(ct)
    bva = an.ctc_budget_vs_actual(view)
    bands = pd.DataFrame()
    if len(ct) and "band_position" in ct:
        bands = ct.groupby(["grade", "band_position"]).size().unstack(fill_value=0).reset_index()
    compa = ct.groupby("grade", as_index=False).agg(employees=("employee_id", "count"), avg_ctc=("annual_ctc", "mean"),
                                                    avg_compa_ratio=("compa_ratio", "mean")) if len(ct) else pd.DataFrame()
    money = ("annual_ctc", "monthly_ctc", "basic", "hra", "allowances", "employer_pf", "employer_esi", "gratuity_provision", "variable_annual",
             "components_annual", "ctc_gap", "band_min", "band_mid", "band_max", "annual_amount", "budget_ctc", "actual_cost", "variance", "avg_ctc")
    return _write_book([
        ("Cover", _cover("CTC Analysis", filters, ["Employer PF/ESI and gratuity are computed from the configured statutory rates (Settings)."]), (), ()),
        ("Employee CTC", ct, money, ()),
        ("Composition", comp, money, ()),
        ("Budget vs actual", bva, money, ()),
        ("Band position", bands, (), ()),
        ("Compa-ratio by grade", compa, money, ()),
    ])


def exception_register_excel(exc: pd.DataFrame, filters: dict | None = None, events: pd.DataFrame | None = None) -> bytes:
    cols = ["exception_key", "employee_id", "department", "period", "rule_name", "severity", "financial_impact", "impact_type", "status", "owner",
            "explanation", "recommended_action", "calculation", "corrective_action", "recovered_amount", "investigation_notes", "first_detected", "active"]
    d = exc[[c for c in cols if c in exc.columns]] if len(exc) else pd.DataFrame(columns=cols)
    s = services.exception_summary(exc) if len(exc) else {}
    summ = pd.DataFrame([("Active exceptions", s.get("total", 0)), ("Open (pending / verified)", s.get("open", 0)),
                         ("Leakage (INR)", s.get("leakage", 0.0)), ("Exposure (INR)", s.get("exposure", 0.0)),
                         ("Possible underpayment (INR)", s.get("underpayment", 0.0)), ("Recovered (INR)", s.get("recovered", 0.0))], columns=["Metric", "Value"])
    sheets = [("Cover", _cover("Employee Exception Register", filters, ["Leakage = probable overpayment; exposure = amount at risk; not additive with each other."]), (), ()),
              ("Summary", summ, (), ()),
              ("Register", d, ("financial_impact", "recovered_amount"), ())]
    if events is not None:
        sheets.append(("Event history", events, (), ()))
    return _write_book(sheets)


def data_quality_excel(engine, data: dict) -> bytes:
    scan = cleaning.scan(engine, data)
    counts = pd.DataFrame([(k, len(v) if k != "missing_values" else int(v["missing_rows"].sum()) if len(v) else 0) for k, v in scan.items()],
                          columns=["Check", "Findings"])
    load = pd.DataFrame([(schema_label(k), len(df)) for k, df in data.items()], columns=["Dataset", "Rows"])
    return _write_book([
        ("Cover", _cover("Data Quality Report", None, ["Detection only: nothing is deleted. Corrections are logged in Transformation history."]), (), ()),
        ("Overview", counts, (), ()), ("Datasets loaded", load, (), ()),
        ("Missing values", scan["missing_values"], (), ("pct",)),
        ("Duplicate employee IDs", scan["duplicate_employee_ids"], (), ()),
        ("Invalid dates", scan["invalid_dates"], (), ()),
        ("Salary formats", scan["salary_formats"], (), ()),
        ("Department variants", scan["department_variants"], (), ()),
        ("Unmatched employees", scan["unmatched_employees"], (), ()),
        ("Corrections log", cleaning.transform_history(engine), (), ()),
    ])


def schema_label(kind: str) -> str:
    import pais_schema as schema
    return schema.DATASETS[kind]["label"]


# ----------------------------------------------------------------------------------------
# PDF reports (ReportLab)
# ----------------------------------------------------------------------------------------
def _pdf_styles():
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    ss = getSampleStyleSheet()
    return dict(
        title=ParagraphStyle("t", parent=ss["Title"], textColor=colors.HexColor(NAVY), fontSize=22, leading=26, alignment=0),
        sub=ParagraphStyle("s", parent=ss["Normal"], textColor=colors.HexColor("#4B5563"), fontSize=10),
        h1=ParagraphStyle("h1", parent=ss["Heading1"], textColor=colors.HexColor(NAVY), fontSize=14, spaceBefore=12, spaceAfter=6),
        h2=ParagraphStyle("h2", parent=ss["Heading2"], textColor=colors.HexColor("#0F766E"), fontSize=11, spaceBefore=8, spaceAfter=4),
        body=ParagraphStyle("b", parent=ss["Normal"], fontSize=9, leading=12),
        small=ParagraphStyle("sm", parent=ss["Normal"], fontSize=7.5, leading=9.5, textColor=colors.HexColor("#374151")),
    )


def _table(rows, col_widths=None, header=True, font=8, sev_col=None):
    from reportlab.lib import colors
    from reportlab.platypus import Table, TableStyle
    t = Table(rows, colWidths=col_widths, repeatRows=1 if header else 0)
    st = [("FONTSIZE", (0, 0), (-1, -1), font), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D1D5DB")),
          ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F4F6")])]
    if header:
        st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(NAVY)), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]
    if sev_col is not None:
        for i, r in enumerate(rows[1:], 1):
            txt = r[sev_col] if not hasattr(r[sev_col], "text") else r[sev_col].text
            if txt in SEV_COL:
                st.append(("TEXTCOLOR", (sev_col, i), (sev_col, i), colors.HexColor(SEV_COL[txt])))
                st.append(("FONTNAME", (sev_col, i), (sev_col, i), "Helvetica-Bold"))
    t.setStyle(TableStyle(st))
    return t


def _footer(canvas, doc, title):
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColorRGB(0.4, 0.4, 0.4)
    canvas.drawString(36, 22, f"{title} · Confidential · Payroll Intelligence & Audit System")
    canvas.drawRightString(doc.pagesize[0] - 36, 22, f"Page {doc.page}")
    canvas.restoreState()


def _chart_png(fig, w=900, h=380) -> bytes | None:
    try:
        return fig.to_image(format="png", width=w, height=h, scale=2)
    except Exception:
        return None


def _para(text_, style):
    from reportlab.platypus import Paragraph
    from xml.sax.saxutils import escape
    return Paragraph(escape(str(text_).replace('\u20b9', 'INR ')), style)


def _kpi_rows(k: dict) -> list:
    def f(v, money=True):
        return "n/a" if v is None else (fmt_inr(v) if money else f"{v:,}")
    return [["Metric", "Value"],
            ["Latest period", k["latest_period"] or "n/a"], ["Headcount (latest period)", f(k["headcount"], False)],
            ["Gross payroll (latest period)", f(k["latest_gross"])], ["Total employer cost (all periods)", f(k["total_cost"])],
            ["Overtime paid", f(k["ot_cost"])], ["Open exceptions", f(k["open_exceptions"], False)], ["Open financial exposure", f(k["open_exposure"])],
            ["Recovered to date", f(k["recovered"])]]


def audit_report_pdf(data: dict, rules: dict, view: pd.DataFrame, exc: pd.DataFrame, run: dict | None, filters: dict | None = None,
                     ai_text: str | None = None, include_charts: bool = True) -> bytes:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, PageBreak, SimpleDocTemplate, Spacer
    import pais_charts as charts
    S = _pdf_styles()
    bio = io.BytesIO()
    doc = SimpleDocTemplate(bio, pagesize=landscape(A4), leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36, title="Payroll Audit Report")
    fl = []
    kp = an.headline_kpis(data, view, exc)
    summ = services.exception_summary(exc) if len(exc) else {"total": 0}
    fl += [_para("Payroll Audit Report", S["title"]),
           _para(f"Generated {datetime.now():%d-%b-%Y %H:%M} · Periods: {', '.join(an.all_periods(data)[:1] + an.all_periods(data)[-1:]) if an.all_periods(data) else 'none loaded'}", S["sub"])]
    if filters:
        fl.append(_para("Filters: " + "; ".join(f"{k}: {', '.join(map(str, v)) if isinstance(v, (list, tuple, set)) else v}" for k, v in filters.items() if v) or "none", S["sub"]))
    fl += [Spacer(1, 8), _para("1. Executive summary", S["h1"])]
    fl.append(_table(_kpi_rows(kp), [200, 160]))
    if summ["total"]:
        fl += [Spacer(1, 6), _para(
            f"The audit engine raised {summ['total']} active exception(s): {', '.join(f'{n} {s}' for s, n in summ['by_severity'].items())}. "
            f"Estimated leakage {fmt_inr(summ['leakage'])}; further amounts at risk {fmt_inr(summ['exposure'])}; possible underpayments {fmt_inr(summ['underpayment'])}. "
            "Leakage, exposure and underpayment are reported separately and must not be added together. "
            "Findings are indicators for human verification, not conclusions about individuals.", S["body"])]
    else:
        fl.append(_para("No active exceptions. Either no audit has been run on the loaded data or no rule fired.", S["body"]))
    if run and run.get("skipped"):
        fl += [_para("2. Rules not executed", S["h1"])]
        fl.append(_table([["Rule", "Reason"]] + [[audit_engine.RULE_NAMES.get(k, k), _para(v, S["small"])] for k, v in run["skipped"].items()], [200, 500]))
    if include_charts and len(exc):
        img = _chart_png(charts.severity_chart(exc), 700, 320)
        img2 = _chart_png(charts.leakage_by_rule(exc), 700, 320)
        if img:
            fl += [PageBreak(), _para("3. Exception profile", S["h1"]), Image(io.BytesIO(img), width=170 * mm, height=78 * mm)]
        if img2:
            fl += [Image(io.BytesIO(img2), width=170 * mm, height=78 * mm)]
    if len(exc):
        fl += [PageBreak(), _para("4. Findings by rule", S["h1"])]
        by_rule = exc[exc["active"]].groupby(["rule_name", "impact_type"]).agg(count=("exception_key", "count"), impact=("financial_impact", "sum")).reset_index().sort_values("impact", ascending=False)
        fl.append(_table([["Rule", "Impact type", "Count", "Financial impact (INR)"]] + [[r.rule_name, r.impact_type, r.count, fmt_inr(r.impact, symbol=False)] for r in by_rule.itertuples()], [280, 100, 60, 140]))
        fl += [PageBreak(), _para("5. Exception register (top 60 by severity and impact)", S["h1"])]
        top = exc[exc["active"]].head(60)
        rows = [["Employee", "Dept", "Period", "Rule", "Severity", "Impact (INR)", "Status", "Explanation", "Recommended action"]]
        for r in top.itertuples():
            rows.append([r.employee_id, _para(r.department, S["small"]), r.period, _para(r.rule_name, S["small"]), r.severity,
                         fmt_inr(r.financial_impact, symbol=False), r.status, _para(r.explanation, S["small"]), _para(r.recommended_action, S["small"])])
        fl.append(_table(rows, [42, 52, 40, 80, 38, 50, 40, 200, 170], font=7, sev_col=4))
        fl += [Spacer(1, 6), _para("Each exception's financial impact is traceable: the calculation string (inputs and arithmetic) is included in the Employee Exception Register workbook.", S["small"])]
    if ai_text:
        fl += [PageBreak(), _para("6. AI-assisted commentary (draft - requires human review)", S["h1"])]
        for para in ai_text.split("\n\n"):
            fl.append(_para(para.replace("\n", " "), S["body"]))
            fl.append(Spacer(1, 4))
    doc.build(fl, onFirstPage=lambda c, d: _footer(c, d, "Payroll Audit Report"), onLaterPages=lambda c, d: _footer(c, d, "Payroll Audit Report"))
    return bio.getvalue()


def executive_summary_pdf(data: dict, rules: dict, view: pd.DataFrame, exc: pd.DataFrame, filters: dict | None = None,
                          budgets: dict | None = None, ai_text: str | None = None) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, SimpleDocTemplate, Spacer
    import pais_charts as charts
    S = _pdf_styles()
    bio = io.BytesIO()
    doc = SimpleDocTemplate(bio, pagesize=A4, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36, title="Executive Management Summary")
    kp = an.headline_kpis(data, view, exc)
    fl = [_para("Executive Management Summary", S["title"]), _para(f"Payroll position and control environment · {datetime.now():%d-%b-%Y}", S["sub"]),
          Spacer(1, 8), _para("Key indicators", S["h1"]), _table(_kpi_rows(kp), [220, 160])]
    mc = an.monthly_cost(view)
    if len(mc) >= 2:
        first, last = mc.iloc[0], mc.iloc[-1]
        chg = 100 * (last.gross_pay - first.gross_pay) / first.gross_pay if first.gross_pay else float("nan")
        fl += [Spacer(1, 6), _para(f"Gross payroll moved from {fmt_inr(first.gross_pay)} in {first.period} to {fmt_inr(last.gross_pay)} in {last.period} "
                                   f"({chg:+.1f}%), with headcount {int(first.headcount)} → {int(last.headcount)}.", S["body"])]
    fr = an.overtime_frame(data, rules, view)
    if len(fr):
        so = an.overtime_summary(fr, view)
        fl.append(_para(f"Overtime: {so['total_hours']:,.0f} hours costing {fmt_inr(so['total_cost'])}"
                        + (f" ({so['pct_of_payroll']:.1f}% of gross payroll)." if so["pct_of_payroll"] is not None else "."), S["body"]))
        flagged = an.flag_high_overtime_departments(an.overtime_by_department(fr, view), so, rules)
        hi = flagged[flagged["high_overtime"]]
        if len(hi):
            fl.append(_para("Departments with unusually high overtime cost: " + ", ".join(hi["department"]) + ".", S["body"]))
    if len(exc):
        s = services.exception_summary(exc)
        fl += [_para("Control findings", S["h1"]),
               _para(f"{s['total']} active exceptions ({', '.join(f'{n} {k}' for k, n in s['by_severity'].items())}). Estimated leakage {fmt_inr(s['leakage'])}; "
                     f"exposure {fmt_inr(s['exposure'])}; recovered to date {fmt_inr(s['recovered'])}.", S["body"])]
        top = exc[exc["active"]].groupby("rule_name")["financial_impact"].sum().sort_values(ascending=False).head(5)
        fl.append(_table([["Top rules by financial impact", "INR"]] + [[k, fmt_inr(v, symbol=False)] for k, v in top.items()], [300, 120]))
    img = _chart_png(charts.monthly_cost_chart(view), 800, 340) if len(view) else None
    if img:
        fl += [Spacer(1, 6), Image(io.BytesIO(img), width=170 * mm, height=72 * mm)]
    bva = an.budget_vs_actual(view, budgets or {})
    if len(bva):
        t = bva.groupby("department")[["actual", "budget"]].sum()
        t["delta"] = t["actual"] - t["budget"]
        fl += [_para("Budget versus actual (employer cost)", S["h1"]),
               _table([["Department", "Actual", "Budget", "Variance"]] + [[d, fmt_inr(r.actual, symbol=False), fmt_inr(r.budget, symbol=False), fmt_inr(r.delta, symbol=False)] for d, r in t.iterrows()], [160, 90, 90, 90])]
    if ai_text:
        fl += [_para("Management commentary (AI-assisted draft)", S["h1"])] + [_para(p.replace("\n", " "), S["body"]) for p in ai_text.split("\n\n")]
    doc.build(fl, onFirstPage=lambda c, d: _footer(c, d, "Executive Management Summary"), onLaterPages=lambda c, d: _footer(c, d, "Executive Management Summary"))
    return bio.getvalue()
