"""Data Hub: independent uploads per dataset, intelligent column mapping, preview, cleaning workspace."""
from __future__ import annotations

import hashlib

import pandas as pd
import streamlit as st

import pais_config
import pais_cleaning as cleaning
import pais_db as db
import pais_ingest as ingest
import pais_sample_data as sample_data
import pais_schema as schema
import pais_services as services
import ui_state as state
import ui_theme as theme


@st.cache_data(show_spinner="Reading workbook…", max_entries=8)
def _read(name: str, content: bytes):
    return ingest.read_workbook(name, content)


def render():
    theme.page_header("Data Hub", "Upload company files, map their columns, preview, import - then clean and verify the data")
    eng = state.engine()
    counts = services.dataset_counts(eng)
    cols = st.columns(len(schema.DATASETS))
    for c, (k, d) in zip(cols, schema.DATASETS.items()):
        c.markdown(theme.kpi(d["label"], f"{counts[k]:,} rows" if counts[k] else "not loaded", "", "green" if counts[k] else "amber"), unsafe_allow_html=True)
    st.write("")
    tab_up, tab_clean, tab_hist = st.tabs(["Upload & map", "Cleaning workspace", "Import history"])
    with tab_up:
        _upload_tab(eng)
    with tab_clean:
        _cleaning_tab(eng)
    with tab_hist:
        _history_tab(eng)


# ----------------------------------------------------------------------------------------
def _upload_tab(eng):
    u = state.user()
    if state.can("reset_data") or state.can("upload_employee_master"):
        with st.expander("Sample dataset (entirely fictional)", expanded=counts_empty(eng)):
            st.write("Loads fictional Indian payroll workbooks with deliberate test cases (duplicate employee, salary after exit, attendance mismatch, "
                     "unapproved bonus, excessive overtime, salary jump, missing master record) through the normal import pipeline. "
                     "It replaces data in all seven datasets.")
            dirty = st.checkbox("Include data-quality problems (inconsistent departments, invalid date, text salaries)", value=True)
            if st.button("Load sample dataset", key="load_sample", type="primary"):
                if not (state.can("upload_employee_master") and state.can("upload_payroll_register")):
                    st.error("Loading the full sample needs an HR + Finance capable role (use the Administrator account).")
                else:
                    with st.spinner("Importing sample workbooks…"):
                        res = services.load_sample(eng, u, dirty=dirty)
                    st.success("Sample loaded: " + ", ".join(f"{schema.DATASETS[k]['label']} {v['rows']}" for k, v in res.items()))
                    st.rerun()
    st.markdown("#### Upload files")
    st.caption("Each dataset is uploaded independently (.xlsx, .xls, .csv). Macro-enabled workbooks are rejected and formulas are never executed - only stored values are read.")
    tabs = st.tabs([d["label"] for d in schema.DATASETS.values()])
    for tab, kind in zip(tabs, schema.DATASETS):
        with tab:
            _upload_one(eng, kind)


def counts_empty(eng) -> bool:
    return sum(services.dataset_counts(eng).values()) == 0


def _upload_one(eng, kind: str):
    spec = schema.DATASETS[kind]
    perm = spec["permission"]
    if not state.can(perm):
        st.info(f"Your role ({state.user()['role']}) cannot upload {spec['label']}. Roles that can: "
                + ", ".join(sorted(pais_config.PERMISSIONS[perm])) + ".")
        return
    f = st.file_uploader(f"{spec['label']} file", type=["xlsx", "xls", "csv"], key=f"up_{kind}", accept_multiple_files=False)
    if f is None:
        req = ", ".join(schema.fields(kind)[r]["label"] for r in schema.required_fields(kind))
        st.caption(f"Required fields: {req}. All other fields are optional - the related checks are skipped when absent.")
        return
    content = f.getvalue()
    try:
        sheets = _read(f.name, content)
    except ingest.FileValidationError as e:
        st.error(f"**Upload rejected:** {e}")
        return
    sig = hashlib.md5(content).hexdigest()[:8]
    if f.name.lower().endswith(".xlsx"):
        n_form = ingest.count_formula_cells(content)
        if n_form:
            st.warning(f"The workbook contains {n_form:,} formula cell(s). Formulas are not executed; the last saved values are imported.")
    c1, c2, c3 = st.columns([2, 1, 1])
    sheet = c1.selectbox("Sheet", list(sheets), key=f"sheet_{kind}_{sig}", help="Every non-empty sheet in the workbook is listed.")
    raw = sheets[sheet]
    auto_hr = ingest.detect_header_row(raw)
    hr = int(c2.number_input("Header row (1 = first row)", 1, max(len(raw), 1), auto_hr + 1, key=f"hr_{kind}_{sig}_{sheet}")) - 1
    mode = c3.radio("Import mode", ["replace", "append"], horizontal=True, key=f"mode_{kind}_{sig}", help="Replace overwrites this dataset; append adds rows.")
    df = ingest.apply_header(raw, hr)
    if len(df) == 0:
        st.error("No data rows were found below the header row.")
        return
    rules = state.rules()
    st.markdown("**1 · File inspection**")
    prof = ingest.profile_columns(df, rules["dayfirst"])
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Rows", f"{len(df):,}")
    m2.metric("Columns", len(prof))
    m3.metric("Fully duplicated rows", ingest.duplicate_row_count(df))
    m4.metric("Cells missing", f"{int(prof['missing'].sum()):,}")
    with st.expander("Column profile (missing values, numeric / date formats)"):
        st.dataframe(prof, width="stretch", hide_index=True)
    st.markdown("**2 · Column mapping**")
    st.caption("Suggested automatically from header names - override anything that is wrong.")
    src_cols = [c for c in df.columns if c != "__src_row"]
    sugg = schema.suggest_mapping(src_cols, kind)
    mapping: dict = {}
    grid = st.columns(3)
    for i, (fname, fspec) in enumerate(schema.fields(kind).items()):
        opts = ["— not mapped —"] + src_cols
        default = opts.index(sugg[fname]) if sugg.get(fname) in opts else 0
        lab = fspec["label"] + (" *" if fspec.get("required") else "") + (" 🔒" if fspec.get("pii") else "")
        pick = grid[i % 3].selectbox(lab, opts, index=default, key=f"map_{kind}_{sig}_{sheet}_{hr}_{fname}")
        mapping[fname] = None if pick == opts[0] else pick
    problems = ingest.check_mapping(kind, mapping)
    for p in problems:
        st.error(p)
    st.markdown("**3 · Preview (nothing is imported yet)**")
    if problems:
        return
    try:
        res = ingest.apply_mapping(df, kind, mapping, f.name, dayfirst=rules["dayfirst"])
    except ingest.FileValidationError as e:
        st.error(str(e))
        return
    pv = res.processed.drop(columns=["_row_id", "_source"]).head(15)
    st.dataframe(pv, width="stretch", hide_index=True)
    st.caption("PAN and bank account numbers are shown masked and are stored only as masked text plus a keyed hash - plaintext is never saved.")
    a, b = st.columns(2)
    a.metric("Values that could not be read (left empty, listed for correction)", len(res.issues[res.issues["issue_type"] != "invalid_identifier"]) if len(res.issues) else 0)
    b.metric("Auto-repairable values (need your approval in Cleaning)", len(res.suggestions))
    if len(res.issues):
        with st.expander(f"All {len(res.issues)} import issue(s)"):
            st.dataframe(res.issues, width="stretch", hide_index=True)
    if kind == "employee_master":
        dups = res.processed[res.processed["employee_id"].duplicated(keep=False) & res.processed["employee_id"].notna()]
        if len(dups):
            st.warning(f"{dups['employee_id'].nunique()} employee ID(s) appear more than once. They are imported as-is and flagged for review - nothing is dropped.")
    if mode == "append":
        st.info("Append adds these rows after the existing ones; duplicates are not removed.")
    if st.button(f"Import {len(df):,} rows into {spec['label']}", key=f"imp_{kind}_{sig}", type="primary"):
        try:
            out = services.import_result(eng, state.user(), kind, res, f.name, sheet, mapping, mode)
        except Exception as e:  # surfaced to the user, never swallowed
            st.error(f"Import failed: {e}")
            return
        st.success(f"Imported {out['rows']:,} rows. {out['issues']} issue(s) logged; {out['suggestions']} suggestion(s) waiting in the Cleaning workspace.")
        st.rerun()


# ----------------------------------------------------------------------------------------
def _cleaning_tab(eng):
    data = state.bundle()
    if sum(len(v) for v in data.values()) == 0:
        theme.empty_state("No data to clean yet.")
        return
    if not state.can("clean_data"):
        st.info("Your role can review but not change data. Cleaning requires HR, Finance or Administrator.")
    s = cleaning.scan(eng, data)
    c = {k: (len(v) if k != "missing_values" else int(v["missing_rows"].sum()) if len(v) else 0) for k, v in s.items()}
    theme.kpi_row([("Missing values", f"{c['missing_values']:,}", "required / key fields", "amber" if c["missing_values"] else "green"),
                   ("Duplicate employee IDs", f"{c['duplicate_employee_ids']:,}", "rows affected", "red" if c["duplicate_employee_ids"] else "green"),
                   ("Invalid dates", f"{c['invalid_dates']:,}", "", "red" if c["invalid_dates"] else "green"),
                   ("Salary formats", f"{c['salary_formats']:,}", "text amounts", "amber" if c["salary_formats"] else "green"),
                   ("Department variants", f"{c['department_variants']:,}", "", "amber" if c["department_variants"] else "green"),
                   ("Unmatched employees", f"{c['unmatched_employees']:,}", "IDs not in master", "red" if c["unmatched_employees"] else "green")])
    st.write("")
    sub = st.tabs(["Suggested corrections", "Fix a value", "Findings", "Duplicates", "Transformation history", "Export"])
    with sub[0]:
        if st.button("Scan for inconsistent department names", key="scan_dept"):
            n = cleaning.add_department_suggestions(eng)
            st.toast(f"{n} department suggestion(s) added")
            st.rerun()
        pend = cleaning.pending_suggestions(eng)
        if len(pend) == 0:
            st.success("No pending suggestions.")
        else:
            st.caption("Review each proposal. Approving changes the processed data (the original stays in the raw table and the change is logged). Rejecting keeps the current value.")
            pend = pend.assign(approve=False, reject=False)
            ed = st.data_editor(pend[["approve", "reject", "id", "dataset", "employee_id", "column_name", "original", "suggested", "reason"]],
                                key="sugg_editor", hide_index=True, width="stretch", disabled=["id", "dataset", "employee_id", "column_name", "original", "reason"],
                                column_config={"suggested": st.column_config.TextColumn("Suggested (editable)")})
            b1, b2, b3 = st.columns(3)
            if b1.button("Apply selected decisions", type="primary", key="apply_dec", disabled=not state.can("clean_data")):
                n = 0
                for r in ed.itertuples():
                    if r.approve and r.reject:
                        st.error(f"Suggestion {r.id}: choose approve OR reject, not both.")
                        continue
                    try:
                        if r.approve:
                            cleaning.decide_suggestion(eng, state.user(), int(r.id), True, override_value=r.suggested)
                            n += 1
                        elif r.reject:
                            cleaning.decide_suggestion(eng, state.user(), int(r.id), False)
                            n += 1
                    except Exception as e:
                        st.error(f"Suggestion {r.id}: {e}")
                st.toast(f"{n} decision(s) recorded")
                st.rerun()
            if b2.button("Approve ALL pending", key="appr_all", disabled=not state.can("clean_data")):
                n = cleaning.approve_all(eng, state.user())
                st.toast(f"{n} correction(s) applied")
                st.rerun()
    with sub[1]:
        _fix_value(eng, data, s)
    with sub[2]:
        st.markdown("**Missing values**")
        theme.table(s["missing_values"], "mv", 220, search=False)
        st.markdown("**Invalid dates** (left empty at import)")
        theme.table(s["invalid_dates"], "idt", 220, search=False)
        st.markdown("**Incorrect salary / amount formats**")
        theme.table(s["salary_formats"], "sf", 220, search=False)
        st.markdown("**Inconsistent department names**")
        theme.table(s["department_variants"], "dv", 220, search=False)
        st.markdown("**Employee IDs not found in the employee master**")
        theme.table(s["unmatched_employees"], "ue", 220, search=False)
        if len(s["other_import_issues"]):
            st.markdown("**Other import issues**")
            theme.table(s["other_import_issues"], "oi", 220, search=False)
    with sub[3]:
        d = s["duplicate_employee_ids"]
        if len(d) == 0:
            st.success("No duplicate employee IDs in the master.")
        else:
            st.dataframe(d, width="stretch", hide_index=True)
            st.caption("Removing a duplicate keeps the chosen row. The removed row stays in the raw table and in the transformation history.")
            eid = st.selectbox("Employee ID", sorted(d["employee_id"].unique()), key="dup_eid")
            rows = d[d["employee_id"] == eid]
            keep = st.selectbox("Row to keep", rows["_row_id"].tolist(), format_func=lambda r: f"row {r} · {rows.set_index('_row_id').loc[r, 'employee_name']}", key="dup_keep")
            if st.button("Remove the other row(s)", key="dup_go", disabled=not state.can("clean_data")):
                try:
                    n = cleaning.merge_duplicate_employee(eng, state.user(), eid, int(keep))
                    st.success(f"{n} duplicate row(s) removed from processed data (originals retained).")
                    st.rerun()
                except Exception as e:
                    st.error(str(e))
    with sub[4]:
        ds = st.selectbox("Dataset", ["(all)"] + list(schema.DATASETS), key="th_ds")
        theme.table(cleaning.transform_history(eng, None if ds == "(all)" else ds), "th", 380)
        st.caption("Original uploaded values are preserved in the raw_ tables; every change below is append-only.")
    with sub[5]:
        st.write("Cleaned datasets plus the transformation history in one workbook. PAN and bank numbers are not included.")
        st.download_button("Download cleaned data (Excel)", cleaning.export_cleaned_workbook(eng, state.can("view_names")), "cleaned_datasets.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="dl_clean")


def _fix_value(eng, data, s):
    st.caption("Correct a single value in the processed data. Invalid dates and unreadable amounts found at import are pre-listed below.")
    iss = pd.concat([s["invalid_dates"], s["salary_formats"], s["other_import_issues"]], ignore_index=True)
    iss = iss[iss["issue_type"] != "invalid_identifier"] if len(iss) else iss
    if len(iss):
        st.markdown("**Values awaiting correction**")
        st.dataframe(iss[["dataset", "row_id", "employee_id", "column_name", "raw_value", "message"]], width="stretch", hide_index=True)
    c1, c2, c3 = st.columns(3)
    kind = c1.selectbox("Dataset", [k for k in schema.DATASETS if len(data[k])], format_func=lambda k: schema.DATASETS[k]["label"], key="fx_ds")
    df = data[kind]
    editable = [n for n, sp in schema.fields(kind).items() if not sp.get("pii")]
    col = c2.selectbox("Field", editable, key="fx_col")
    emp = c3.selectbox("Employee ID", ["(any)"] + sorted(df["employee_id"].dropna().unique().tolist()), key="fx_emp")
    sub = df if emp == "(any)" else df[df["employee_id"] == emp]
    show_cols = list(dict.fromkeys(["_row_id", "employee_id"] + [c for c in ("period",) if c in sub.columns] + [col]))
    show = sub[show_cols].head(200)
    st.dataframe(show, width="stretch", hide_index=True, height=220)
    r1, r2 = st.columns([1, 2])
    rid = r1.number_input("Row id", min_value=0, value=int(show["_row_id"].iloc[0]) if len(show) else 0, step=1, key="fx_rid")
    val = r2.text_input("New value (blank = clear)", key="fx_val", help="Dates: DD-MM-YYYY or YYYY-MM-DD. Numbers: plain digits. Periods: YYYY-MM.")
    why = st.text_input("Reason (recorded in the history)", key="fx_why")
    if st.button("Apply correction", key="fx_go", type="primary", disabled=not state.can("clean_data")):
        try:
            cleaning.apply_edit(eng, state.user(), kind, int(rid), col, val, "manual_edit", why)
            st.success("Correction applied and logged.")
            st.rerun()
        except (ValueError, KeyError) as e:
            st.error(str(e))


def _history_tab(eng):
    with eng.connect() as con:
        h = pd.read_sql_query("SELECT ts, username, dataset, filename, sheet, mode, rows_read, rows_imported, issues, suggestions FROM import_log ORDER BY id DESC", con)
    if len(h) == 0:
        theme.empty_state("No imports yet.")
    else:
        theme.table(h, "imph", 380)
