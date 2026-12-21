"""Premium financial-control terminal theme and small UI helpers."""
from __future__ import annotations

import html

import pandas as pd
import streamlit as st

from pais_utils import fmt_compact_inr, fmt_inr

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="css"], .stApp, button, input, textarea, select { font-family: 'Inter','Segoe UI',sans-serif !important; }
.stApp { background: #0B1B33; }
section[data-testid="stSidebar"] { background: #111F36; border-right: 1px solid #263550; }
header[data-testid="stHeader"] { background: rgba(11,27,51,0.85); }
h1, h2, h3 { letter-spacing: -0.01em; font-weight: 600 !important; }
.block-container { padding-top: 1.6rem; max-width: 1500px; }
.pais-title { font-size: 1.55rem; font-weight: 700; margin: 0; }
.pais-sub { color: #94A3B8; font-size: 0.86rem; margin: 2px 0 14px 0; }
.pais-brand { font-weight: 700; letter-spacing: .12em; font-size: .78rem; color: #14B8A6; }
.pais-kpi { background: #1F2937; border: 1px solid #2E3B52; border-left: 3px solid #14B8A6; border-radius: 6px; padding: 12px 14px; height: 100%; }
.pais-kpi.red { border-left-color: #EF4444; } .pais-kpi.amber { border-left-color: #F59E0B; } .pais-kpi.green { border-left-color: #22C55E; }
.pais-kpi .l { color: #94A3B8; font-size: .7rem; text-transform: uppercase; letter-spacing: .08em; }
.pais-kpi .v { font-size: 1.45rem; font-weight: 700; margin-top: 2px; font-variant-numeric: tabular-nums; }
.pais-kpi .s { color: #94A3B8; font-size: .72rem; margin-top: 2px; }
.pais-pill { display:inline-block; padding: 1px 9px; border-radius: 10px; font-size: .72rem; font-weight: 600; }
.pill-Critical { background:#7F1D1D; color:#FECACA; } .pill-High { background:#991B1B; color:#FEE2E2; }
.pill-Medium { background:#92400E; color:#FDE68A; } .pill-Low { background:#14532D; color:#BBF7D0; }
.pais-note { background:#1F2937; border:1px solid #2E3B52; border-radius:6px; padding:10px 14px; color:#CBD5E1; font-size:.85rem; }
.pais-empty { background:#1F2937; border:1px dashed #3B4A66; border-radius:8px; padding:28px; text-align:center; color:#94A3B8; }
div[data-testid="stDataFrame"] { border: 1px solid #2E3B52; border-radius: 6px; }
button[kind="primary"] { background:#14B8A6 !important; color:#06241F !important; font-weight:600 !important; border:0 !important; }
.stTabs [data-baseweb="tab"] { color:#94A3B8; } .stTabs [aria-selected="true"] { color:#14B8A6 !important; }
footer { visibility: hidden; }

:root { color-scheme: dark; }
.stApp, .stApp p, .stApp span, .stApp label, .stApp li, .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5, .stApp h6,
[data-testid="stMarkdownContainer"], [data-testid="stCaptionContainer"], [data-testid="stMetricValue"], [data-testid="stMetricLabel"] { color: #F8FAFC; }
[data-testid="stCaptionContainer"], .stApp small { color: #94A3B8; }
input, textarea, [data-baseweb="select"] > div, [data-baseweb="input"] > div { background-color: #1F2937 !important; color: #F8FAFC !important; border-color: #2E3B52 !important; }
[data-baseweb="popover"] *, [data-baseweb="menu"] * { background-color: #1F2937; color: #F8FAFC; }
button[kind="secondary"] { background:#1F2937; color:#F8FAFC; border:1px solid #2E3B52; }
[data-testid="stAlert"], [data-testid="stAlertContainer"], div[role="alert"] { background: #1F2937 !important; border: 1px solid #3B4A66; }
[data-testid="stAlert"] *, [data-testid="stAlertContainer"] *, div[role="alert"] * { color: #F8FAFC !important; }
[data-testid="stFileUploaderDropzone"] { background: #1F2937 !important; border: 1px dashed #3B4A66; }
[data-testid="stFileUploaderDropzone"] * { color: #CBD5E1 !important; }
pre, code, [data-testid="stCode"] { background: #111F36 !important; color: #E2E8F0 !important; }
[data-testid="stExpander"] details { border-color: #2E3B52; background: transparent; }
</style>
"""


def inject() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def page_header(title: str, subtitle: str = "") -> None:
    st.markdown(f'<div class="pais-title">{html.escape(title)}</div><div class="pais-sub">{html.escape(subtitle)}</div>', unsafe_allow_html=True)


def kpi(label: str, value: str | None, sub: str = "", tone: str = "") -> str:
    v = value if value is not None else "n/a"
    return (f'<div class="pais-kpi {tone}"><div class="l">{html.escape(label)}</div><div class="v">{html.escape(str(v))}</div>'
            f'<div class="s">{html.escape(sub)}</div></div>')


def kpi_row(items: list[tuple]) -> None:
    """items: (label, value, sub, tone). Value None renders 'n/a' - never an invented number."""
    cols = st.columns(len(items))
    for c, it in zip(cols, items):
        label, value, *rest = it
        c.markdown(kpi(label, value, *(rest + ["", ""])[:2]), unsafe_allow_html=True)


def money(x, compact: bool = True) -> str | None:
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return None
    return fmt_compact_inr(x) if compact else fmt_inr(x)


def empty_state(msg: str, hint: str = "Open 'Data Hub' in the sidebar to upload files or load the sample dataset.") -> None:
    st.markdown(f'<div class="pais-empty"><b>{html.escape(msg)}</b><br><span style="font-size:.85rem">{html.escape(hint)}</span></div>', unsafe_allow_html=True)


def note(msg: str) -> None:
    st.markdown(f'<div class="pais-note">{html.escape(msg)}</div>', unsafe_allow_html=True)


def table(df: pd.DataFrame, key: str, height: int = 420, search: bool = True, money_cols: tuple = (), pct_cols: tuple = (), download: bool = True) -> pd.DataFrame:
    """Searchable table (substring search across all columns). Returns the filtered frame."""
    if df is None or len(df) == 0:
        st.caption("No rows to display.")
        return df
    shown = df
    if search:
        q = st.text_input("Search table", key=f"{key}_q", placeholder="Type to filter rows…", label_visibility="collapsed")
        if q:
            mask = shown.astype(str).apply(lambda c: c.str.contains(q, case=False, na=False, regex=False)).any(axis=1)
            shown = shown[mask]
    cfg = {}
    for c in money_cols:
        if c in shown.columns:
            cfg[c] = st.column_config.NumberColumn(c.replace("_", " ").title(), format="%.2f")
    for c in pct_cols:
        if c in shown.columns:
            cfg[c] = st.column_config.NumberColumn(c.replace("_", " ").title(), format="%.1f")
    st.dataframe(shown, width="stretch", height=min(height, 38 + 35 * (len(shown) + 1)), hide_index=True, column_config=cfg or None, key=f"{key}_df")
    cap = f"{len(shown):,} of {len(df):,} rows"
    st.caption(cap)
    return shown


def sev_style(df: pd.DataFrame, col: str = "severity"):
    colors = {"Critical": "#7F1D1D", "High": "#991B1B", "Medium": "#92400E", "Low": "#14532D"}
    return df.style.map(lambda v: f"background-color:{colors.get(v, '')};color:#fff" if v in colors else "", subset=[col])
