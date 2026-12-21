"""SQLite persistence layer (SQLAlchemy).

* Operational tables (users, exceptions, suggestions, logs, settings) are ORM models.
* Dataset tables (ds_<kind> processed data, raw_<kind> original data) are written with pandas.
* audit_trail, transform_log and exception_events are append-only: SQLite triggers abort any
  UPDATE or DELETE, and audit_trail entries are hash-chained so tampering is detectable.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import (Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, event,
                        select, text)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

import pais_config as config
from pais_logging_setup import get_logger

log = get_logger("pais.db")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String(64), unique=True, nullable=False)
    full_name = Column(String(128))
    role = Column(String(32), nullable=False)
    password_hash = Column(String(256), nullable=False)
    active = Column(Boolean, default=True)
    must_change_password = Column(Boolean, default=False)
    failed_attempts = Column(Integer, default=0)
    locked_until = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow)
    last_login = Column(DateTime, nullable=True)


class AuditTrail(Base):
    __tablename__ = "audit_trail"
    id = Column(Integer, primary_key=True)
    ts = Column(String(32), nullable=False)
    username = Column(String(64))
    role = Column(String(32))
    action = Column(String(64), nullable=False)
    entity = Column(String(128))
    details = Column(Text)
    prev_hash = Column(String(64))
    entry_hash = Column(String(64), nullable=False)


class TransformLog(Base):
    """Every change applied to processed data. Originals are kept in raw_<kind> tables."""
    __tablename__ = "transform_log"
    id = Column(Integer, primary_key=True)
    ts = Column(String(32), nullable=False)
    username = Column(String(64))
    dataset = Column(String(64), nullable=False)
    row_id = Column(Integer)
    employee_id = Column(String(64))
    column_name = Column(String(64))
    before_value = Column(Text)
    after_value = Column(Text)
    action = Column(String(64))
    reason = Column(Text)


class CleaningSuggestion(Base):
    __tablename__ = "cleaning_suggestions"
    id = Column(Integer, primary_key=True)
    dataset = Column(String(64), nullable=False)
    row_id = Column(Integer, nullable=False)
    employee_id = Column(String(64))
    column_name = Column(String(64), nullable=False)
    original = Column(Text)
    suggested = Column(Text)
    issue_type = Column(String(64))
    reason = Column(Text)
    status = Column(String(16), default="pending")   # pending | approved | rejected
    created_at = Column(String(32))
    decided_by = Column(String(64))
    decided_at = Column(String(32))


class ImportLog(Base):
    __tablename__ = "import_log"
    id = Column(Integer, primary_key=True)
    ts = Column(String(32))
    username = Column(String(64))
    dataset = Column(String(64))
    filename = Column(String(256))
    sheet = Column(String(128))
    mode = Column(String(16))
    rows_read = Column(Integer)
    rows_imported = Column(Integer)
    issues = Column(Integer)
    suggestions = Column(Integer)
    mapping = Column(Text)


class ImportIssue(Base):
    """Problems found at import time (unparseable values etc.). Never silently dropped."""
    __tablename__ = "import_issues"
    id = Column(Integer, primary_key=True)
    dataset = Column(String(64))
    source = Column(String(256))
    row_id = Column(Integer)
    employee_id = Column(String(64))
    column_name = Column(String(64))
    raw_value = Column(Text)
    issue_type = Column(String(64))
    message = Column(Text)


class ExceptionRecord(Base):
    __tablename__ = "exceptions"
    id = Column(Integer, primary_key=True)
    exception_key = Column(String(32), unique=True, nullable=False)
    employee_id = Column(String(64))
    department = Column(String(128))
    period = Column(String(16))
    rule_id = Column(String(64))
    rule_name = Column(String(128))
    severity = Column(String(16))
    financial_impact = Column(Float, default=0.0)
    impact_type = Column(String(24))
    explanation = Column(Text)
    recommended_action = Column(Text)
    calculation = Column(Text)
    status = Column(String(24), default="Pending")
    owner = Column(String(64))
    investigation_notes = Column(Text)
    corrective_action = Column(Text)
    recovered_amount = Column(Float, default=0.0)
    first_detected = Column(String(32))
    last_detected = Column(String(32))
    active = Column(Boolean, default=True)


class ExceptionEvent(Base):
    __tablename__ = "exception_events"
    id = Column(Integer, primary_key=True)
    exception_key = Column(String(32), nullable=False)
    ts = Column(String(32), nullable=False)
    username = Column(String(64))
    event_type = Column(String(32))
    old_value = Column(Text)
    new_value = Column(Text)
    note = Column(Text)


class Setting(Base):
    __tablename__ = "settings"
    key = Column(String(64), primary_key=True)
    value = Column(Text)


class Meta(Base):
    __tablename__ = "meta"
    key = Column(String(64), primary_key=True)
    value = Column(Text)


_APPEND_ONLY = ["audit_trail", "transform_log", "exception_events"]
_ENGINES: dict[str, Engine] = {}


def get_engine(path: Path | str | None = None) -> Engine:
    p = str(path or config.db_path())
    eng = _ENGINES.get(p)
    if eng is None:
        eng = create_engine(f"sqlite:///{p}", future=True, connect_args={"check_same_thread": False})

        @event.listens_for(eng, "connect")
        def _pragma(dbapi_con, _rec):          # noqa: ANN001
            cur = dbapi_con.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

        _ENGINES[p] = eng
    return eng


def dispose_engine(path: Path | str | None = None) -> None:
    """Close pooled connections (used to simulate an application restart in tests)."""
    p = str(path or config.db_path())
    eng = _ENGINES.pop(p, None)
    if eng is not None:
        eng.dispose()


def init_db(engine: Engine | None = None) -> Engine:
    engine = engine or get_engine()
    Base.metadata.create_all(engine)
    with engine.begin() as con:
        for t in _APPEND_ONLY:
            for op in ("UPDATE", "DELETE"):
                con.execute(text(
                    f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op.lower()} BEFORE {op} ON {t} "
                    f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END;"))
        con.execute(text("INSERT OR IGNORE INTO meta(key, value) VALUES ('data_version', '0')"))
    return engine


def session(engine: Engine | None = None) -> Session:
    return sessionmaker(bind=engine or get_engine(), future=True, expire_on_commit=False)()


# ----------------------------------------------------------------------------------------
# Meta / settings
# ----------------------------------------------------------------------------------------
def data_version(engine: Engine) -> int:
    with engine.connect() as con:
        r = con.execute(text("SELECT value FROM meta WHERE key='data_version'")).scalar()
    return int(r or 0)


def bump_data_version(engine: Engine) -> int:
    with engine.begin() as con:
        con.execute(text("UPDATE meta SET value = CAST(value AS INTEGER) + 1 WHERE key='data_version'"))
        r = con.execute(text("SELECT value FROM meta WHERE key='data_version'")).scalar()
    return int(r)


def get_setting(engine: Engine, key: str, default=None):
    with engine.connect() as con:
        v = con.execute(text("SELECT value FROM settings WHERE key=:k"), {"k": key}).scalar()
    if v is None:
        return default
    try:
        return json.loads(v)
    except json.JSONDecodeError:
        return default


def set_setting(engine: Engine, key: str, value) -> None:
    with engine.begin() as con:
        con.execute(text("INSERT INTO settings(key, value) VALUES (:k, :v) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value"),
                    {"k": key, "v": json.dumps(value)})


# ----------------------------------------------------------------------------------------
# Immutable, hash-chained audit trail
# ----------------------------------------------------------------------------------------
def _entry_hash(prev: str, ts: str, user: str, role: str, action: str, entity: str, details: str) -> str:
    return hashlib.sha256("|".join([prev or "", ts, user or "", role or "", action, entity or "", details or ""]).encode()).hexdigest()


def log_audit(engine: Engine, user: str | None, role: str | None, action: str, entity: str = "", details: dict | str | None = None) -> None:
    det = details if isinstance(details, str) else json.dumps(details or {}, default=str, sort_keys=True)
    ts = utcnow().isoformat(timespec="seconds")
    with engine.begin() as con:
        prev = con.execute(text("SELECT entry_hash FROM audit_trail ORDER BY id DESC LIMIT 1")).scalar() or ""
        h = _entry_hash(prev, ts, user or "", role or "", action, entity, det)
        con.execute(text(
            "INSERT INTO audit_trail(ts, username, role, action, entity, details, prev_hash, entry_hash) "
            "VALUES (:ts,:u,:r,:a,:e,:d,:p,:h)"),
            dict(ts=ts, u=user, r=role, a=action, e=entity, d=det, p=prev, h=h))


def verify_audit_chain(engine: Engine) -> tuple[bool, int, int | None]:
    """Return (ok, entries_checked, first_bad_id)."""
    prev = ""
    n = 0
    with engine.connect() as con:
        rows = con.execute(text(
            "SELECT id, ts, username, role, action, entity, details, prev_hash, entry_hash FROM audit_trail ORDER BY id")).fetchall()
    for r in rows:
        n += 1
        expect = _entry_hash(prev, r.ts, r.username, r.role, r.action, r.entity, r.details)
        if r.prev_hash != prev or r.entry_hash != expect:
            return False, n, r.id
        prev = r.entry_hash
    return True, n, None


def log_transform(engine: Engine, user: str | None, dataset: str, row_id: int | None, employee_id: str | None,
                  column: str, before, after, action: str, reason: str = "") -> None:
    with engine.begin() as con:
        con.execute(text(
            "INSERT INTO transform_log(ts, username, dataset, row_id, employee_id, column_name, before_value, after_value, action, reason) "
            "VALUES (:ts,:u,:d,:r,:e,:c,:b,:a,:ac,:rs)"),
            dict(ts=utcnow().isoformat(timespec="seconds"), u=user, d=dataset, r=row_id, e=employee_id, c=column,
                 b=None if before is None else str(before), a=None if after is None else str(after), ac=action, rs=reason))


def table_exists(engine: Engine, name: str) -> bool:
    with engine.connect() as con:
        return con.execute(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:n"), {"n": name}).first() is not None
