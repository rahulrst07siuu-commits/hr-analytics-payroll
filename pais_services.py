"""Application services: authentication, import, data loading, audit runs and exception workflow.

UI-agnostic so everything can be unit-tested without Streamlit.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

import pais_analytics as an
import pais_audit_engine as audit_engine
import pais_config as config
import pais_db as db
import pais_ingest as ingest
import pais_schema as schema
import pais_security as security
from pais_logging_setup import get_logger

log = get_logger("pais.services")


class PermissionDenied(PermissionError):
    pass


def require(user: dict | None, permission: str) -> None:
    if not user or not security.can(user.get("role"), permission):
        raise PermissionDenied(f"Your role does not have the '{permission}' permission.")


# ----------------------------------------------------------------------------------------
# Users / authentication
# ----------------------------------------------------------------------------------------
def init_system(engine: Engine | None = None) -> tuple[Engine, dict[str, str]]:
    """Create tables and, on first run only, one account per role with a random password.

    Returns (engine, {username: initial_password}); the dict is empty when users already exist.
    """
    engine = db.init_db(engine)
    created: dict[str, str] = {}
    with db.session(engine) as s:
        if s.query(db.User).count() == 0:
            for uname, role in (("admin", "Administrator"), ("hr", "HR"), ("finance", "Finance"), ("auditor", "Auditor")):
                pw = security.generate_password()
                s.add(db.User(username=uname, full_name=f"{role} (default)", role=role, password_hash=security.hash_password(pw),
                              must_change_password=True))
                created[uname] = pw
            s.commit()
    if created:
        f = config.data_dir() / "FIRST_RUN_CREDENTIALS.txt"
        f.write_text("Initial passwords (change them under Settings > My account, then delete this file):\n\n" +
                     "\n".join(f"{u}: {p}" for u, p in created.items()) + "\n")
        db.log_audit(engine, "system", "System", "system_initialised", "users", {"accounts": list(created)})
    return engine, created


def authenticate(engine: Engine, username: str, password: str) -> tuple[dict | None, str]:
    now = db.utcnow()
    with db.session(engine) as s:
        u = s.query(db.User).filter(db.User.username == (username or "").strip().lower()).first()
        if u is None or not u.active:
            security.verify_password(password or "", "scrypt$16384$8$1$AAAAAAAAAAAAAAAAAAAAAA==$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")  # constant-ish time
            db.log_audit(engine, username, None, "login_failed", "auth", {"reason": "unknown or inactive user"})
            return None, "Invalid username or password."
        if u.locked_until and u.locked_until > now:
            mins = int((u.locked_until - now).total_seconds() // 60) + 1
            return None, f"Account locked after repeated failures. Try again in about {mins} minute(s)."
        if not security.verify_password(password or "", u.password_hash):
            u.failed_attempts = (u.failed_attempts or 0) + 1
            if u.failed_attempts >= config.MAX_FAILED_ATTEMPTS:
                u.locked_until = now + timedelta(minutes=config.LOCKOUT_MINUTES)
                u.failed_attempts = 0
            s.commit()
            db.log_audit(engine, u.username, u.role, "login_failed", "auth", {})
            return None, "Invalid username or password."
        u.failed_attempts, u.locked_until, u.last_login = 0, None, now
        s.commit()
        user = dict(id=u.id, username=u.username, role=u.role, full_name=u.full_name, must_change_password=bool(u.must_change_password))
    db.log_audit(engine, user["username"], user["role"], "login", "auth", {})
    return user, ""


def change_password(engine: Engine, username: str, old: str, new: str) -> str | None:
    """Return an error message or None on success."""
    problems = security.password_problems(new)
    if problems:
        return "Password must contain " + ", ".join(problems) + "."
    with db.session(engine) as s:
        u = s.query(db.User).filter(db.User.username == username).first()
        if not u or not security.verify_password(old, u.password_hash):
            return "Current password is incorrect."
        u.password_hash, u.must_change_password = security.hash_password(new), False
        s.commit()
        role = u.role
    db.log_audit(engine, username, role, "password_changed", "users", {})
    return None


def create_user(engine: Engine, actor: dict, username: str, role: str, full_name: str, password: str) -> str | None:
    require(actor, "manage_users")
    username = username.strip().lower()
    if not username or not username.replace("_", "").replace(".", "").isalnum():
        return "Username may contain only letters, digits, '.' and '_'."
    if role not in config.ROLES:
        return "Unknown role."
    problems = security.password_problems(password)
    if problems:
        return "Password must contain " + ", ".join(problems) + "."
    with db.session(engine) as s:
        if s.query(db.User).filter(db.User.username == username).first():
            return "That username already exists."
        s.add(db.User(username=username, full_name=full_name, role=role, password_hash=security.hash_password(password), must_change_password=True))
        s.commit()
    db.log_audit(engine, actor["username"], actor["role"], "user_created", username, {"role": role})
    return None


def list_users(engine: Engine) -> pd.DataFrame:
    with engine.connect() as con:
        return pd.read_sql_query(text("SELECT username, full_name, role, active, last_login, created_at FROM users ORDER BY username"), con)


def set_user_active(engine: Engine, actor: dict, username: str, active: bool) -> str | None:
    require(actor, "manage_users")
    if username == actor["username"] and not active:
        return "You cannot deactivate your own account."
    with db.session(engine) as s:
        u = s.query(db.User).filter(db.User.username == username).first()
        if not u:
            return "User not found."
        u.active = active
        s.commit()
    db.log_audit(engine, actor["username"], actor["role"], "user_activated" if active else "user_deactivated", username, {})
    return None


# ----------------------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------------------
def get_rules(engine: Engine) -> dict:
    rules = config.default_rules()
    saved = db.get_setting(engine, "rules", {}) or {}
    for k, v in saved.items():
        if k == "enabled":
            rules["enabled"] = dict(v)
        elif k in rules:
            rules[k] = v
    return rules


def save_rules(engine: Engine, actor: dict, rules: dict) -> None:
    require(actor, "edit_settings")
    clean = {k: v for k, v in rules.items() if k in config.DEFAULT_RULES}
    db.set_setting(engine, "rules", clean)
    db.log_audit(engine, actor["username"], actor["role"], "rules_updated", "settings", clean)
    db.bump_data_version(engine)


def get_budgets(engine: Engine) -> dict[str, float]:
    return {k: float(v) for k, v in (db.get_setting(engine, "budgets", {}) or {}).items()}


def save_budgets(engine: Engine, actor: dict, budgets: dict[str, float]) -> None:
    require(actor, "edit_settings")
    clean = {str(k): float(v) for k, v in budgets.items() if v is not None and not pd.isna(v) and float(v) > 0}
    db.set_setting(engine, "budgets", clean)
    db.log_audit(engine, actor["username"], actor["role"], "budgets_updated", "settings", clean)


# ----------------------------------------------------------------------------------------
# Import
# ----------------------------------------------------------------------------------------
def _to_sql_frame(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if str(out[c].dtype).startswith("datetime"):
            out[c] = out[c].dt.strftime("%Y-%m-%d")
    return out.astype(object).where(out.notna(), None)


def _ds_columns_ok(kind: str, df: pd.DataFrame) -> pd.DataFrame:
    cols = schema.stored_columns(kind)
    for c in cols:
        if c not in df.columns:
            df[c] = None
    return df[cols]


def import_result(engine: Engine, user: dict, kind: str, res: ingest.MappingResult, filename: str, sheet: str,
                  mapping: dict, mode: str = "replace") -> dict:
    require(user, schema.DATASETS[kind]["permission"])
    if mode not in ("replace", "append"):
        raise ValueError("mode must be 'replace' or 'append'")
    proc, raw = _ds_columns_ok(kind, res.processed.copy()), _ds_columns_ok(kind, res.raw.copy())
    sugg, issues = res.suggestions.copy(), res.issues.copy()
    offset = 0
    ds, rawt = f"ds_{kind}", f"raw_{kind}"
    if mode == "append" and db.table_exists(engine, ds):
        with engine.connect() as con:
            offset = int(con.execute(text(f"SELECT COALESCE(MAX(_row_id), -1) + 1 FROM {ds}")).scalar())
    if offset:
        for df in (proc, raw):
            df["_row_id"] = df["_row_id"] + offset
        for df in (sugg, issues):
            if len(df):
                df["row_id"] = df["row_id"] + offset
    with engine.begin() as con:
        if mode == "replace":
            con.execute(text(f"DROP TABLE IF EXISTS {ds}"))
            con.execute(text(f"DROP TABLE IF EXISTS {rawt}"))
            con.execute(text("DELETE FROM cleaning_suggestions WHERE dataset=:d AND status='pending'"), {"d": kind})
            con.execute(text("DELETE FROM import_issues WHERE dataset=:d"), {"d": kind})
        _to_sql_frame(proc).to_sql(ds, con, if_exists="append", index=False)
        _to_sql_frame(raw).to_sql(rawt, con, if_exists="append", index=False)
        ts = db.utcnow().isoformat(timespec="seconds")
        if len(sugg):
            sugg = sugg.assign(created_at=ts)
            sugg[["dataset", "row_id", "employee_id", "column_name", "original", "suggested", "issue_type", "reason", "status", "created_at"]] \
                .to_sql("cleaning_suggestions", con, if_exists="append", index=False)
        if len(issues):
            issues[["dataset", "source", "row_id", "employee_id", "column_name", "raw_value", "issue_type", "message"]] \
                .to_sql("import_issues", con, if_exists="append", index=False)
        con.execute(text(
            "INSERT INTO import_log(ts, username, dataset, filename, sheet, mode, rows_read, rows_imported, issues, suggestions, mapping) "
            "VALUES (:ts,:u,:d,:f,:s,:m,:rr,:ri,:i,:sg,:mp)"),
            dict(ts=ts, u=user["username"], d=kind, f=filename, s=sheet, m=mode, rr=res.rows_read, ri=len(proc),
                 i=len(issues), sg=len(sugg), mp=json.dumps(mapping)))
    db.bump_data_version(engine)
    db.log_audit(engine, user["username"], user["role"], "dataset_imported", kind,
                 {"file": filename, "sheet": sheet, "mode": mode, "rows": len(proc), "issues": len(issues), "suggestions": len(sugg)})
    log.info("Imported %s rows into %s from %s", len(proc), kind, filename)
    return {"rows": len(proc), "issues": len(issues), "suggestions": len(sugg)}


def import_bytes(engine: Engine, user: dict, kind: str, filename: str, content: bytes, sheet: str | None = None,
                 mapping: dict | None = None, mode: str = "replace", header_row: int | None = None) -> dict:
    """One-shot import using automatic header detection and column mapping (also used by the sample loader and tests)."""
    sheets = ingest.read_workbook(filename, content)
    sheet = sheet or next(iter(sheets))
    raw = sheets[sheet]
    hr = ingest.detect_header_row(raw) if header_row is None else header_row
    df = ingest.apply_header(raw, hr)
    mapping = mapping or schema.suggest_mapping([c for c in df.columns if c != "__src_row"], kind)
    rules = get_rules(engine)
    res = ingest.apply_mapping(df, kind, mapping, filename, dayfirst=rules["dayfirst"])
    return import_result(engine, user, kind, res, filename, sheet, mapping, mode)


def load_sample(engine: Engine, user: dict, folder: Path | None = None, dirty: bool = True) -> dict:
    """Write the fictional sample workbooks to disk and import them through the normal pipeline."""
    import pais_sample_data as sample_data
    folder = folder or (config.data_dir() / "sample_data")
    paths = sample_data.write_files(folder, dirty=dirty)
    out = {}
    for kind, p in paths.items():
        out[kind] = import_bytes(engine, user, kind, p.name, p.read_bytes(), mode="replace")
    return out


def reset_all_data(engine: Engine, user: dict) -> None:
    require(user, "reset_data")
    with engine.begin() as con:
        for k in schema.DATASETS:
            con.execute(text(f"DROP TABLE IF EXISTS ds_{k}"))
            con.execute(text(f"DROP TABLE IF EXISTS raw_{k}"))
        for t in ("cleaning_suggestions", "import_issues", "exceptions"):
            con.execute(text(f"DELETE FROM {t}"))
    db.bump_data_version(engine)
    db.log_audit(engine, user["username"], user["role"], "data_reset", "all datasets", {})


# ----------------------------------------------------------------------------------------
# Loading
# ----------------------------------------------------------------------------------------
def load_dataset(engine: Engine, kind: str, raw: bool = False) -> pd.DataFrame:
    name = f"{'raw' if raw else 'ds'}_{kind}"
    if not db.table_exists(engine, name):
        return an.empty_frame(kind)
    with engine.connect() as con:
        df = pd.read_sql_query(text(f"SELECT * FROM {name} ORDER BY _row_id"), con)
    if raw:
        return df
    for c in schema.typed_columns(kind, "date"):
        df[c] = pd.to_datetime(df[c], errors="coerce")
    for c in schema.typed_columns(kind, "number"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def load_data(engine: Engine) -> dict[str, pd.DataFrame]:
    return {k: load_dataset(engine, k) for k in schema.DATASETS}


def dataset_counts(engine: Engine) -> dict[str, int]:
    out = {}
    for k in schema.DATASETS:
        if db.table_exists(engine, f"ds_{k}"):
            with engine.connect() as con:
                out[k] = int(con.execute(text(f"SELECT COUNT(*) FROM ds_{k}")).scalar())
        else:
            out[k] = 0
    return out


# ----------------------------------------------------------------------------------------
# Audit runs and exception workflow
# ----------------------------------------------------------------------------------------
def run_audit(engine: Engine, user: dict, data: dict | None = None) -> dict:
    require(user, "run_audit")
    data = data if data is not None else load_data(engine)
    rules = get_rules(engine)
    res = audit_engine.run_all(data, rules)
    ts = db.utcnow().isoformat(timespec="seconds")
    new = updated = deactivated = 0
    with engine.begin() as con:
        existing = {r.exception_key: r for r in con.execute(text("SELECT exception_key, status FROM exceptions")).fetchall()}
        seen = set()
        for r in res.exceptions.itertuples():
            seen.add(r.exception_key)
            params = dict(k=r.exception_key, e=r.employee_id, d=r.department, p=r.period, rid=r.rule_id, rn=r.rule_name, s=r.severity,
                          fi=float(r.financial_impact), it=r.impact_type, ex=r.explanation, ra=r.recommended_action, c=r.calculation, ts=ts)
            if r.exception_key in existing:
                con.execute(text(
                    "UPDATE exceptions SET employee_id=:e, department=:d, period=:p, rule_id=:rid, rule_name=:rn, severity=:s, "
                    "financial_impact=:fi, impact_type=:it, explanation=:ex, recommended_action=:ra, calculation=:c, last_detected=:ts, active=1 "
                    "WHERE exception_key=:k"), params)
                updated += 1
            else:
                con.execute(text(
                    "INSERT INTO exceptions(exception_key, employee_id, department, period, rule_id, rule_name, severity, financial_impact, impact_type, "
                    "explanation, recommended_action, calculation, status, recovered_amount, first_detected, last_detected, active) "
                    "VALUES (:k,:e,:d,:p,:rid,:rn,:s,:fi,:it,:ex,:ra,:c,'Pending',0,:ts,:ts,1)"), params)
                con.execute(text("INSERT INTO exception_events(exception_key, ts, username, event_type, old_value, new_value, note) "
                                 "VALUES (:k,:ts,:u,'detected',NULL,'Pending','Raised by audit run')"), dict(k=r.exception_key, ts=ts, u=user["username"]))
                new += 1
        for k in set(existing) - seen:
            con.execute(text("UPDATE exceptions SET active=0 WHERE exception_key=:k AND active=1"), {"k": k})
            deactivated += 1
    summary = dict(ts=ts, total=int(len(res.exceptions)), new=new, updated=updated, no_longer_detected=deactivated,
                   skipped=res.skipped, ran=res.ran)
    db.set_setting(engine, "last_audit_run", summary)
    db.log_audit(engine, user["username"], user["role"], "audit_run", "exceptions",
                 {"total": summary["total"], "new": new, "skipped_rules": list(res.skipped)})
    db.bump_data_version(engine)
    log.info("Audit run: %s exceptions (%s new)", summary["total"], new)
    return summary


def load_exceptions(engine: Engine) -> pd.DataFrame:
    if not db.table_exists(engine, "exceptions"):
        return pd.DataFrame()
    with engine.connect() as con:
        df = pd.read_sql_query(text("SELECT * FROM exceptions"), con)
    if len(df):
        df["active"] = df["active"].astype(bool)
        sev = {s: i for i, s in enumerate(audit_engine.SEVS)}
        df = df.sort_values(by=["severity", "financial_impact"], key=lambda c: c.map(sev) if c.name == "severity" else c,
                            ascending=[False, False]).reset_index(drop=True)
    return df


def exception_events(engine: Engine, key: str) -> pd.DataFrame:
    with engine.connect() as con:
        return pd.read_sql_query(text("SELECT ts, username, event_type, old_value, new_value, note FROM exception_events "
                                      "WHERE exception_key=:k ORDER BY id"), con, params={"k": key})


def update_exception(engine: Engine, user: dict, key: str, status: str | None = None, owner: str | None = None,
                     note: str | None = None, corrective_action: str | None = None, recovered_amount: float | None = None) -> list[str]:
    """Apply workflow changes; every change produces an immutable event. Returns the list of changed fields."""
    require(user, "manage_exceptions")
    if status is not None and status not in config.EXCEPTION_STATUSES:
        raise ValueError(f"Status must be one of {config.EXCEPTION_STATUSES}.")
    if recovered_amount is not None and recovered_amount < 0:
        raise ValueError("Recovered amount cannot be negative.")
    ts = db.utcnow().isoformat(timespec="seconds")
    changed: list[str] = []
    with engine.begin() as con:
        row = con.execute(text("SELECT * FROM exceptions WHERE exception_key=:k"), {"k": key}).mappings().first()
        if row is None:
            raise KeyError("Exception not found.")
        sets, params = [], {"k": key}

        def ev(kind, old, new, n=None):
            con.execute(text("INSERT INTO exception_events(exception_key, ts, username, event_type, old_value, new_value, note) "
                             "VALUES (:k,:ts,:u,:t,:o,:n,:note)"),
                        dict(k=key, ts=ts, u=user["username"], t=kind, o=None if old is None else str(old), n=None if new is None else str(new), note=n))
        if status is not None and status != row["status"]:
            sets.append("status=:status"); params["status"] = status; ev("status", row["status"], status); changed.append("status")
        if owner is not None and (owner or None) != row["owner"]:
            sets.append("owner=:owner"); params["owner"] = owner or None; ev("owner", row["owner"], owner or None); changed.append("owner")
        if corrective_action is not None and (corrective_action or None) != row["corrective_action"]:
            sets.append("corrective_action=:ca"); params["ca"] = corrective_action or None
            ev("corrective_action", row["corrective_action"], corrective_action or None); changed.append("corrective_action")
        if recovered_amount is not None and abs(float(recovered_amount) - float(row["recovered_amount"] or 0)) > 1e-9:
            sets.append("recovered_amount=:ra"); params["ra"] = float(recovered_amount)
            ev("recovery", row["recovered_amount"], recovered_amount); changed.append("recovered_amount")
        if note and note.strip():
            entry = f"[{ts} UTC · {user['username']}] {note.strip()}"
            sets.append("investigation_notes=:notes")
            params["notes"] = (row["investigation_notes"] + "\n" if row["investigation_notes"] else "") + entry
            ev("note", None, None, note.strip()); changed.append("note")
        if sets:
            con.execute(text(f"UPDATE exceptions SET {', '.join(sets)} WHERE exception_key=:k"), params)
    if changed:
        db.log_audit(engine, user["username"], user["role"], "exception_updated", key, {"fields": changed, "status": status})
        db.bump_data_version(engine)
    return changed


def exception_summary(exc: pd.DataFrame) -> dict:
    if len(exc) == 0:
        return {"total": 0}
    act = exc[exc["active"]]
    open_ = act[act["status"].isin(["Pending", "Verified"])]
    return {
        "total": int(len(act)), "open": int(len(open_)),
        "by_severity": act["severity"].value_counts().to_dict(),
        "by_status": exc["status"].value_counts().to_dict(),
        "leakage": float(act.loc[act["impact_type"] == "leakage", "financial_impact"].sum()),
        "exposure": float(act.loc[act["impact_type"] == "exposure", "financial_impact"].sum()),
        "underpayment": float(act.loc[act["impact_type"] == "underpayment", "financial_impact"].sum()),
        "recovered": float(exc["recovered_amount"].fillna(0).sum()),
        "false_positive": int((exc["status"] == "False Positive").sum()),
    }
