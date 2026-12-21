"""Small shared helpers (formatting, spreadsheet-safe strings)."""
from __future__ import annotations

import math

import pandas as pd


def fmt_inr(x, decimals: int = 0, symbol: bool = True) -> str:
    """Format a number with Indian digit grouping (12,34,567)."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    neg = x < 0
    x = abs(float(x))
    s = f"{x:.{decimals}f}"
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    out = whole + (("." + frac) if frac else "")
    return ("-" if neg else "") + ("₹" if symbol else "") + out


def fmt_compact_inr(x) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    a = abs(x)
    sign = "-" if x < 0 else ""
    if a >= 1e7:
        return f"{sign}₹{a / 1e7:.2f} Cr"
    if a >= 1e5:
        return f"{sign}₹{a / 1e5:.2f} L"
    return f"{sign}₹{a:,.0f}"


def safe_cell(v):
    """Neutralise spreadsheet formula injection in exported strings."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def sanitize_df(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if out[c].dtype == object or str(out[c].dtype).startswith("str"):
            out[c] = out[c].map(safe_cell)
    return out
