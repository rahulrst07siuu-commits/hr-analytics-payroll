# Payroll Intelligence & Audit System (PAIS)

A local, Streamlit-based payroll audit and analytics platform for Indian payroll data. It imports real company Excel / CSV files,
cleans them with a full audit trail, runs 13 configurable audit rules, quantifies financial exposure, and produces PDF / Excel reports.

* Python 3.11+, Streamlit, Pandas / NumPy, Plotly, SQLite + SQLAlchemy, OpenPyXL, scikit-learn, ReportLab
* All financial calculations are deterministic Python. Gemini (optional) only drafts commentary.
* No hard-coded dashboard values: with no data every KPI shows `n/a` and every chart says why it is empty.

---------------------------------------------------------------------------------------------------

## 1. Windows installation (5 minutes)

1. Install **Python 3.11 or newer** from <https://www.python.org/downloads/> - tick **"Add python.exe to PATH"**.
2. (Recommended) Install **Google Chrome**. It is only used to draw charts inside PDF reports; PDFs are still produced without it.
3. Unzip the project, open the folder and double-click **`install_windows.bat`**
   (creates `.venv`, installs `requirements.txt`, creates the database and the four role accounts).
   Or from PowerShell:
   ```powershell
   cd payroll_audit
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   python init_db.py
   ```
4. Start the application with **`run_app.bat`**, or:
   ```powershell
   .\.venv\Scripts\Activate.ps1
   streamlit run app.py
   ```
   It opens at <http://localhost:8501>.

**First sign-in.** On first run the system creates `admin`, `hr`, `finance` and `auditor` with *random* passwords, printed by
`init_db.py` and saved to `data\FIRST_RUN_CREDENTIALS.txt`. Sign in, change the password under *Settings → My account*, then delete that file.
Forgotten password: `python reset_password.py admin`.

**Try it immediately:** sign in as `admin` → *Data Hub* → *Sample dataset* → **Load sample dataset** → *Audit Exception Center* → **Run payroll audit**.

macOS / Linux: `./run_app.sh`.

## 2. Using your own data

*Data Hub → Upload & map*. Each of the seven datasets has its own uploader (.xlsx, .xls, .csv), so files can be loaded independently and in any order.

1. **Inspection** - sheets, header row (auto-detected, adjustable), per-column missing %, numeric / date likeness, duplicate rows.
2. **Column mapping** - suggested from header names / synonyms (e.g. `Emp Code`, `DOJ`, `Special Allowance`, `LOP`), always overridable. Required fields are marked `*`.
3. **Preview** - the first rows exactly as they will be stored, plus counts of unreadable and auto-repairable values. Nothing is saved until you click Import.
4. **Import** - *replace* or *append*. Unreadable values are left empty **and listed**; formatted amounts like `₹ 45,000` become *suggestions you approve*.

| Dataset | Required fields | Unlocks |
|---|---|---|
| Employee Master | Employee ID, Department | department / grade / manager / exit analysis, status & identifier checks |
| Payroll Register | Employee ID, Period, Gross pay | everything financial |
| Attendance Register | Employee ID, Period, Days present | attendance reconciliation, absenteeism |
| Salary Structure | Employee ID, Annual CTC | CTC, structure, band analysis |
| Overtime Register | Employee ID, Period, OT hours | overtime limits and unsupported overtime |
| Performance & Grade | Grade | bands, compa-ratio |
| Bonus & Approval Register | Employee ID, Period, Bonus amount | unapproved bonus |

Rules whose data is missing are **skipped and reported as skipped** - never silently passed.

## 3. Modules

Executive Dashboard · Employee Master · Payroll Register · Attendance · Overtime Intelligence · CTC Analysis · Payroll Reconciliation ·
Fraud & Anomaly · Statutory Compliance · Audit Exception Center · Financial Impact · Management Reports · Data Hub (upload, mapping, cleaning) · Settings & Audit Trail.

Sidebar filters (period range, department, grade, employee) apply to every chart, table, KPI, exception list and report.

### Data cleaning workspace
Detects missing values, duplicate employee IDs, invalid dates, incorrect salary formats, inconsistent department names (`Hr`, `H.R.`, `Human Resource`) and unmatched employee IDs.
Approve / reject / edit suggestions, fix single values, resolve duplicates, export cleaned data. The **original upload is kept** (`raw_*` tables) and every change is written to an append-only **transformation history**.
Suspicious amounts and outliers are only ever *listed* - nothing is deleted.

## 4. Audit rules

| # | Rule | What it tests | Impact type |
|---|---|---|---|
| 1 | Payroll vs attendance | paid days vs days supported by attendance (± tolerance) | leakage / underpayment |
| 2 | Active / exited verification | pay before joining, exited-but-paid without date, active staff missing from payroll | leakage / exposure / info |
| 3 | Salary after last working date | whole periods or days paid after exit | leakage (Critical for whole periods) |
| 4 | Duplicate salary payments | repeated employee-period lines, re-used payment references | leakage / exposure |
| 5 | Duplicate identifiers | duplicate employee IDs; same PAN / bank account on different IDs | exposure |
| 6 | Unapproved bonus | bonus paid without an approved, approver-signed register entry (or above approved amount) | leakage |
| 7 | Salary variation | full-month-equivalent fixed pay change above threshold, unless a salary revision is on record | exposure / underpayment |
| 8 | Overtime limits | hours above monthly limit; overtime pay not supported by the register | exposure / leakage |
| 9 | Paid days | negative, above days in month, not whole/half days, blank | leakage / info |
| 10 | CTC vs payroll | monthly fixed cost above prorated CTC; CTC ≠ sum of components | leakage / exposure |
| 11 | Salary structure mismatch | basic / HRA / allowances vs effective structure (prorated) | leakage / underpayment |
| 12 | Missing employee records | IDs in payroll etc. with no master record | exposure (Critical for paid IDs) |
| 13 | Statutory PF / ESI | recorded vs configured statutory calculation | exposure |

Every exception carries employee ID, department, period, rule, severity, financial impact, impact type, explanation, recommended action and a **calculation string** showing the inputs and arithmetic behind the amount.
Severity escalates automatically at configurable rupee thresholds. Thresholds, rates, ceilings and rule switches are editable in *Settings → Audit rules* (Administrator).

**Reading the money.** *Leakage* = probable overpayment; *exposure* = amount at risk pending verification; *underpayment* = employee may be owed. They are shown separately and are **not additive**.
*Financial Impact → De-duplicated view* removes double counting where several rules flag the same employee-month.

### Exception workflow
Review → assign owner → investigation notes → Pending / Verified / Resolved / False Positive → corrective action → recovery amount. Re-running the audit never resets this work: exceptions are keyed on rule + employee + period.

## 5. Security and controls

* **Roles** - Administrator, HR, Finance, Auditor with a permission matrix (`pais/config.py`). Examples: only HR uploads the employee master, only Finance uploads payroll, only Administrator edits rules and users, Finance cannot see employee names.
* **PAN and bank account numbers are never stored in plaintext.** Only a masked value (last 4) and a keyed HMAC-SHA256 hash (used for duplicate detection) are saved. Dashboards never show identifiers; names are shown only to roles that may see them.
* **Passwords** - scrypt with per-user salt; policy ≥10 chars with upper, lower, digit; lockout after 5 failures for 5 minutes; random initial passwords with forced change.
* **Immutable audit history** - `audit_trail`, `transform_log` and `exception_events` are append-only (database triggers abort UPDATE/DELETE) and the audit trail is hash-chained, so tampering with the file is detected (*Settings → Audit trail → verify*).
* **Uploads** - extension, size, magic-byte and zip checks; macro-enabled formats and workbooks containing a VBA project are rejected; formulas are never evaluated (only stored values are read); exports neutralise formula injection.
* **Secrets** - `GEMINI_API_KEY` and `PAIS_SECRET_KEY` come from environment variables only. Back up `data\.secret_key` (or set `PAIS_SECRET_KEY`): without it duplicate-identifier matching of previously imported data cannot be reproduced.

### AI (Gemini, optional)
Off unless `GEMINI_API_KEY` is set **and** you tick the authorisation box for each request. The exact payload is shown first: aggregated figures and exception text only, employee IDs replaced by `EMP-001…`, no names, PAN or bank data.
Tasks: explain anomalies, summarise findings, management commentary, control improvements, draft observations. AI cannot approve payments, change records or declare fraud; its text is clearly marked as a draft for review.
```powershell
pip install google-genai
set GEMINI_API_KEY=your-key
```

## 6. Reports (Management Reports)

Payroll Audit Report (PDF) · Executive Management Summary (PDF) · Payroll Variance (Excel) · Overtime Analysis (Excel) · CTC Analysis (Excel) · Employee Exception Register (Excel) · Data Quality Report (Excel).
Built from the *current filters*; each shows the generation context. In PDFs amounts are written `INR 12,34,567` (the standard PDF fonts have no ₹ glyph).

## 7. Tests

```powershell
run_tests.bat          # or:  pip install -r requirements-dev.txt  &&  python -m pytest -q
```
124 tests: 53 rule unit tests (every rule: positive, negative, arithmetic), 39 acceptance / security tests, 32 headless UI tests.
They cover the nine acceptance points: real Excel / CSV upload · cleaning changes processed data (originals retained) · reconciliation on imported records ·
all injected cases detected with **zero false positives on the other 40+ employees** · traceable amounts · persistence across restart · reports contain the calculated figures (Excel read back, PDF text extracted) ·
filters change charts and tables · invalid files and values produce clear messages. Verified on Python 3.11 and 3.13, with pandas 2.2 and 3.x (the GitHub workflow also runs 3.12).

### Sample data (entirely fictional)
the `sample_*.xlsx` / `sample_overtime_register.csv` files in this folder, which include deliberate data-quality problems (regenerate with `python generate_sample_data.py`): 60 employees in 6 departments, 6 months (Apr–Sep 2025), deliberately non-canonical headers.
Injected test cases and where they should surface - see [TEST_CASES.md](TEST_CASES.md).

## 8. GitHub deployment

```bash
cd payroll_audit
git init -b main
git add .
git status            # confirm no data/, *.db, .env or credentials are listed - .gitignore excludes them
git commit -m "Payroll Intelligence & Audit System"
git remote add origin https://github.com/<your-org>/payroll-audit.git
git push -u origin main
```
Others deploy by cloning, running `install_windows.bat` and `run_app.bat`. **Never commit real payroll data.**
To run the tests automatically on every push, add a GitHub Actions workflow that runs `pip install -r requirements-dev.txt` and `python -m pytest -q`.

**Hosting.** The app is designed to run locally or on a private network. Do **not** put real payroll data on a public host (including free Streamlit Community Cloud). For shared use, run it on a company server or VM behind your VPN / SSO reverse proxy with HTTPS.

## 9. Project layout (one flat folder - no subfolders)

Everything sits next to `app.py`; keep all files together (Streamlit Cloud / GitHub: upload them all to the repository root).

```
app.py                       Streamlit entry point, login, navigation
pais_*.py                    business logic (no Streamlit imports):
  pais_schema / pais_ingest      dataset definitions, header synonyms, validation, parsers, mapping
  pais_cleaning                  issue detection, suggestions, edits, history, export
  pais_audit_engine              13 rules, severity, de-duplication
  pais_analytics / pais_statutory   payroll view, overtime, CTC, bridges, KPIs, filters, PF/ESI maths
  pais_anomaly / pais_charts / pais_reports / pais_ai
  pais_db / pais_services / pais_security / pais_config / pais_utils / pais_logging_setup / pais_sample_data
ui_*.py                      Streamlit pages and theme
test_*.py, conftest.py, tests_helpers.py   pytest suite
init_db.py, reset_password.py, generate_sample_data.py   helper scripts
sample_*.xlsx / .csv         fictional sample data
install_windows.bat, run_app.bat, run_tests.bat, run_app.sh
requirements*.txt, pytest.ini, .gitignore, README.md, TEST_CASES.md
```
At run time the app creates one `data` folder (database, logs, secret key) beside `app.py`; set `PAIS_DATA_DIR` to put it elsewhere.
The dark theme is applied by the launch scripts (`run_app.bat`) and by the app's own styling, so no `.streamlit` folder is needed. On Streamlit Cloud, choose *Settings → Theme → Dark* for the best look.

## 10. Known limitations / assumptions - please read

* **Statutory defaults are configuration, not legal advice**: PF 12% on basic capped at ₹15,000, ESI 0.75% / 3.25% where gross ≤ ₹21,000, gratuity provision 4.81% of basic. Confirm and adjust in *Settings* against current law and your company's PF/ESI practice (e.g. PF on gross).
* Overtime cost uses the payroll register, else the register amount, else `basic ÷ (days × hours) × multiplier`; the basis is shown per row.
* "Budget vs actual CTC" derives the budget from the salary structure (effective-dated, prorated for paid days); department budgets you type in Settings are never pre-filled unless you press the illustrative button.
* SQLite and the built-in login suit a single team on one machine / small server. There is no SSO; the login session ends on browser refresh.
* Salary-variation and attendance rules need sensible periods; very different payroll layouts (multi-row earnings per employee-month) should be pivoted to one row per employee-month before import.
* The Gemini path was written to the public SDKs and its safeguards are tested, but it was not exercised against the live API in development (no key).
* PDF charts need Chrome/Chromium for Kaleido.
