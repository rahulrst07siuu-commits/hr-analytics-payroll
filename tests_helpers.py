"""Builders for small, fully-controlled datasets used by the rule unit tests."""
from __future__ import annotations

import calendar

import numpy as np
import pandas as pd

import pais_analytics as an
import pais_config as config
import pais_schema as schema
import pais_security as security


def frame(kind: str, rows: list[dict]) -> pd.DataFrame:
    base = an.empty_frame(kind)
    if not rows:
        return base
    df = pd.DataFrame(rows)
    for c in base.columns:
        if c not in df.columns:
            df[c] = np.nan if str(base[c].dtype) == "float64" else None
    for c in schema.typed_columns(kind, "date"):
        df[c] = pd.to_datetime(df[c], errors="coerce")
    for c in schema.typed_columns(kind, "number"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["_row_id"] = np.arange(len(df))
    df["_source"] = "test"
    return df[list(base.columns)]


def cal(period: str) -> int:
    return calendar.monthrange(int(period[:4]), int(period[5:]))[1]


def emp(eid="E1", dept="Finance", grade="G2", join="2020-01-01", exit=None, status="Active", pan=None, bank=None, name="Test Person"):
    return dict(employee_id=eid, employee_name=name, department=dept, grade=grade, join_date=join, exit_date=exit, last_working_date=exit, status=status,
                pan_hash=security.keyed_hash(pan, "pan") if pan else None, bank_account_hash=security.keyed_hash(bank, "bank") if bank else None)


def pay(eid="E1", period="2025-07", paid=None, basic=20000, hra=10000, allow=5000, bonus=0, ot=0, other=0, pf=1800, esi=0, erpf=1800, eresi=0, **kw):
    c = cal(period)
    paid = c if paid is None else paid
    gross = basic + hra + allow + bonus + ot + other
    d = dict(employee_id=eid, period=period, paid_days=paid, basic=basic, hra=hra, allowances=allow, bonus=bonus, overtime_pay=ot, other_earnings=other,
             gross_pay=gross, pf_employee=pf, esi_employee=esi, professional_tax=200, tds=0, net_pay=gross - pf - esi - 200, employer_pf=erpf, employer_esi=eresi)
    d.update(kw)
    return d


def att(eid="E1", period="2025-07", lop=0, present=None):
    c = cal(period)
    return dict(employee_id=eid, period=period, calendar_days=c, days_present=c - lop if present is None else present, paid_leave=0, weekly_off_holidays=0, lop_days=lop)


def struct(eid="E1", basic=20000, hra=10000, allow=5000, annual=453144, variable=0, eff="2025-01-01"):
    return dict(employee_id=eid, annual_ctc=annual, basic=basic, hra=hra, allowances=allow, variable_pay=variable, effective_from=eff)


def bonus(eid="E1", period="2025-07", amount=10000, status="Approved", by="CFO"):
    return dict(employee_id=eid, period=period, bonus_amount=amount, approval_status=status, approved_by=by, approval_date=None)


def ot(eid="E1", period="2025-07", hours=10, amount=None):
    return dict(employee_id=eid, period=period, ot_hours=hours, approved_hours=hours, ot_rate=None, ot_amount=amount, approval_status="Approved")


def bundle(emps=None, pays=None, atts=None, structs=None, bonuses=None, ots=None, perf=None) -> dict:
    d = an.empty_data()
    for kind, rows in (("employee_master", emps), ("payroll_register", pays), ("attendance", atts), ("salary_structure", structs),
                       ("bonus_register", bonuses), ("overtime", ots), ("performance_grade", perf)):
        if rows is not None:
            d[kind] = frame(kind, rows)
    return d


RULES = config.default_rules()


def rules(**over) -> dict:
    r = config.default_rules()
    r.update(over)
    return r
