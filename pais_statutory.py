"""Deterministic statutory (PF / ESI / gratuity) calculations. All financial maths lives in Python, never in AI."""
from __future__ import annotations

import numpy as np
import pandas as pd


def expected_pf_employee(basic, rules: dict):
    base = np.minimum(basic, rules["pf_wage_ceiling"]) if rules.get("pf_apply_ceiling", True) else basic
    return np.round(base * rules["pf_employee_rate"] / 100.0)


def expected_pf_employer(basic, rules: dict):
    base = np.minimum(basic, rules["pf_wage_ceiling"]) if rules.get("pf_apply_ceiling", True) else basic
    return np.round(base * rules["pf_employer_rate"] / 100.0)


def expected_esi_employee(gross, rules: dict):
    gross = pd.Series(gross) if not isinstance(gross, (pd.Series, float, int, np.ndarray)) else gross
    elig = np.asarray(gross) <= rules["esi_wage_ceiling"]
    return np.where(elig, np.ceil(np.asarray(gross, dtype=float) * rules["esi_employee_rate"] / 100.0), 0.0)


def expected_esi_employer(gross, rules: dict):
    elig = np.asarray(gross) <= rules["esi_wage_ceiling"]
    return np.where(elig, np.ceil(np.asarray(gross, dtype=float) * rules["esi_employer_rate"] / 100.0), 0.0)


def gratuity_provision(basic, rules: dict):
    return np.round(np.asarray(basic, dtype=float) * rules["gratuity_pct_of_basic"] / 100.0)


def statutory_check(pay: pd.DataFrame, rules: dict) -> pd.DataFrame:
    """Compare recorded PF / ESI with statutory expectations. `pay` needs basic, gross_pay and recorded columns."""
    out = pay[["employee_id", "period"]].copy()
    if "department" in pay:
        out["department"] = pay["department"]
    basic = pay["basic"].astype(float)
    gross = pay["gross_pay"].astype(float)
    out["basic"], out["gross_pay"] = basic, gross
    out["pf_employee_recorded"] = pay["pf_employee"]
    out["pf_employee_expected"] = np.where(basic.notna(), expected_pf_employee(basic.fillna(0), rules), np.nan)
    out["pf_employee_variance"] = out["pf_employee_recorded"] - out["pf_employee_expected"]
    out["employer_pf_recorded"] = pay["employer_pf"]
    out["employer_pf_expected"] = np.where(basic.notna(), expected_pf_employer(basic.fillna(0), rules), np.nan)
    out["employer_pf_variance"] = out["employer_pf_recorded"] - out["employer_pf_expected"]
    out["esi_employee_recorded"] = pay["esi_employee"]
    out["esi_employee_expected"] = np.where(gross.notna(), expected_esi_employee(gross.fillna(0), rules), np.nan)
    out["esi_employee_variance"] = out["esi_employee_recorded"].fillna(0) - out["esi_employee_expected"]
    out["employer_esi_recorded"] = pay["employer_esi"]
    out["employer_esi_expected"] = np.where(gross.notna(), expected_esi_employer(gross.fillna(0), rules), np.nan)
    out["employer_esi_variance"] = out["employer_esi_recorded"].fillna(0) - out["employer_esi_expected"]
    tol = rules["statutory_tolerance_amount"]
    var_cols = ["pf_employee_variance", "employer_pf_variance", "esi_employee_variance", "employer_esi_variance"]
    # a variance only counts when the recorded column exists for that row (pf/esi recorded present)
    flags = []
    for vc, rc in [("pf_employee_variance", "pf_employee_recorded"), ("employer_pf_variance", "employer_pf_recorded"),
                   ("esi_employee_variance", "esi_employee_recorded"), ("employer_esi_variance", "employer_esi_recorded")]:
        if rc.startswith("esi"):
            # blank ESI cells mean 'not deducted'; only check when the dataset has an ESI column at all
            have = pd.Series(bool(out[rc].notna().any()), index=out.index)
        else:
            have = out[rc].notna()
        flags.append(have & (out[vc].abs() > tol))
    out["non_compliant"] = np.logical_or.reduce(flags) if flags else False
    out["total_abs_variance"] = out[var_cols].abs().where(np.vstack([f.values for f in flags]).T, 0).sum(axis=1)
    return out
