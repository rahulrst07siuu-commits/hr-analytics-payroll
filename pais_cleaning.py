"""Data cleaning workspace services.

* Issue detection (missing values, duplicate IDs, invalid dates, salary formats, department
  variants, unmatched employees) - detection never modifies or deletes anything.
* Suggestions can be approved / rejected; approval changes the processed ds_ table only.
* Manual edits are allowed. Every change is written to transform_log with before/after values,
  and the untouched original stays in raw_<kind>.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

import pais_analytics as an
import pais_db as db
import pais_schema as schema
import pais_services as services
from pais_services import require

_DEPT_STOP = {"dept", "department", "division", "team", "the", "and", "&"}
_ABBREV = {"hr": "human resources", "h r": "human resources", "human resource": "human resources", "it": "information technology",
           "i t": "information technology", "fin": "finance", "accounts": "finance", "ops": "operations", "prod": "production"}


def _dept_key(s: str) -> str:
    t = re.sub(r"[^a-z0-9 ]+", " ", str(s).lower())
    t = " ".join(w for w in t.split() if w not in _DEPT_STOP)
    return _ABBREV.get(t, t)


def department_variants(master: pd.DataFrame) -> list[dict]:
    """Group department spellings that probably mean the same thing. Canonical = most frequent spelling."""
    if len(master) == 0:
        return []
    counts = master["department"].dropna().value_counts()
    groups: dict[str, list[str]] = {}
    for name in counts.index:
        k = _dept_key(name)
        hit = next((g for g in groups if g == k or SequenceMatcher(None, g, k).ratio() >= 0.86), None)
        groups.setdefault(hit or k, []).append(name)
    out = []
    for names in groups.values():
        if len(names) > 1:
            canon = max(names, key=lambda n: (counts[n], len(n)))
            for n in names:
                if n != canon:
                    out.append(dict(variant=n, suggested=canon, rows=int(counts[n])))
    return out


def scan(engine: Engine, data: dict | None = None) -> dict[str, pd.DataFrame]:
    """Return {issue_type: DataFrame}. Pure detection."""
    data = data or services.load_data(engine)
    out: dict[str, pd.DataFrame] = {}
    miss = []
    for kind, df in data.items():
        if len(df) == 0:
            continue
        for fname, spec in schema.fields(kind).items():
            if spec.get("pii"):
                continue
            n_miss = int(df[fname].isna().sum())
            if n_miss and (spec.get("required") or spec["type"] in ("id", "period", "date", "number") and fname != "exit_date"):
                if fname in ("exit_date", "last_working_date", "effective_from", "payment_date", "approval_date", "payment_ref"):
                    continue
                miss.append(dict(dataset=kind, field=spec["label"], missing_rows=n_miss, pct=round(100 * n_miss / len(df), 1),
                                 required=bool(spec.get("required"))))
    out["missing_values"] = pd.DataFrame(miss, columns=["dataset", "field", "missing_rows", "pct", "required"])
    m = data["employee_master"]
    if len(m):
        d = m[m["employee_id"].duplicated(keep=False) & m["employee_id"].notna()]
        out["duplicate_employee_ids"] = d[["employee_id", "employee_name", "department", "join_date", "_row_id"]].sort_values("employee_id") \
            if len(d) else pd.DataFrame(columns=["employee_id", "employee_name", "department", "join_date", "_row_id"])
        out["department_variants"] = pd.DataFrame(department_variants(m), columns=["variant", "suggested", "rows"])
        ids = set(m["employee_id"].dropna())
    else:
        out["duplicate_employee_ids"] = pd.DataFrame()
        out["department_variants"] = pd.DataFrame(columns=["variant", "suggested", "rows"])
        ids = set()
    un = []
    if ids:
        for kind in ("payroll_register", "attendance", "overtime", "bonus_register", "salary_structure"):
            df = data[kind]
            if len(df):
                bad = df[df["employee_id"].notna() & ~df["employee_id"].isin(ids)]
                for e, g in bad.groupby("employee_id"):
                    un.append(dict(dataset=kind, employee_id=e, rows=len(g)))
    out["unmatched_employees"] = pd.DataFrame(un, columns=["dataset", "employee_id", "rows"])
    with engine.connect() as con:
        iss = pd.read_sql_query(text("SELECT dataset, source, row_id, employee_id, column_name, raw_value, issue_type, message FROM import_issues"), con)
    out["invalid_dates"] = iss[iss["issue_type"] == "invalid_date"].reset_index(drop=True)
    out["salary_formats"] = iss[iss["issue_type"] == "incorrect_number_format"].reset_index(drop=True)
    out["other_import_issues"] = iss[~iss["issue_type"].isin(["invalid_date", "incorrect_number_format"])].reset_index(drop=True)
    return out


def issue_counts(engine: Engine, data: dict | None = None) -> dict[str, int]:
    s = scan(engine, data)
    c = {k: int(len(v)) for k, v in s.items()}
    c["missing_values"] = int(s["missing_values"]["missing_rows"].sum()) if len(s["missing_values"]) else 0
    return c


# ----------------------------------------------------------------------------------------
# Suggestions
# ----------------------------------------------------------------------------------------
def add_department_suggestions(engine: Engine) -> int:
    """Create pending suggestions for inconsistent department names (idempotent)."""
    m = services.load_dataset(engine, "employee_master")
    variants = {v["variant"]: v["suggested"] for v in department_variants(m)}
    n = 0
    ts = db.utcnow().isoformat(timespec="seconds")
    with engine.begin() as con:
        for idx, r in m[m["department"].isin(variants)].iterrows():
            rid = int(r["_row_id"])
            ex = con.execute(text("SELECT 1 FROM cleaning_suggestions WHERE dataset='employee_master' AND row_id=:r AND column_name='department' "
                                  "AND status='pending'"), {"r": rid}).first()
            if ex:
                continue
            con.execute(text("INSERT INTO cleaning_suggestions(dataset,row_id,employee_id,column_name,original,suggested,issue_type,reason,status,created_at) "
                             "VALUES ('employee_master',:r,:e,'department',:o,:s,'inconsistent_department',:why,'pending',:ts)"),
                        dict(r=rid, e=r["employee_id"], o=r["department"], s=variants[r["department"]], ts=ts,
                             why=f"'{r['department']}' looks like a variant of '{variants[r['department']]}'."))
            n += 1
    return n


def pending_suggestions(engine: Engine) -> pd.DataFrame:
    with engine.connect() as con:
        return pd.read_sql_query(text("SELECT id, dataset, row_id, employee_id, column_name, original, suggested, issue_type, reason, status "
                                      "FROM cleaning_suggestions WHERE status='pending' ORDER BY dataset, id"), con)


def all_suggestions(engine: Engine) -> pd.DataFrame:
    with engine.connect() as con:
        return pd.read_sql_query(text("SELECT * FROM cleaning_suggestions ORDER BY id"), con)


def _coerce(kind: str, col: str, value):
    t = schema.fields(kind)[col]["type"]
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    if t == "number":
        from pais_ingest import parse_number
        v, q = parse_number(value)
        if q in ("invalid", "blank"):
            raise ValueError(f"'{value}' is not a valid number.")
        return float(v)
    if t == "date":
        from pais_ingest import parse_date
        v, q = parse_date(value, True)
        if q in ("invalid", "blank"):
            raise ValueError(f"'{value}' is not a valid date (use DD-MM-YYYY or YYYY-MM-DD).")
        return pd.Timestamp(v).strftime("%Y-%m-%d")
    if t == "period":
        from pais_ingest import parse_period
        v, q = parse_period(value, True)
        if v is None:
            raise ValueError(f"'{value}' is not a valid month (use YYYY-MM).")
        return v
    if t == "id":
        return re.sub(r"\s+", " ", str(value).strip()).upper()
    return re.sub(r"\s+", " ", str(value).strip())


def apply_edit(engine: Engine, user: dict, kind: str, row_id: int, column: str, new_value, action: str = "manual_edit", reason: str = "") -> None:
    """Edit one cell of the processed dataset and log the transformation."""
    require(user, "clean_data")
    if column not in schema.fields(kind) or schema.fields(kind)[column].get("pii"):
        raise ValueError("That column cannot be edited here.")
    val = _coerce(kind, column, new_value)
    ds = f"ds_{kind}"
    with engine.begin() as con:
        row = con.execute(text(f"SELECT {column} AS v, employee_id AS e FROM {ds} WHERE _row_id=:r"), {"r": row_id}).first()
        if row is None:
            raise KeyError(f"Row {row_id} not found in {kind}.")
        con.execute(text(f"UPDATE {ds} SET {column}=:v WHERE _row_id=:r"), {"v": val, "r": row_id})
    db.log_transform(engine, user["username"], kind, row_id, row.e, column, row.v, val, action, reason)
    db.log_audit(engine, user["username"], user["role"], "data_corrected", f"{kind}#{row_id}.{column}", {"before": row.v, "after": val})
    db.bump_data_version(engine)


def decide_suggestion(engine: Engine, user: dict, sid: int, approve: bool, override_value=None) -> None:
    require(user, "clean_data")
    with db.session(engine) as s:
        sug = s.get(db.CleaningSuggestion, sid)
        if sug is None or sug.status != "pending":
            raise KeyError("Suggestion not found or already decided.")
        kind, rid, col = sug.dataset, sug.row_id, sug.column_name
        final = override_value if override_value not in (None, "") else sug.suggested
        sug.status = "approved" if approve else "rejected"
        sug.decided_by, sug.decided_at = user["username"], db.utcnow().isoformat(timespec="seconds")
        orig = sug.original
        s.commit()
    if approve:
        apply_edit(engine, user, kind, rid, col, final, action="approved_suggestion", reason=f"Approved correction (original: {orig})")
    else:
        db.log_transform(engine, user["username"], kind, rid, None, col, orig, orig, "rejected_suggestion", "Suggestion rejected; value unchanged")
        db.log_audit(engine, user["username"], user["role"], "suggestion_rejected", f"{kind}#{rid}.{col}", {})


def approve_all(engine: Engine, user: dict, ids: list[int] | None = None) -> int:
    pend = pending_suggestions(engine)
    if ids is not None:
        pend = pend[pend["id"].isin(ids)]
    n = 0
    for sid in pend["id"]:
        decide_suggestion(engine, user, int(sid), True)
        n += 1
    return n


def transform_history(engine: Engine, dataset: str | None = None) -> pd.DataFrame:
    q = "SELECT ts, username, dataset, row_id, employee_id, column_name, before_value, after_value, action, reason FROM transform_log"
    p = {}
    if dataset:
        q += " WHERE dataset=:d"
        p["d"] = dataset
    with engine.connect() as con:
        return pd.read_sql_query(text(q + " ORDER BY id DESC"), con, params=p)


def merge_duplicate_employee(engine: Engine, user: dict, employee_id: str, keep_row_id: int) -> int:
    """Remove duplicate *master* rows for an ID, keeping one. The removed rows remain in raw_ and in transform_log."""
    require(user, "clean_data")
    with engine.begin() as con:
        rows = con.execute(text("SELECT _row_id FROM ds_employee_master WHERE employee_id=:e"), {"e": employee_id}).fetchall()
        ids = [r[0] for r in rows]
        if keep_row_id not in ids or len(ids) < 2:
            raise ValueError("Pick a row that belongs to this employee ID (and the ID must be duplicated).")
        gone = [i for i in ids if i != keep_row_id]
        for g in gone:
            con.execute(text("DELETE FROM ds_employee_master WHERE _row_id=:r"), {"r": g})
    for g in gone:
        db.log_transform(engine, user["username"], "employee_master", g, employee_id, "(row)", "present", "removed", "merge_duplicate",
                         f"Duplicate of row {keep_row_id}; original retained in raw_employee_master")
    db.log_audit(engine, user["username"], user["role"], "duplicate_merged", employee_id, {"kept": keep_row_id, "removed": gone})
    db.bump_data_version(engine)
    return len(gone)


# ----------------------------------------------------------------------------------------
# Export
# ----------------------------------------------------------------------------------------
def export_cleaned_workbook(engine: Engine, allow_names: bool = True) -> bytes:
    """Cleaned datasets (PAN / bank shown masked only) + transformation history in one .xlsx."""
    import io
    from pais_utils import sanitize_df
    data = services.load_data(engine)
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as xw:
        for kind, df in data.items():
            d = df.drop(columns=[c for c in df.columns if c.endswith("_hash")] + ["_row_id"], errors="ignore")
            if not allow_names:
                d = d.drop(columns=["employee_name"], errors="ignore")
            sanitize_df(d if len(d) else pd.DataFrame({"info": ["No data loaded"]})).to_excel(xw, sheet_name=schema.DATASETS[kind]["label"][:31], index=False)
        sanitize_df(transform_history(engine)).to_excel(xw, sheet_name="Transformation history", index=False)
    return bio.getvalue()
