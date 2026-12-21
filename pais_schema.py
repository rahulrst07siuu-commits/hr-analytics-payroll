"""Canonical dataset definitions and header synonyms used by the column-mapping engine.

Companies never share identical column names, so every canonical field carries a list of
synonyms. The mapping UI always lets the user override the automatic suggestion.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

# field types: text, id, date, number, period, status, pan, bank
DATASETS: dict[str, dict] = {
    "employee_master": {
        "label": "Employee Master",
        "permission": "upload_employee_master",
        "fields": {
            "employee_id": dict(type="id", required=True, label="Employee ID",
                                syn=["employee id", "emp id", "empid", "emp code", "employee code", "empcode", "staff id",
                                     "emp no", "employee no", "employee number", "ecode", "personnel number", "pers no",
                                     "staff no", "associate id", "worker id", "code"]),
            "employee_name": dict(type="text", label="Employee name",
                                  syn=["employee name", "emp name", "name", "full name", "staff name", "associate name"]),
            "department": dict(type="text", required=True, label="Department",
                               syn=["department", "dept", "dept name", "department name", "division", "function", "cost center"]),
            "grade": dict(type="text", label="Grade",
                          syn=["grade", "band", "level", "job grade", "employee grade", "pay grade", "emp grade"]),
            "designation": dict(type="text", label="Designation",
                                syn=["designation", "title", "job title", "position", "role"]),
            "manager": dict(type="text", label="Manager",
                            syn=["manager", "reporting manager", "reports to", "supervisor", "line manager", "manager name", "rm"]),
            "location": dict(type="text", label="Location",
                             syn=["location", "branch", "site", "plant", "city", "work location", "unit"]),
            "join_date": dict(type="date", label="Join date",
                              syn=["join date", "joining date", "date of joining", "doj", "hire date", "date joined", "start date"]),
            "exit_date": dict(type="date", label="Exit date",
                              syn=["exit date", "resignation date", "date of exit", "dol", "date of leaving", "separation date",
                                   "termination date", "relieving date"]),
            "last_working_date": dict(type="date", label="Last working date",
                                      syn=["last working date", "lwd", "last working day", "last day", "last date of work"]),
            "status": dict(type="status", label="Status",
                           syn=["status", "employee status", "emp status", "active status", "employment status"]),
            "pan": dict(type="pan", label="PAN", pii=True,
                        syn=["pan", "pan no", "pan number", "permanent account number", "pan card"]),
            "bank_account": dict(type="bank", label="Bank account", pii=True,
                                 syn=["bank account", "bank account no", "bank account number", "account number", "account no",
                                      "a/c no", "acct no", "bank ac", "bank a/c no"]),
        },
    },
    "attendance": {
        "label": "Attendance Register",
        "permission": "upload_attendance",
        "fields": {
            "employee_id": dict(type="id", required=True, label="Employee ID", syn=[]),
            "period": dict(type="period", required=True, label="Period (month)",
                           syn=["period", "month", "payroll month", "pay period", "attendance month", "for month", "salary month"]),
            "calendar_days": dict(type="number", label="Calendar days",
                                  syn=["calendar days", "days in month", "total days", "month days", "cal days"]),
            "days_present": dict(type="number", required=True, label="Days present",
                                 syn=["days present", "present days", "present", "days worked", "worked days", "attended days"]),
            "paid_leave": dict(type="number", label="Paid leave",
                               syn=["paid leave", "leave days", "leaves taken", "pl", "paid leaves", "leave"]),
            "weekly_off_holidays": dict(type="number", label="Weekly offs & holidays",
                                        syn=["weekly off holidays", "weekly off", "holidays", "wo", "week offs", "weekoff and holidays", "wo ph"]),
            "lop_days": dict(type="number", label="Loss of pay days",
                             syn=["lop days", "lop", "loss of pay", "unpaid leave", "absent days", "unpaid days", "lwp", "days absent"]),
        },
    },
    "payroll_register": {
        "label": "Payroll Register",
        "permission": "upload_payroll_register",
        "fields": {
            "employee_id": dict(type="id", required=True, label="Employee ID", syn=[]),
            "period": dict(type="period", required=True, label="Period (month)",
                           syn=["period", "month", "payroll month", "pay period", "salary month", "pay month"]),
            "paid_days": dict(type="number", label="Paid days",
                              syn=["paid days", "days paid", "payable days", "pay days", "salary days", "days payable"]),
            "basic": dict(type="number", label="Basic", syn=["basic", "basic salary", "basic pay", "basic earned", "basic wages"]),
            "hra": dict(type="number", label="HRA", syn=["hra", "house rent allowance", "house rent", "hra earned"]),
            "allowances": dict(type="number", label="Allowances",
                               syn=["allowances", "allowance", "special allowance", "other allowances", "fixed allowances", "conveyance and other"]),
            "bonus": dict(type="number", label="Bonus", syn=["bonus", "incentive", "performance bonus", "bonus paid", "ex gratia"]),
            "overtime_pay": dict(type="number", label="Overtime pay",
                                 syn=["overtime pay", "ot pay", "overtime amount", "ot amount", "overtime", "ot earnings"]),
            "other_earnings": dict(type="number", label="Other earnings",
                                   syn=["other earnings", "other earning", "arrears", "misc earnings", "other pay"]),
            "gross_pay": dict(type="number", required=True, label="Gross pay",
                              syn=["gross pay", "gross salary", "gross earnings", "total earnings", "gross", "total gross"]),
            "pf_employee": dict(type="number", label="PF (employee)",
                                syn=["pf employee", "employee pf", "pf", "provident fund", "pf deduction", "epf"]),
            "esi_employee": dict(type="number", label="ESI (employee)",
                                 syn=["esi employee", "employee esi", "esi", "esic", "esi deduction"]),
            "professional_tax": dict(type="number", label="Professional tax", syn=["professional tax", "pt", "prof tax", "p tax"]),
            "tds": dict(type="number", label="TDS", syn=["tds", "income tax", "tax deducted", "it tds"]),
            "other_deductions": dict(type="number", label="Other deductions",
                                     syn=["other deductions", "other deduction", "misc deductions", "recoveries", "loan recovery"]),
            "net_pay": dict(type="number", label="Net pay",
                            syn=["net pay", "net salary", "net payable", "take home", "net amount", "net"]),
            "employer_pf": dict(type="number", label="PF (employer)",
                                syn=["employer pf", "pf employer", "er pf", "employer provident fund", "pf er"]),
            "employer_esi": dict(type="number", label="ESI (employer)",
                                 syn=["employer esi", "esi employer", "er esi", "esic employer", "esi er"]),
            "payment_ref": dict(type="text", label="Payment reference",
                                syn=["payment ref", "payment reference", "txn ref", "utr", "transaction id", "payment id", "voucher no"]),
            "payment_date": dict(type="date", label="Payment date", syn=["payment date", "pay date", "paid on", "date of payment", "credit date"]),
            "bank_account": dict(type="bank", label="Bank account (paid to)", pii=True,
                                 syn=["bank account", "bank account no", "account number", "account no", "a/c no", "paid to account"]),
        },
    },
    "salary_structure": {
        "label": "Salary Structure",
        "permission": "upload_salary_structure",
        "fields": {
            "employee_id": dict(type="id", required=True, label="Employee ID", syn=[]),
            "annual_ctc": dict(type="number", required=True, label="Annual CTC",
                               syn=["annual ctc", "ctc", "annual cost to company", "cost to company", "total ctc", "ctc pa", "ctc per annum"]),
            "basic": dict(type="number", label="Basic (monthly)", syn=["basic", "basic monthly", "monthly basic", "basic salary", "basic pay"]),
            "hra": dict(type="number", label="HRA (monthly)", syn=["hra", "hra monthly", "monthly hra", "house rent allowance"]),
            "allowances": dict(type="number", label="Allowances (monthly)",
                               syn=["allowances", "allowances monthly", "special allowance", "monthly allowances", "other allowances"]),
            "variable_pay": dict(type="number", label="Variable pay (annual)",
                                 syn=["variable pay", "variable", "annual variable", "performance pay", "bonus target", "variable annual"]),
            "effective_from": dict(type="date", label="Effective from",
                                   syn=["effective from", "effective date", "revision date", "wef", "w e f", "applicable from"]),
        },
    },
    "overtime": {
        "label": "Overtime Register",
        "permission": "upload_overtime",
        "fields": {
            "employee_id": dict(type="id", required=True, label="Employee ID", syn=[]),
            "period": dict(type="period", required=True, label="Period (month)", syn=["period", "month", "ot month", "payroll month"]),
            "ot_hours": dict(type="number", required=True, label="Overtime hours",
                             syn=["ot hours", "overtime hours", "ot hrs", "overtime hrs", "hours", "total ot hours", "ot"]),
            "approved_hours": dict(type="number", label="Approved hours", syn=["approved hours", "approved ot hours", "sanctioned hours"]),
            "ot_rate": dict(type="number", label="Hourly OT rate", syn=["ot rate", "overtime rate", "rate per hour", "hourly rate"]),
            "ot_amount": dict(type="number", label="OT amount", syn=["ot amount", "overtime amount", "amount", "ot value"]),
            "approval_status": dict(type="status", label="Approval status", syn=["approval status", "status", "approved", "ot approval"]),
        },
    },
    "performance_grade": {
        "label": "Performance and Grade Data",
        "permission": "upload_performance_grade",
        "fields": {
            "employee_id": dict(type="id", label="Employee ID", syn=[]),
            "grade": dict(type="text", required=True, label="Grade", syn=["grade", "band", "level", "job grade", "pay grade"]),
            "rating": dict(type="number", label="Performance rating", syn=["rating", "performance rating", "appraisal rating", "score", "pms rating"]),
            "band_min": dict(type="number", label="Band minimum (annual)", syn=["band min", "min", "minimum", "range min", "band minimum", "salary min"]),
            "band_mid": dict(type="number", label="Band midpoint (annual)", syn=["band mid", "mid", "midpoint", "range mid", "band midpoint", "median", "salary mid"]),
            "band_max": dict(type="number", label="Band maximum (annual)", syn=["band max", "max", "maximum", "range max", "band maximum", "salary max"]),
        },
    },
    "bonus_register": {
        "label": "Bonus and Approval Register",
        "permission": "upload_bonus_register",
        "fields": {
            "employee_id": dict(type="id", required=True, label="Employee ID", syn=[]),
            "period": dict(type="period", required=True, label="Payout period (month)", syn=["period", "month", "payout month", "payroll month", "paid in"]),
            "bonus_amount": dict(type="number", required=True, label="Approved / proposed bonus amount",
                                 syn=["bonus amount", "amount", "bonus", "approved amount", "approved bonus", "incentive amount"]),
            "approval_status": dict(type="status", label="Approval status",
                                    syn=["approval status", "status", "approved", "approval", "sanction status"]),
            "approved_by": dict(type="text", label="Approved by", syn=["approved by", "approver", "authorised by", "authorized by", "sanctioned by"]),
            "approval_date": dict(type="date", label="Approval date", syn=["approval date", "approved on", "date approved", "sanction date"]),
        },
    },
}

# employee_id synonyms are shared across datasets
_EMP_SYN = DATASETS["employee_master"]["fields"]["employee_id"]["syn"]
for _k, _d in DATASETS.items():
    if _k != "employee_master" and "employee_id" in _d["fields"]:
        _d["fields"]["employee_id"]["syn"] = list(_EMP_SYN)

# columns stored in every ds_ table in addition to canonical fields
META_COLS = ["_row_id", "_source"]

PII_FIELDS = {"pan", "bank_account"}


def fields(kind: str) -> dict:
    return DATASETS[kind]["fields"]


def field_names(kind: str) -> list[str]:
    return list(fields(kind).keys())


def stored_columns(kind: str) -> list[str]:
    """Columns of the processed ds_ table. PII fields are stored masked + hashed, never in plaintext."""
    cols: list[str] = []
    for name, spec in fields(kind).items():
        if spec.get("pii"):
            cols += [f"{name}_masked", f"{name}_hash"]
        else:
            cols.append(name)
    return cols + META_COLS


def typed_columns(kind: str, ftype: str) -> list[str]:
    return [n for n, s in fields(kind).items() if s["type"] == ftype]


def required_fields(kind: str) -> list[str]:
    return [n for n, s in fields(kind).items() if s.get("required")]


# ----------------------------------------------------------------------------------------
# Header matching
# ----------------------------------------------------------------------------------------
def normalise_header(h) -> str:
    s = str(h).strip().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _score(header_norm: str, field_name: str, spec: dict) -> float:
    if not header_norm:
        return 0.0
    canon = field_name.replace("_", " ")
    candidates = [canon, normalise_header(spec.get("label", ""))] + [normalise_header(s) for s in spec.get("syn", [])]
    best = 0.0
    htoks = set(header_norm.split())
    for c in candidates:
        if not c:
            continue
        if header_norm == c:
            return 1.0
        ctoks = set(c.split())
        if ctoks and ctoks <= htoks:
            best = max(best, 0.88 - 0.02 * (len(htoks) - len(ctoks)))
        elif htoks and htoks <= ctoks and len(htoks) > 1:
            best = max(best, 0.8)
        ratio = SequenceMatcher(None, header_norm, c).ratio()
        if ratio >= 0.78:
            best = max(best, ratio * 0.9)
    return best


def suggest_mapping(columns: list[str], kind: str, threshold: float = 0.7) -> dict[str, str | None]:
    """Return canonical_field -> best source column (or None). Each source column is used at most once."""
    scored: list[tuple[float, str, str]] = []
    for fname, spec in fields(kind).items():
        for col in columns:
            sc = _score(normalise_header(col), fname, spec)
            if sc >= threshold:
                scored.append((sc, fname, col))
    scored.sort(key=lambda t: (-t[0], t[1]))
    mapping: dict[str, str | None] = {f: None for f in fields(kind)}
    used: set[str] = set()
    for sc, fname, col in scored:
        if mapping[fname] is None and col not in used:
            mapping[fname] = col
            used.add(col)
    return mapping
