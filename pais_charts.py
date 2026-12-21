"""Plotly chart builders. Each takes already-filtered data and returns a themed figure.

Charts never fabricate values: with no data they return a figure carrying an explanatory message.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

BG, PANEL, TEAL = "#0B1B33", "#1F2937", "#14B8A6"
GRID, TEXT, MUTED = "#2E3B52", "#F8FAFC", "#94A3B8"
RED, AMBER, GREEN = "#EF4444", "#F59E0B", "#22C55E"
SEV_COLORS = {"Critical": "#B91C1C", "High": RED, "Medium": AMBER, "Low": GREEN}
PALETTE = [TEAL, "#38BDF8", "#A78BFA", "#F59E0B", "#F472B6", "#34D399", "#94A3B8", "#FB923C"]


def _base(fig: go.Figure, title: str = "", height: int = 360) -> go.Figure:
    fig.update_layout(title=dict(text=title, font=dict(size=14, color=TEXT), x=0.01), paper_bgcolor=PANEL, plot_bgcolor=PANEL,
                      font=dict(family="Inter, Segoe UI, sans-serif", color=TEXT, size=12), height=height, margin=dict(l=48, r=20, t=48, b=40),
                      legend=dict(orientation="h", y=-0.2, font=dict(color=MUTED)), hoverlabel=dict(bgcolor=BG, font_color=TEXT))
    fig.update_xaxes(gridcolor=GRID, zerolinecolor=GRID, linecolor=GRID, tickfont=dict(color=MUTED))
    fig.update_yaxes(gridcolor=GRID, zerolinecolor=GRID, linecolor=GRID, tickfont=dict(color=MUTED))
    return fig


def empty(title: str, msg: str = "No data for the current selection") -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=msg, showarrow=False, font=dict(color=MUTED, size=13), xref="paper", yref="paper", x=0.5, y=0.5)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return _base(fig, title, 300)


def monthly_cost_chart(view: pd.DataFrame) -> go.Figure:
    from pais_analytics import monthly_cost
    mc = monthly_cost(view)
    if len(mc) == 0:
        return empty("Monthly payroll cost")
    fig = go.Figure()
    fig.add_bar(x=mc["period"], y=mc["gross_pay"], name="Gross pay", marker_color=TEAL, hovertemplate="%{x}<br>Gross ₹%{y:,.0f}<extra></extra>")
    fig.add_bar(x=mc["period"], y=mc["employer_cost"], name="Employer contributions + gratuity", marker_color="#38BDF8",
                hovertemplate="%{x}<br>Employer cost ₹%{y:,.0f}<extra></extra>")
    fig.add_scatter(x=mc["period"], y=mc["total_cost"], name="Total cost", mode="lines+markers", line=dict(color=AMBER, width=2))
    fig.update_layout(barmode="stack")
    fig.update_yaxes(title="INR", tickformat=",.2s")
    return _base(fig, "Monthly payroll cost")


def dept_payroll_chart(view: pd.DataFrame) -> go.Figure:
    from pais_analytics import dept_cost
    d = dept_cost(view)
    if len(d) == 0:
        return empty("Department-wise payroll")
    d = d.sort_values("total_cost")
    fig = go.Figure(go.Bar(y=d["department"], x=d["total_cost"], orientation="h", marker_color=TEAL, customdata=d[["headcount", "gross_pay"]],
                           hovertemplate="%{y}<br>Total cost ₹%{x:,.0f}<br>Gross ₹%{customdata[1]:,.0f}<br>Headcount %{customdata[0]}<extra></extra>"))
    fig.update_xaxes(tickformat=",.2s", title="INR (total employer cost)")
    return _base(fig, "Department-wise payroll")


def variance_bridge_chart(bridge: pd.DataFrame) -> go.Figure:
    if bridge is None or len(bridge) == 0:
        return empty("Payroll variance bridge", "Needs at least two payroll periods")
    measure = ["absolute" if k == "total" else "relative" for k in bridge["kind"]]
    fig = go.Figure(go.Waterfall(x=bridge["step"], y=bridge["amount"], measure=measure, connector=dict(line=dict(color=GRID)),
                                 increasing=dict(marker=dict(color=RED)), decreasing=dict(marker=dict(color=GREEN)),
                                 totals=dict(marker=dict(color=TEAL)), texttemplate="%{y:,.0f}", textposition="outside", textfont=dict(color=MUTED, size=10)))
    fig.update_yaxes(tickformat=",.2s", title="INR (gross)")
    fig.update_xaxes(tickangle=-25)
    return _base(fig, "Payroll variance bridge", 400)


def overtime_trend_chart(ot_monthly: pd.DataFrame) -> go.Figure:
    if len(ot_monthly) == 0 or ot_monthly["ot_cost"].sum() == 0:
        return empty("Overtime expenditure trend", "No overtime recorded for the selection")
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_bar(x=ot_monthly["period"], y=ot_monthly["ot_cost"], name="Overtime cost", marker_color=TEAL, secondary_y=False)
    fig.add_scatter(x=ot_monthly["period"], y=ot_monthly["ot_hours"], name="Hours", mode="lines+markers", line=dict(color=AMBER), secondary_y=True)
    fig.update_yaxes(title="INR", tickformat=",.2s", secondary_y=False)
    fig.update_yaxes(title="Hours", secondary_y=True, showgrid=False, rangemode="tozero")
    return _base(fig, "Overtime expenditure trend")


def ctc_composition_chart(comp: pd.DataFrame) -> go.Figure:
    if len(comp) == 0:
        return empty("CTC composition", "Load a salary structure to see CTC composition")
    fig = go.Figure(go.Pie(labels=comp["component"], values=comp["annual_amount"], hole=0.55, marker=dict(colors=PALETTE, line=dict(color=PANEL, width=2)),
                           textinfo="label+percent", hovertemplate="%{label}<br>₹%{value:,.0f}<extra></extra>"))
    return _base(fig, "CTC composition (annualised)")


def leakage_by_rule(exc: pd.DataFrame) -> go.Figure:
    if len(exc) == 0:
        return empty("Payroll leakage exposure", "Run the audit to see exposure by rule")
    d = exc[exc["active"] & exc["impact_type"].isin(["leakage", "exposure", "underpayment"])]
    if len(d) == 0:
        return empty("Payroll leakage exposure", "No monetary exceptions")
    g = d.groupby(["rule_name", "impact_type"], as_index=False)["financial_impact"].sum()
    order = g.groupby("rule_name")["financial_impact"].sum().sort_values().index
    colors = {"leakage": RED, "exposure": AMBER, "underpayment": "#38BDF8"}
    fig = go.Figure()
    for t in ("leakage", "exposure", "underpayment"):
        x = g[g["impact_type"] == t].set_index("rule_name")["financial_impact"].reindex(order).fillna(0)
        if x.sum() > 0:
            fig.add_bar(y=list(order), x=x.values, name=t.capitalize(), orientation="h", marker_color=colors[t])
    fig.update_layout(barmode="stack")
    fig.update_xaxes(tickformat=",.2s", title="INR")
    return _base(fig, "Payroll leakage exposure by rule", 400)


def severity_chart(exc: pd.DataFrame) -> go.Figure:
    if len(exc) == 0:
        return empty("Exception severity distribution", "Run the audit to see severities")
    d = exc[exc["active"]]["severity"].value_counts().reindex(["Critical", "High", "Medium", "Low"]).fillna(0)
    fig = go.Figure(go.Bar(x=d.index, y=d.values, marker_color=[SEV_COLORS[s] for s in d.index], text=d.values.astype(int), textposition="outside"))
    fig.update_yaxes(title="Exceptions")
    return _base(fig, "Exception severity distribution", 320)


def salary_band_chart(ct: pd.DataFrame) -> go.Figure:
    if len(ct) == 0 or "band_position" not in ct or (ct["band_position"] == "No band").all():
        return empty("Salary band distribution", "Load grade data with band min / mid / max to see band positions")
    g = ct.groupby(["grade", "band_position"]).size().unstack(fill_value=0)
    fig = go.Figure()
    for col, color in (("Below band", AMBER), ("Within band", GREEN), ("Above band", RED), ("No band", GRID)):
        if col in g:
            fig.add_bar(x=g.index, y=g[col], name=col, marker_color=color)
    fig.update_layout(barmode="stack")
    fig.update_yaxes(title="Employees")
    return _base(fig, "Salary band distribution")


def compa_ratio_chart(ct: pd.DataFrame) -> go.Figure:
    if len(ct) == 0 or ct["compa_ratio"].notna().sum() == 0:
        return empty("Compa-ratio distribution", "Needs salary structure and band midpoints")
    fig = go.Figure()
    for i, (g, d) in enumerate(ct.dropna(subset=["compa_ratio"]).groupby("grade")):
        fig.add_box(y=d["compa_ratio"], name=g, marker_color=PALETTE[i % len(PALETTE)], boxpoints="all", jitter=0.4, pointpos=0)
    fig.add_hline(y=1.0, line_dash="dash", line_color=MUTED, annotation_text="Midpoint")
    fig.update_yaxes(title="Compa-ratio")
    return _base(fig, "Compa-ratio by grade")


def headcount_vs_cost(view: pd.DataFrame) -> go.Figure:
    from pais_analytics import monthly_cost
    mc = monthly_cost(view)
    if len(mc) == 0:
        return empty("Headcount versus payroll cost")
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_bar(x=mc["period"], y=mc["total_cost"], name="Total cost", marker_color=TEAL, secondary_y=False)
    fig.add_scatter(x=mc["period"], y=mc["headcount"], name="Headcount", mode="lines+markers", line=dict(color=AMBER, width=2), secondary_y=True)
    fig.update_yaxes(title="INR", tickformat=",.2s", secondary_y=False)
    fig.update_yaxes(title="Employees paid", secondary_y=True, showgrid=False, rangemode="tozero")
    return _base(fig, "Headcount versus payroll cost")


def budget_vs_actual_chart(bva: pd.DataFrame, by: str = "department") -> go.Figure:
    if bva is None or len(bva) == 0:
        return empty("Budget versus actual expenditure", "No budgets configured - enter budgets in Settings or the CTC module")
    g = bva.groupby(by, as_index=False)[[c for c in ("actual", "budget", "actual_cost", "budget_ctc") if c in bva]].sum()
    a, b = ("actual", "budget") if "actual" in g else ("actual_cost", "budget_ctc")
    fig = go.Figure()
    fig.add_bar(x=g[by], y=g[b], name="Budget", marker_color=GRID)
    fig.add_bar(x=g[by], y=g[a], name="Actual", marker_color=[RED if x > y * 1.0 else TEAL for x, y in zip(g[a], g[b])])
    fig.update_layout(barmode="group")
    fig.update_yaxes(tickformat=",.2s", title="INR")
    return _base(fig, "Budget versus actual expenditure")


def ot_department_chart(flagged: pd.DataFrame) -> go.Figure:
    if len(flagged) == 0 or flagged["ot_cost"].sum() == 0:
        return empty("Overtime by department")
    d = flagged.sort_values("ot_cost")
    fig = go.Figure(go.Bar(y=d["department"], x=d["ot_cost"], orientation="h", marker_color=[RED if h else TEAL for h in d["high_overtime"]],
                           hovertemplate="%{y}<br>₹%{x:,.0f}<extra></extra>"))
    fig.update_xaxes(tickformat=",.2s", title="Overtime cost (red = unusually high vs company ratio)")
    return _base(fig, "Overtime cost by department")


def scatter_chart(df: pd.DataFrame, x: str, y: str, title: str, color: str | None = None) -> go.Figure:
    if len(df) == 0:
        return empty(title, "Not enough data")
    fig = go.Figure(go.Scatter(x=df[x], y=df[y], mode="markers", marker=dict(color=TEAL, size=8, opacity=0.8),
                               text=df.get(color) if color else None, hovertemplate="%{text}<br>%{x}, %{y}<extra></extra>" if color else None))
    fig.update_xaxes(title=x.replace("_", " "))
    fig.update_yaxes(title=y.replace("_", " "))
    return _base(fig, title)
