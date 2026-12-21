"""Optional statistical anomaly detection (scikit-learn IsolationForest + robust z-scores).

Output is a *review list*, never a conclusion: a high score means 'statistically unusual', not
'fraudulent'. Rows are never removed from the data.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def robust_z(s: pd.Series) -> pd.Series:
    med = s.median()
    mad = (s - med).abs().median()
    if not mad or np.isnan(mad):
        sd = s.std()
        return (s - med) / sd if sd and not np.isnan(sd) else pd.Series(0.0, index=s.index)
    return 0.6745 * (s - med) / mad


def payroll_anomalies(view: pd.DataFrame, contamination: float = 0.03, min_rows: int = 30, seed: int = 7) -> pd.DataFrame:
    """Score employee-months. Features are scale-free ratios so grades compare fairly."""
    cols = ["employee_id", "department", "period", "gross_pay", "bonus", "overtime_pay", "paid_days", "cal_days"]
    if len(view) < min_rows:
        return pd.DataFrame(columns=cols + ["anomaly_score", "reasons"])
    v = view[view["dup_seq"] == 0].copy() if "dup_seq" in view else view.copy()
    g = v.groupby("employee_id")["gross_pay"]
    v["gross_vs_own_median"] = v["gross_pay"] / g.transform("median").replace(0, np.nan)
    v["bonus_ratio"] = v["bonus"].fillna(0) / v["gross_pay"].replace(0, np.nan)
    v["ot_ratio"] = v["overtime_pay"].fillna(0) / v["gross_pay"].replace(0, np.nan)
    v["paid_ratio"] = v["paid_days"] / v["cal_days"]
    v["dept_z"] = v.groupby(["department", "period"])["gross_pay"].transform(robust_z)
    feats = ["gross_vs_own_median", "bonus_ratio", "ot_ratio", "paid_ratio", "dept_z"]
    X = v[feats].replace([np.inf, -np.inf], np.nan).fillna(0.0)
    from sklearn.ensemble import IsolationForest
    model = IsolationForest(n_estimators=200, contamination=contamination, random_state=seed)
    model.fit(X)
    v["anomaly_score"] = -model.score_samples(X)
    flagged = v[model.predict(X) == -1].copy()
    reasons = []
    for r in flagged.itertuples():
        why = []
        if r.gross_vs_own_median and abs(r.gross_vs_own_median - 1) > 0.25:
            why.append(f"gross {100 * (r.gross_vs_own_median - 1):+.0f}% vs the employee's own median")
        if r.bonus_ratio and r.bonus_ratio > 0.2:
            why.append(f"bonus is {100 * r.bonus_ratio:.0f}% of gross")
        if r.ot_ratio and r.ot_ratio > 0.25:
            why.append(f"overtime is {100 * r.ot_ratio:.0f}% of gross")
        if abs(r.dept_z) > 3:
            why.append(f"gross is {r.dept_z:+.1f} robust SD from the department/month norm")
        reasons.append("; ".join(why) or "unusual combination of features")
    flagged["reasons"] = reasons
    return flagged.sort_values("anomaly_score", ascending=False)[cols + ["anomaly_score", "reasons"]].reset_index(drop=True)


def amount_outliers(view: pd.DataFrame, z: float = 3.5) -> pd.DataFrame:
    """Department/month gross-pay outliers using robust z-scores (reviewable, never removed)."""
    if len(view) == 0:
        return pd.DataFrame(columns=["employee_id", "department", "period", "gross_pay", "robust_z"])
    v = view[view["dup_seq"] == 0].copy() if "dup_seq" in view else view.copy()
    v["robust_z"] = v.groupby(["department", "period"])["gross_pay"].transform(robust_z)
    return v[v["robust_z"].abs() >= z][["employee_id", "department", "period", "gross_pay", "robust_z"]].sort_values("robust_z", key=abs, ascending=False)


def benford_first_digit(amounts: pd.Series) -> pd.DataFrame:
    a = amounts.dropna()
    a = a[a > 0]
    if len(a) < 50:
        return pd.DataFrame(columns=["digit", "observed_pct", "expected_pct"])
    first = a.astype(float).map(lambda x: int(str(f"{x:.6e}")[0]))
    obs = first.value_counts(normalize=True).reindex(range(1, 10), fill_value=0) * 100
    exp = pd.Series({d: 100 * np.log10(1 + 1 / d) for d in range(1, 10)})
    return pd.DataFrame({"digit": range(1, 10), "observed_pct": obs.values, "expected_pct": exp.values})
