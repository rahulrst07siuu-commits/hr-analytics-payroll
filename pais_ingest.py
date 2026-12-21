"""File validation, workbook inspection, column mapping and typed conversion.

Nothing here executes formulas or macros: workbooks are read with cached values only (openpyxl /
xlrd through pandas), macro-enabled formats are rejected, and every exported string is sanitised
against spreadsheet formula injection elsewhere (see reports.py).
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePath

import numpy as np
import pandas as pd

import pais_config as config
import pais_schema as schema
import pais_security as security


class FileValidationError(ValueError):
    """Raised with a message that is safe and understandable to show to the end user."""


# ----------------------------------------------------------------------------------------
# File validation and reading
# ----------------------------------------------------------------------------------------
def validate_upload(filename: str, content: bytes) -> str:
    """Validate extension, size, magic bytes and archive safety. Returns the lower-case extension."""
    ext = PurePath(filename or "").suffix.lower()
    if ext in config.BLOCKED_EXTENSIONS:
        raise FileValidationError(f"'{ext}' files are not accepted (macro-enabled or executable formats are blocked). "
                                  "Save the data as .xlsx or .csv and upload again.")
    if ext not in config.ALLOWED_EXTENSIONS:
        raise FileValidationError(f"Unsupported file type '{ext or 'none'}'. Upload an Excel (.xlsx, .xls) or CSV file.")
    if not content:
        raise FileValidationError("The uploaded file is empty.")
    if len(content) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise FileValidationError(f"The file is larger than the {config.MAX_UPLOAD_MB} MB limit.")
    if ext == ".xlsx":
        if not content.startswith(b"PK"):
            raise FileValidationError("This file has an .xlsx extension but is not a valid Excel workbook "
                                      "(it may be corrupted, password-protected or a renamed file).")
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                names = z.namelist()
                if any(n.lower().endswith("vbaproject.bin") for n in names):
                    raise FileValidationError("The workbook contains a VBA macro project. Macros are never executed; "
                                              "save a macro-free copy (.xlsx) and upload that.")
                if "[Content_Types].xml" not in names:
                    raise FileValidationError("The file is not a valid .xlsx workbook ([Content_Types].xml is missing).")
                if sum(i.file_size for i in z.infolist()) > 600 * 1024 * 1024:
                    raise FileValidationError("The workbook expands to an unreasonable size and was rejected.")
        except zipfile.BadZipFile as e:
            raise FileValidationError("The .xlsx file is corrupted and cannot be opened.") from e
    elif ext == ".xls":
        if not content.startswith(b"\xd0\xcf\x11\xe0"):
            raise FileValidationError("This file has an .xls extension but is not a valid legacy Excel workbook.")
    else:  # csv
        if b"\x00" in content[:4096]:
            raise FileValidationError("The CSV file looks binary. Upload a plain-text CSV or an Excel workbook.")
    return ext


def _decode_csv(content: bytes) -> tuple[str, str]:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return content.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise FileValidationError("Unable to decode the CSV file. Save it as UTF-8 and try again.")


def count_formula_cells(content: bytes) -> int:
    """Count formula cells in an .xlsx (informational only; formulas are never evaluated)."""
    from openpyxl import load_workbook
    n = 0
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                for v in row:
                    if isinstance(v, str) and v.startswith("="):
                        n += 1
        wb.close()
    except Exception:
        return 0
    return n


def read_workbook(filename: str, content: bytes) -> dict[str, pd.DataFrame]:
    """Return {sheet_name: raw DataFrame (header=None, object dtype)}. Empty sheets are skipped."""
    ext = validate_upload(filename, content)
    sheets: dict[str, pd.DataFrame] = {}
    try:
        if ext == ".csv":
            text, _enc = _decode_csv(content)
            try:
                dialect = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
                sep = dialect.delimiter
            except csv.Error:
                sep = ","
            df = pd.read_csv(io.StringIO(text), header=None, sep=sep, dtype=object, engine="python",
                             skip_blank_lines=True, on_bad_lines="skip")
            sheets["CSV"] = df
        else:
            engine = "openpyxl" if ext == ".xlsx" else "xlrd"
            raw = pd.read_excel(io.BytesIO(content), sheet_name=None, header=None, dtype=object, engine=engine)
            sheets = dict(raw)
    except FileValidationError:
        raise
    except Exception as e:
        raise FileValidationError(f"The file could not be read: {type(e).__name__}: {str(e)[:200]}") from e
    out = {}
    for name, df in sheets.items():
        df = df.dropna(how="all").dropna(axis=1, how="all")
        if df.shape[0] >= 1 and df.shape[1] >= 1:
            if df.shape[0] > config.MAX_ROWS:
                raise FileValidationError(f"Sheet '{name}' has {df.shape[0]:,} rows; the limit is {config.MAX_ROWS:,}.")
            out[str(name)] = df.reset_index(drop=True)
    if not out:
        raise FileValidationError("No data was found in the file (all sheets are empty).")
    return out


# ----------------------------------------------------------------------------------------
# Header detection and profiling
# ----------------------------------------------------------------------------------------
def detect_header_row(raw: pd.DataFrame, scan: int = 30) -> int:
    best, best_score = 0, -1.0
    width = raw.shape[1]
    for i in range(min(scan, len(raw))):
        row = raw.iloc[i]
        non_null = row.notna().sum()
        if non_null < max(2, int(0.5 * width)):
            continue
        texty = sum(1 for v in row if isinstance(v, str) and not re.fullmatch(r"[-+]?[\d,\.]+", v.strip()))
        score = texty / max(non_null, 1) + non_null / width
        if score > best_score + 1e-9:
            best, best_score = i, score
        if texty / max(non_null, 1) >= 0.8 and non_null >= 0.7 * width:
            return i
    return best


def apply_header(raw: pd.DataFrame, header_row: int) -> pd.DataFrame:
    headers, seen = [], {}
    for j, v in enumerate(raw.iloc[header_row].tolist()):
        h = str(v).strip() if pd.notna(v) and str(v).strip() else f"Unnamed_{j + 1}"
        if h in seen:
            seen[h] += 1
            h = f"{h}_{seen[h]}"
        else:
            seen[h] = 1
        headers.append(h)
    df = raw.iloc[header_row + 1:].copy()
    df.columns = headers
    df = df.dropna(how="all").reset_index(drop=True)
    df["__src_row"] = np.arange(header_row + 2, header_row + 2 + len(df))   # 1-based spreadsheet row numbers
    return df


def profile_columns(df: pd.DataFrame, dayfirst: bool = True) -> pd.DataFrame:
    rows = []
    n = len(df)
    for c in [c for c in df.columns if c != "__src_row"]:
        s = df[c]
        nn = s.dropna()
        nn = nn[nn.astype(str).str.strip() != ""]
        num_ok = sum(parse_number(v)[1] == "ok" for v in nn.head(500)) / max(len(nn.head(500)), 1)
        date_ok = sum(parse_date(v, dayfirst)[1] == "ok" for v in nn.head(500)) / max(len(nn.head(500)), 1)
        rows.append({
            "column": c,
            "non_missing": len(nn),
            "missing": n - len(nn),
            "missing_pct": round(100 * (n - len(nn)) / n, 1) if n else 0.0,
            "unique": int(nn.astype(str).nunique()),
            "numeric_like_pct": round(100 * num_ok, 1),
            "date_like_pct": round(100 * date_ok, 1),
            "sample": ", ".join(map(str, nn.astype(str).head(3).tolist())),
        })
    return pd.DataFrame(rows)


def duplicate_row_count(df: pd.DataFrame) -> int:
    return int(df.drop(columns=["__src_row"], errors="ignore").duplicated().sum())


# ----------------------------------------------------------------------------------------
# Value parsers.  Each returns (value, quality) with quality in {"ok", "repaired", "invalid", "blank"}.
# "repaired" means a plausible fix was found - it becomes a *suggestion* the user must approve.
# ----------------------------------------------------------------------------------------
_BLANKS = {"", "nan", "none", "null", "n/a", "na", "nil", "-", "--", "#n/a"}


def _is_blank(v) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and np.isnan(v):
        return True
    if v is pd.NaT:
        return True
    return isinstance(v, str) and v.strip().lower() in _BLANKS


def parse_number(v):
    if _is_blank(v):
        return np.nan, "blank"
    if isinstance(v, bool):
        return np.nan, "invalid"
    if isinstance(v, (int, float, np.integer, np.floating)):
        return float(v), "ok"
    s = str(v).strip()
    if re.fullmatch(r"[-+]?\d+(\.\d+)?", s):
        return float(s), "ok"
    t = s
    neg = False
    if re.fullmatch(r"\(.*\)", t):
        neg, t = True, t[1:-1]
    t = re.sub(r"(?i)\b(inr|rs\.?|rupees?)\b", "", t)
    t = t.replace("₹", "").replace("$", "").replace(",", "").replace(" ", "")
    t = re.sub(r"(?i)(/-|dr|cr)$", "", t)
    if t.endswith("-") and re.fullmatch(r"\d+(\.\d+)?-", t):
        neg, t = True, t[:-1]
    if re.fullmatch(r"[-+]?\d+(\.\d+)?", t):
        val = float(t)
        return (-val if neg else val), "repaired"
    return np.nan, "invalid"


def parse_date(v, dayfirst: bool = True):
    """Returns (Timestamp|NaT, quality). Excel serial numbers stored as text/number are 'repaired'."""
    if _is_blank(v):
        return pd.NaT, "blank"
    if isinstance(v, (pd.Timestamp,)) or hasattr(v, "year") and hasattr(v, "month") and hasattr(v, "day"):
        ts = pd.Timestamp(v)
        return (ts.normalize(), "ok") if 1950 <= ts.year <= 2100 else (pd.NaT, "invalid")
    if isinstance(v, (int, float, np.integer, np.floating)) or (isinstance(v, str) and re.fullmatch(r"\d{5}(\.\d+)?", v.strip())):
        n = float(v)
        if 20000 <= n <= 60000:
            return (pd.Timestamp("1899-12-30") + pd.Timedelta(days=int(n))).normalize(), "repaired"
        return pd.NaT, "invalid"
    s = str(v).strip()
    try:
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", s):
            ts = pd.to_datetime(s, format="%Y-%m-%d")
        else:
            ts = pd.to_datetime(s, dayfirst=dayfirst, errors="raise", format="mixed")
        ts = pd.Timestamp(ts).normalize()
        if 1950 <= ts.year <= 2100:
            return ts, "ok"
    except (ValueError, TypeError, OverflowError):
        pass
    return pd.NaT, "invalid"


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_period(v, dayfirst: bool = True):
    """Normalise many month representations to 'YYYY-MM'."""
    if _is_blank(v):
        return None, "blank"
    if hasattr(v, "year") and hasattr(v, "month"):
        ts = pd.Timestamp(v)
        return (f"{ts.year:04d}-{ts.month:02d}", "ok") if 1950 <= ts.year <= 2100 else (None, "invalid")
    s = str(v).strip()
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})", s)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}", "ok"
    m = re.fullmatch(r"(?i)([a-z]{3,9})[\s\-/,\.]*(\d{2}|\d{4})", s)
    if m and m.group(1)[:3].lower() in _MONTHS:
        y = int(m.group(2))
        y = y + 2000 if y < 100 else y
        return f"{y:04d}-{_MONTHS[m.group(1)[:3].lower()]:02d}", "ok"
    m = re.fullmatch(r"(\d{1,2})[-/](\d{4})", s)
    if m and 1 <= int(m.group(1)) <= 12:
        return f"{int(m.group(2)):04d}-{int(m.group(1)):02d}", "ok"
    ts, q = parse_date(s, dayfirst)
    if q == "ok":
        return f"{ts.year:04d}-{ts.month:02d}", "ok"
    return None, "invalid"


def parse_id(v):
    if _is_blank(v):
        return None, "blank"
    if isinstance(v, (float, np.floating)) and float(v).is_integer():
        return str(int(v)), "ok"
    s = re.sub(r"\s+", " ", str(v).strip()).upper()
    if re.fullmatch(r"\d+\.0", s):
        s = s[:-2]
    return s, "ok"


def parse_text(v):
    if _is_blank(v):
        return None, "blank"
    return re.sub(r"\s+", " ", str(v).strip()), "ok"


_EXIT_WORDS = ("resign", "exit", "terminat", "left", "inactive", "separat", "abscond", "relieved", "retire", "deceased")


def parse_status(v):
    if _is_blank(v):
        return None, "blank"
    s = str(v).strip()
    return s, "ok"


def normalise_employee_status(s) -> str | None:
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return None
    t = str(s).lower()
    return "exited" if any(w in t for w in _EXIT_WORDS) else "active"


# ----------------------------------------------------------------------------------------
# Mapping application
# ----------------------------------------------------------------------------------------
@dataclass
class MappingResult:
    processed: pd.DataFrame
    raw: pd.DataFrame
    issues: pd.DataFrame
    suggestions: pd.DataFrame
    rows_read: int
    missing_required: list[str] = field(default_factory=list)


def check_mapping(kind: str, mapping: dict[str, str | None]) -> list[str]:
    """Return human-readable problems with a mapping (empty list = OK)."""
    problems = []
    for f in schema.required_fields(kind):
        if not mapping.get(f):
            problems.append(f"Required field '{schema.fields(kind)[f]['label']}' is not mapped to any column.")
    cols = [c for c in mapping.values() if c]
    dups = {c for c in cols if cols.count(c) > 1}
    for c in dups:
        problems.append(f"Source column '{c}' is mapped to more than one field.")
    return problems


def apply_mapping(df: pd.DataFrame, kind: str, mapping: dict[str, str | None], source_name: str, dayfirst: bool = True) -> MappingResult:
    problems = check_mapping(kind, mapping)
    if problems:
        raise FileValidationError(" ".join(problems))
    n = len(df)
    flds = schema.fields(kind)
    proc: dict[str, list] = {}
    raw: dict[str, list] = {}
    issues: list[dict] = []
    suggestions: list[dict] = []
    emp_series = None
    srows = [int(x) for x in df["__src_row"].tolist()]
    if mapping.get("employee_id"):
        emp_series = [parse_id(v)[0] for v in df[mapping["employee_id"]]]

    for fname, spec in flds.items():
        src = mapping.get(fname)
        ftype = spec["type"]
        out: list = []
        rawcol: list = []
        pii_vals: list = []
        vals = df[src].tolist() if src else [None] * n
        for i in range(n):
            v = vals[i]
            rawcol.append(None if _is_blank(v) else str(v))
            eid = emp_series[i] if emp_series else None
            row_id = i
            srow = srows[i]
            if src is None:
                out.append(None if ftype not in ("number",) else np.nan)
                continue
            if ftype == "id":
                val, q = parse_id(v)
            elif ftype == "number":
                val, q = parse_number(v)
            elif ftype == "date":
                val, q = parse_date(v, dayfirst)
            elif ftype == "period":
                val, q = parse_period(v, dayfirst)
            elif ftype in ("pan", "bank"):
                val, q = (security.normalise_pan(v) if ftype == "pan" else security.normalise_bank(v)), "ok"
                if val is None:
                    q = "blank"
                elif ftype == "pan" and not security.is_valid_pan(val):
                    issues.append(dict(dataset=kind, source=source_name, row_id=row_id, employee_id=eid, column_name=fname,
                                       raw_value=security.mask_value(val), issue_type="invalid_identifier",
                                       message=f"Source row {srow}: PAN does not match the format AAAAA9999A."))
                elif ftype == "bank" and not security.is_valid_bank(val):
                    issues.append(dict(dataset=kind, source=source_name, row_id=row_id, employee_id=eid, column_name=fname,
                                       raw_value=security.mask_value(val), issue_type="invalid_identifier",
                                       message=f"Source row {srow}: bank account should be 9-18 digits."))
                pii_vals.append(val)
                continue
            else:  # text / status
                val, q = parse_text(v) if ftype == "text" else parse_status(v)
            if q == "invalid":
                kind_txt = {"number": "salary / amount format", "date": "date", "period": "period"}.get(ftype, "value")
                issues.append(dict(dataset=kind, source=source_name, row_id=row_id, employee_id=eid, column_name=fname,
                                   raw_value=str(v), issue_type={"number": "incorrect_number_format", "date": "invalid_date",
                                                                  "period": "invalid_period"}.get(ftype, "invalid_value"),
                                   message=f"Source row {srow}: '{v}' is not a valid {kind_txt}; the value was left empty for correction."))
                out.append(np.nan if ftype == "number" else None if ftype != "date" else pd.NaT)
            elif q == "repaired":
                if ftype == "number":
                    sugg, shown = float(val), f"{val:.2f}".rstrip("0").rstrip(".")
                    reason = "Formatted number (currency symbol / separators) converted to a plain number."
                    itype = "incorrect_number_format"
                else:
                    sugg, shown = pd.Timestamp(val).strftime("%Y-%m-%d"), pd.Timestamp(val).strftime("%Y-%m-%d")
                    reason = "Excel serial number interpreted as a date."
                    itype = "invalid_date"
                suggestions.append(dict(dataset=kind, row_id=row_id, employee_id=eid, column_name=fname, original=str(v),
                                        suggested=shown, issue_type=itype, reason=reason, status="pending"))
                issues.append(dict(dataset=kind, source=source_name, row_id=row_id, employee_id=eid, column_name=fname,
                                   raw_value=str(v), issue_type=itype, message=f"Source row {srow}: {reason} Awaiting approval."))
                out.append(np.nan if ftype == "number" else pd.NaT)
            else:
                out.append(val)
        # post-process by type
        if ftype in ("pan", "bank"):
            ns = "pan" if ftype == "pan" else "bank"
            proc[f"{fname}_masked"] = [security.mask_value(x) for x in pii_vals] if src else [None] * n
            proc[f"{fname}_hash"] = [security.keyed_hash(x, ns) for x in pii_vals] if src else [None] * n
            raw[f"{fname}_masked"] = proc[f"{fname}_masked"]
            raw[f"{fname}_hash"] = proc[f"{fname}_hash"]
        else:
            proc[fname] = out
            raw[fname] = rawcol

    processed = pd.DataFrame(proc)
    for c in schema.typed_columns(kind, "date"):
        processed[c] = pd.to_datetime(processed[c], errors="coerce")
    for c in schema.typed_columns(kind, "number"):
        processed[c] = pd.to_numeric(processed[c], errors="coerce")
    if kind == "employee_master":
        # derive status when it was not supplied
        has_status = processed["status"].notna()
        derived = np.where(processed["exit_date"].notna() | processed["last_working_date"].notna(), "Exited", "Active")
        processed["status"] = np.where(has_status, processed["status"], derived)
    processed["_row_id"] = np.arange(n)
    processed["_source"] = source_name
    rawdf = pd.DataFrame(raw)
    rawdf["_row_id"] = np.arange(n)
    rawdf["_source"] = source_name
    return MappingResult(processed=processed, raw=rawdf, issues=pd.DataFrame(issues), suggestions=pd.DataFrame(suggestions), rows_read=n)
