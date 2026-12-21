"""Central configuration: paths, default audit rules, roles and permissions."""
from __future__ import annotations

import copy
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

MAX_UPLOAD_MB = 50
MAX_ROWS = 300_000
ALLOWED_EXTENSIONS = {".xlsx", ".xls", ".csv"}
BLOCKED_EXTENSIONS = {".xlsm", ".xlsb", ".xltm", ".xlam", ".xla", ".xll", ".exe", ".bat", ".js", ".vbs"}


def data_dir() -> Path:
    """Data directory. Read from the environment at call time so tests can redirect it."""
    p = Path(os.environ.get("PAIS_DATA_DIR", BASE_DIR / "data"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return data_dir() / "payroll_audit.db"


def log_dir() -> Path:
    p = data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def secret_key_file() -> Path:
    return data_dir() / ".secret_key"


# ----------------------------------------------------------------------------------------
# Default configurable audit rules / thresholds
# ----------------------------------------------------------------------------------------
DEFAULT_RULES: dict = {
    # Attendance reconciliation / paid days
    "attendance_tolerance_days": 0.5,
    # Month-on-month variation in full-month-equivalent fixed pay
    "salary_variation_pct": 20.0,
    "flag_salary_decreases": True,
    # Overtime
    "overtime_monthly_limit_hours": 50.0,
    "overtime_multiplier": 2.0,
    "standard_hours_per_day": 8.0,
    "high_overtime_ratio_vs_company": 1.5,
    # CTC / structure reconciliation (percent of expected value)
    "ctc_tolerance_pct": 5.0,
    "structure_tolerance_pct": 2.0,
    "structure_tolerance_abs": 10.0,
    # Statutory parameters (India)
    "pf_employee_rate": 12.0,
    "pf_employer_rate": 12.0,
    "pf_wage_ceiling": 15000.0,
    "pf_apply_ceiling": True,
    "esi_wage_ceiling": 21000.0,
    "esi_employee_rate": 0.75,
    "esi_employer_rate": 3.25,
    "gratuity_pct_of_basic": 4.81,
    "statutory_tolerance_amount": 5.0,
    # Severity escalation by financial impact (INR)
    "severity_high_impact": 25000.0,
    "severity_critical_impact": 100000.0,
    # Parsing
    "dayfirst": True,
    # Rule switches (rule_id -> bool). Missing ids default to enabled.
    "enabled": {},
}


def default_rules() -> dict:
    return copy.deepcopy(DEFAULT_RULES)


# ----------------------------------------------------------------------------------------
# Roles and permissions
# ----------------------------------------------------------------------------------------
ROLES = ["Administrator", "HR", "Finance", "Auditor"]

# permission -> roles that hold it
PERMISSIONS: dict[str, set[str]] = {
    "view_dashboards": {"Administrator", "HR", "Finance", "Auditor"},
    "view_names": {"Administrator", "HR", "Auditor"},          # employee names (not PAN/bank)
    "upload_employee_master": {"Administrator", "HR"},
    "upload_attendance": {"Administrator", "HR"},
    "upload_performance_grade": {"Administrator", "HR"},
    "upload_payroll_register": {"Administrator", "Finance"},
    "upload_salary_structure": {"Administrator", "Finance"},
    "upload_overtime": {"Administrator", "Finance", "HR"},
    "upload_bonus_register": {"Administrator", "Finance"},
    "clean_data": {"Administrator", "HR", "Finance"},
    "run_audit": {"Administrator", "Finance", "Auditor"},
    "manage_exceptions": {"Administrator", "Finance", "Auditor"},
    "generate_reports": {"Administrator", "Finance", "Auditor"},
    "use_ai": {"Administrator", "Finance", "Auditor"},
    "edit_settings": {"Administrator"},
    "manage_users": {"Administrator"},
    "view_audit_trail": {"Administrator", "Auditor", "Finance"},
    "reset_data": {"Administrator"},
}

# Password policy
MIN_PASSWORD_LENGTH = 10
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 5

SEVERITIES = ["Low", "Medium", "High", "Critical"]
EXCEPTION_STATUSES = ["Pending", "Verified", "Resolved", "False Positive"]
