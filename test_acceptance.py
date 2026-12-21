"""End-to-end acceptance tests: the nine verification points from the specification, run on real files and a real SQLite database."""
import io
import json
import sqlite3

import pandas as pd
import pytest

import pais_analytics as an
import pais_anomaly as anomaly
import pais_audit_engine as audit_engine
import pais_charts as charts
import pais_cleaning as cleaning
import pais_db as db
import pais_ingest as ingest
import pais_reports as reports
import pais_sample_data as sample_data
import pais_schema as schema
import pais_security as security
import pais_services as services
from conftest import ADMIN


# ============================================================ 1. uploading actual Excel files
def test_1_real_excel_and_csv_files_import_through_the_pipeline(engine, admin, tmp_path):
    paths = sample_data.write_files(tmp_path / "files", dirty=False)
    assert paths["employee_master"].suffix == ".xlsx" and paths["overtime"].suffix == ".csv"
    frames = sample_data.generate(dirty=False)
    for kind, p in paths.items():
        out = services.import_bytes(engine, admin, kind, p.name, p.read_bytes())
        assert out["rows"] == len(frames[kind])
    counts = services.dataset_counts(engine)
    assert counts["payroll_register"] == len(frames["payroll_register"]) > 300
    loaded = services.load_dataset(engine, "payroll_register")
    assert loaded["gross_pay"].sum() == pytest.approx(frames["payroll_register"]["Gross Salary"].sum())
    assert loaded["period"].min() == "2025-04" and loaded["period"].max() == "2025-09"


def test_1b_unusual_headers_title_rows_and_second_sheet(engine, admin):
    """Company-specific names, junk rows above the header and multiple sheets must still import."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame({"Cover": ["Acme Pvt Ltd - confidential"]}).to_excel(xw, sheet_name="Cover", index=False)
        junk = pd.DataFrame([["Employee listing as on 30-Sep-2025", None, None, None], [None, None, None, None]])
        junk.to_excel(xw, sheet_name="Staff", index=False, header=False)
        pd.DataFrame({"Staff No": ["a-1", "a-2"], "Full Name": ["X", "Y"], "Division": ["Ops", "Ops"], "Date Joined": ["01/04/2020", "15-Aug-2021"]}).to_excel(
            xw, sheet_name="Staff", index=False, startrow=3)
    out = services.import_bytes(engine, admin, "employee_master", "acme.xlsx", buf.getvalue(), sheet="Staff")
    assert out["rows"] == 2
    m = services.load_dataset(engine, "employee_master")
    assert list(m["employee_id"]) == ["A-1", "A-2"] and list(m["department"]) == ["Ops", "Ops"]
    assert m["join_date"].tolist() == [pd.Timestamp("2020-04-01"), pd.Timestamp("2021-08-15")]


def test_1c_formulas_are_never_executed(engine, admin):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Emp Code", "Department", "Name"])
    ws.append(["E1", "Ops", '=HYPERLINK("http://evil","x")'])
    ws.append(["E2", "Ops", "=1+1"])
    b = io.BytesIO()
    wb.save(b)
    assert ingest.count_formula_cells(b.getvalue()) == 2
    services.import_bytes(engine, admin, "employee_master", "f.xlsx", b.getvalue())
    m = services.load_dataset(engine, "employee_master")
    assert m["employee_name"].isna().all()          # uncached formulas are never evaluated: nothing is imported from them
    # text that merely starts with '=' (e.g. a typed value) is neutralised in every export
    evil = pd.DataFrame({"employee_id": ["E1"], "employee_name": ['=HYPERLINK("http://evil","x")']})
    xl = reports._write_book([("t", evil, (), ())])
    cell = pd.read_excel(io.BytesIO(xl), sheet_name="t")["employee_name"].astype(str).tolist()
    assert all(not c.startswith("=") for c in cell)


# ============================================================ 4. exceptions generated correctly
def test_4_every_injected_case_is_detected_and_nothing_else_is_flagged(loaded):
    exc = services.load_exceptions(loaded)
    for rule, emp_id, period in sample_data.INJECTED:
        hit = exc[(exc.rule_id == rule) & (exc.employee_id == emp_id)]
        if period:
            hit = hit[hit.period == period]
        assert len(hit) >= 1, f"missed {rule} {emp_id} {period}"
    clean = exc[~exc.employee_id.isin(sample_data.INJECTED_EMPLOYEES)]
    assert len(clean) == 0, f"false positives: {clean[['employee_id', 'rule_id', 'explanation']].to_dict('records')}"


def test_4b_exception_amounts_for_known_cases(loaded):
    exc = services.load_exceptions(loaded).set_index(["rule_id", "employee_id", "period"])
    assert exc.loc[("unapproved_bonus", "E1030", "2025-09"), "financial_impact"] == 50000
    assert exc.loc[("unapproved_bonus", "E1031", "2025-09"), "financial_impact"] == 40000
    assert exc.loc[("overtime_limit", "E1047", "2025-09"), "financial_impact"] == 12000
    assert exc.loc[("structure_mismatch", "E1058", "2025-09"), "financial_impact"] == pytest.approx(3000, abs=1)
    assert exc.loc[("salary_after_exit", "E1015", "2025-08"), "severity"] == "Critical"
    # the ghost employee is paid for 4 months
    g = exc.loc[("missing_employee", "E9001")].iloc[0]
    assert g.financial_impact > 0 and g.severity == "Critical"


# ============================================================ 5. exposure is traceable
def test_5_every_financial_impact_can_be_recomputed_from_its_calculation_text(loaded):
    exc = services.load_exceptions(loaded)
    assert (exc["calculation"].str.len() > 8).all()
    # independent recomputation for the duplicate payment: impact equals the gross of the duplicated line
    d = exc[(exc.rule_id == "duplicate_salary")].iloc[0]
    pay = services.load_dataset(loaded, "payroll_register")
    line = pay[(pay.employee_id == d.employee_id) & (pay.period == d.period)]
    assert len(line) == 2 and d.financial_impact == pytest.approx(line.gross_pay.iloc[0])
    # independent recomputation for unapproved bonus
    b = exc[(exc.rule_id == "unapproved_bonus") & (exc.employee_id == "E1030")].iloc[0]
    assert str(int(b.financial_impact)) in b.calculation.replace(",", "")
    # attendance mismatch = per-day pay x excess days
    a = exc[(exc.rule_id == "attendance_recon") & (exc.employee_id == "E1025")].iloc[0]
    row = pay[(pay.employee_id == "E1025") & (pay.period == "2025-08")].iloc[0]
    per_day = (row.basic + row.hra + row.allowances) / row.paid_days
    assert a.financial_impact == pytest.approx(per_day * 5, abs=0.01)


# ============================================================ 3. reconciliation runs on imported records
def test_3_reconciliation_uses_imported_data_not_samples(loaded):
    data = services.load_data(loaded)
    view = an.payroll_view(data, services.get_rules(loaded))
    assert len(view) == len(data["payroll_register"])
    r = audit_engine.run_rule("attendance_recon", data, services.get_rules(loaded))
    assert "E1025" in set(r.employee_id)
    # change the imported attendance and the reconciliation result changes
    rid = int(data["attendance"].query("employee_id=='E1025' and period=='2025-08'")["_row_id"].iloc[0])
    with loaded.begin() as con:
        con.exec_driver_sql("UPDATE ds_attendance SET lop_days=0, days_present=26 WHERE _row_id=?", (rid,))
    r2 = audit_engine.run_rule("attendance_recon", services.load_data(loaded), services.get_rules(loaded))
    assert "E1025" not in set(r2[r2.period == "2025-08"].employee_id)


# ============================================================ 2. cleaning changes processed data
def test_2_cleaning_changes_processed_data_keeps_original_and_logs(engine, admin):
    services.load_sample(engine, admin, dirty=True)
    iss = cleaning.scan(engine)
    assert len(iss["invalid_dates"]) == 1 and len(iss["salary_formats"]) == 2
    assert len(iss["duplicate_employee_ids"]) == 2 and len(iss["department_variants"]) == 3 and len(iss["unmatched_employees"]) >= 1
    # suggestion for the text salary: processed value is empty until approved
    ss = services.load_dataset(engine, "salary_structure").set_index("employee_id")
    assert pd.isna(ss.loc["E1003", "basic"])
    sid = int(cleaning.pending_suggestions(engine).query("dataset=='salary_structure'")["id"].iloc[0])
    cleaning.decide_suggestion(engine, admin, sid, True)
    assert services.load_dataset(engine, "salary_structure").set_index("employee_id").loc["E1003", "basic"] > 0
    # rejecting changes nothing
    pid = int(cleaning.pending_suggestions(engine).query("dataset=='payroll_register'")["id"].iloc[0])
    cleaning.decide_suggestion(engine, admin, pid, False)
    assert cleaning.all_suggestions(engine).set_index("id").loc[pid, "status"] == "rejected"
    # department variants approved -> processed data now consistent
    assert cleaning.add_department_suggestions(engine) == 3
    cleaning.approve_all(engine, admin)
    m = services.load_dataset(engine, "employee_master")
    assert set(m[m.employee_id.isin(["E1002", "E1003", "E1004"])]["department"]) == {"Human Resources"}
    # original values preserved in raw table, history recorded
    raw = services.load_dataset(engine, "employee_master", raw=True).set_index("employee_id")
    assert raw.loc["E1003", "department"] == "H.R."
    hist = cleaning.transform_history(engine)
    assert {"approved_suggestion", "rejected_suggestion"} <= set(hist.action)
    row = hist[(hist.employee_id == "E1003") & (hist.column_name == "department")].iloc[0]
    assert (row.before_value, row.after_value) == ("H.R.", "Human Resources")
    # manual correction of the invalid date
    rid = int(m[m.employee_id == "E1005"]["_row_id"].iloc[0])
    cleaning.apply_edit(engine, admin, "employee_master", rid, "join_date", "15-03-2023", reason="HR confirmed")
    assert services.load_dataset(engine, "employee_master").set_index("employee_id").loc["E1005", "join_date"] == pd.Timestamp("2023-03-15")
    # cleaned export reflects the change
    xl = pd.read_excel(io.BytesIO(cleaning.export_cleaned_workbook(engine)), sheet_name="Employee Master")
    assert "H.R." not in set(xl["department"]) and "Transformation history" in pd.ExcelFile(io.BytesIO(cleaning.export_cleaned_workbook(engine))).sheet_names


def test_2b_cleaning_rejects_bad_values_with_clear_messages(engine, admin):
    services.load_sample(engine, admin, dirty=False)
    m = services.load_dataset(engine, "employee_master")
    rid = int(m["_row_id"].iloc[0])
    with pytest.raises(ValueError, match="not a valid date"):
        cleaning.apply_edit(engine, admin, "employee_master", rid, "join_date", "31/02/2024")
    with pytest.raises(ValueError, match="cannot be edited"):
        cleaning.apply_edit(engine, admin, "employee_master", rid, "pan_masked", "X")
    with pytest.raises(KeyError):
        cleaning.apply_edit(engine, admin, "employee_master", 99999, "department", "X")


def test_2c_duplicate_merge_keeps_one_row_and_never_loses_the_original(engine, admin):
    services.load_sample(engine, admin, dirty=False)
    m = services.load_dataset(engine, "employee_master")
    d = m[m.employee_id == "E1007"]
    assert len(d) == 2
    cleaning.merge_duplicate_employee(engine, admin, "E1007", int(d["_row_id"].iloc[0]))
    assert (services.load_dataset(engine, "employee_master").employee_id == "E1007").sum() == 1
    assert (services.load_dataset(engine, "employee_master", raw=True).employee_id == "E1007").sum() == 2


# ============================================================ 6. persistence after restart
def test_6_database_persists_after_application_restart(datadir, admin):
    eng, creds = services.init_system()
    assert set(creds) == {"admin", "hr", "finance", "auditor"}
    services.load_sample(eng, admin, dirty=False)
    run = services.run_audit(eng, admin)
    key = services.load_exceptions(eng).iloc[0].exception_key
    services.update_exception(eng, {"username": "auditor", "role": "Auditor"}, key, status="Verified", owner="finance", note="checked bank advice",
                              corrective_action="Recover in October payroll", recovered_amount=1000)
    n_trail = len(pd.read_sql("SELECT * FROM audit_trail", eng))
    before = services.dataset_counts(eng)
    db.dispose_engine()                                   # "close the application"
    eng2, creds2 = services.init_system()                 # "start it again"
    assert creds2 == {}                                   # accounts were not re-created
    assert services.dataset_counts(eng2) == before
    ex = services.load_exceptions(eng2).set_index("exception_key")
    assert len(ex) == run["total"]
    assert ex.loc[key, "status"] == "Verified" and ex.loc[key, "owner"] == "finance" and ex.loc[key, "recovered_amount"] == 1000
    assert "checked bank advice" in ex.loc[key, "investigation_notes"]
    assert len(pd.read_sql("SELECT * FROM audit_trail", eng2)) >= n_trail
    user, err = services.authenticate(eng2, "admin", creds["admin"])
    assert user and user["role"] == "Administrator"
    assert db.verify_audit_chain(eng2)[0]


def test_6b_rerunning_the_audit_preserves_workflow_state(loaded, admin):
    key = services.load_exceptions(loaded).iloc[0].exception_key
    services.update_exception(loaded, admin, key, status="False Positive", note="valid exit settlement")
    r = services.run_audit(loaded, admin)
    assert r["new"] == 0
    ex = services.load_exceptions(loaded).set_index("exception_key")
    assert ex.loc[key, "status"] == "False Positive"
    assert len(services.exception_events(loaded, key)) >= 3


# ============================================================ 7. reports contain actual calculated results
def _pdf_text(b: bytes) -> str:
    from pypdf import PdfReader
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(b)).pages)


def test_7_reports_contain_real_calculated_numbers(loaded):
    data = services.load_data(loaded)
    rules = services.get_rules(loaded)
    view = an.payroll_view(data, rules)
    exc = services.load_exceptions(loaded)
    s = services.exception_summary(exc)
    # ---- exception register
    xl = pd.read_excel(io.BytesIO(reports.exception_register_excel(exc)), sheet_name="Register")
    assert len(xl) == len(exc)
    assert xl["financial_impact"].sum() == pytest.approx(exc["financial_impact"].sum())
    assert set(xl.employee_id) == set(exc.employee_id)
    assert (xl["calculation"].astype(str).str.len() > 5).all()
    # ---- variance workbook ties to the register
    mc = pd.read_excel(io.BytesIO(reports.payroll_variance_excel(data, rules, view)), sheet_name="Monthly summary")
    assert mc["gross_pay"].sum() == pytest.approx(view["gross_pay"].sum())
    # ---- overtime workbook
    summ = pd.read_excel(io.BytesIO(reports.overtime_excel(data, rules, view)), sheet_name="Summary").set_index("Metric")["Value"]
    fr = an.overtime_frame(data, rules, view)
    assert float(summ["Total overtime hours"]) == pytest.approx(fr["ot_hours"].sum())
    assert float(summ["Total overtime cost (INR)"]) == pytest.approx(fr["ot_cost"].sum())
    # ---- ctc workbook
    ct = pd.read_excel(io.BytesIO(reports.ctc_excel(data, rules, view)), sheet_name="Employee CTC")
    assert ct["annual_ctc"].sum() == pytest.approx(an.ctc_table(data, rules)["annual_ctc"].sum())
    # ---- data quality
    dq = pd.ExcelFile(io.BytesIO(reports.data_quality_excel(loaded, data)))
    assert {"Overview", "Missing values", "Duplicate employee IDs", "Corrections log"} <= set(dq.sheet_names)
    # ---- PDFs
    audit_pdf = _pdf_text(reports.audit_report_pdf(data, rules, view, exc, None))
    assert f"raised {s['total']} active exception" in audit_pdf
    assert "E1030" in audit_pdf and "Unapproved bonus" in audit_pdf and "Missing employee" in audit_pdf.replace("\n", " ")
    execs = _pdf_text(reports.executive_summary_pdf(data, rules, view, exc))
    assert "Executive Management Summary" in execs and f"{s['total']} active exceptions" in execs
    latest = view[view.period == view.period.max()].gross_pay.sum()
    assert reports.fmt_inr(latest) in execs and "INR 28,60,143" in execs and "\u20b9" not in execs


def test_7b_pdf_is_honest_when_no_audit_has_run(engine, admin):
    services.load_sample(engine, admin, dirty=False)
    data = services.load_data(engine)
    view = an.payroll_view(data, services.get_rules(engine))
    t = _pdf_text(reports.audit_report_pdf(data, services.get_rules(engine), view, pd.DataFrame(), None))
    assert "No active exceptions" in t


# ============================================================ 8. filters update charts and tables
def test_8_filters_change_views_charts_and_exceptions(loaded):
    data = services.load_data(loaded)
    rules = services.get_rules(loaded)
    full = an.payroll_view(data, rules)
    f_dept = {"departments": ["Production"]}
    v_dept = an.payroll_view(an.apply_filters(data, f_dept), rules)
    assert 0 < len(v_dept) < len(full) and set(v_dept.department) == {"Production"}
    f_per = {"period_from": "2025-08", "period_to": "2025-09"}
    v_per = an.payroll_view(an.apply_filters(data, f_per), rules)
    assert set(v_per.period) == {"2025-08", "2025-09"}
    f_grade = {"grades": ["G5"]}
    v_g = an.payroll_view(an.apply_filters(data, f_grade), rules)
    assert 0 < len(v_g) < len(full)
    f_emp = {"employees": ["E1001", "E1002"]}
    assert set(an.payroll_view(an.apply_filters(data, f_emp), rules).employee_id) == {"E1001", "E1002"}
    # chart data follows the filter
    def total(fig):
        return sum(float(sum(t.y)) for t in fig.data if t.type == "bar")
    assert total(charts.monthly_cost_chart(v_dept)) < total(charts.monthly_cost_chart(full))
    assert set(charts.dept_payroll_chart(v_dept).data[0].y) == {"Production"}
    assert len(charts.monthly_cost_chart(v_per).data[0].x) == 2
    # KPI tables and the overtime analytics respond too
    ot_full = an.overtime_summary(an.overtime_frame(data, rules, full), full)
    fd = an.apply_filters(data, f_dept)
    ot_dept = an.overtime_summary(an.overtime_frame(fd, rules, v_dept), v_dept)
    assert ot_dept["total_hours"] < ot_full["total_hours"]
    # exceptions respond
    import sys
    sys.path.insert(0, ".")
    import ui_state as _s
    exc = services.load_exceptions(loaded)
    assert set(_s.filter_exceptions(exc, {"departments": ["Operations"]}, data).department) <= {"Operations"}
    assert len(_s.filter_exceptions(exc, {"employees": ["E1030"]}, data)) == 1
    # an impossible filter yields empty (not stale) results and a placeholder chart, never fabricated values
    none = an.payroll_view(an.apply_filters(data, {"departments": ["Nonexistent"]}), rules)
    assert len(none) == 0 and len(charts.monthly_cost_chart(none).data) == 0


def test_8b_budget_vs_actual_only_uses_budgets_the_user_supplied(loaded):
    data = services.load_data(loaded)
    view = an.payroll_view(data, services.get_rules(loaded))
    assert len(an.budget_vs_actual(view, {})) == 0
    b = an.budget_vs_actual(view, {"Finance": 1_000_000})
    assert set(b.department) == {"Finance"} and (b.budget == 1_000_000).all()


def test_8c_kpis_are_none_when_data_is_missing():
    k = an.headline_kpis(an.empty_data(), an.payroll_view(an.empty_data(), services.config.default_rules()), None)
    assert all(v is None for v in k.values())


def test_8d_variance_bridge_always_reconciles(loaded):
    data = services.load_data(loaded)
    view = an.payroll_view(data, services.get_rules(loaded))
    for a, b in (("2025-04", "2025-05"), ("2025-06", "2025-07"), ("2025-08", "2025-09")):
        br = an.variance_bridge(view, a, b)
        assert br.iloc[0].amount + br.iloc[1:-1].amount.sum() == pytest.approx(br.iloc[-1].amount)


# ============================================================ 9. invalid data -> understandable errors
@pytest.mark.parametrize("name,content,needle", [
    ("macros.xlsm", b"PK\x03\x04", "macro"),
    ("notes.txt", b"hello", "Unsupported file type"),
    ("empty.csv", b"", "empty"),
    ("fake.xlsx", b"this is not a zip", "not a valid Excel workbook"),
    ("fake.xls", b"plain text", "not a valid legacy Excel"),
    ("bin.csv", b"\x00\x01\x02" * 100, "binary"),
    ("noext", b"abc", "Unsupported file type"),
])
def test_9_invalid_files_give_clear_errors(name, content, needle):
    with pytest.raises(ingest.FileValidationError, match=f"(?i){needle}"):
        ingest.read_workbook(name, content)


def test_9b_xlsx_with_vba_project_is_rejected():
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", "<x/>")
        z.writestr("xl/vbaProject.bin", b"x")
    with pytest.raises(ingest.FileValidationError, match="VBA macro"):
        ingest.read_workbook("a.xlsx", b.getvalue())


def test_9c_corrupt_xlsx_and_oversize(monkeypatch):
    with pytest.raises(ingest.FileValidationError, match="corrupted"):
        ingest.read_workbook("a.xlsx", b"PK\x03\x04garbagegarbage")
    monkeypatch.setattr(ingest.config, "MAX_UPLOAD_MB", 0)
    with pytest.raises(ingest.FileValidationError, match="larger than"):
        ingest.read_workbook("a.csv", b"a,b\n1,2\n")


def test_9d_missing_required_mapping_is_explained(engine, admin):
    csv = b"Name,Notes\nA,x\n"
    with pytest.raises(ingest.FileValidationError, match="Required field 'Employee ID' is not mapped"):
        services.import_bytes(engine, admin, "employee_master", "x.csv", csv)
    with pytest.raises(ingest.FileValidationError, match="mapped to more than one field"):
        df = ingest.apply_header(pd.DataFrame([["id", "dept"], ["1", "A"]]), 0)
        ingest.apply_mapping(df, "employee_master", {"employee_id": "id", "department": "id"}, "x")


def test_9e_bad_values_are_kept_visible_not_silently_dropped(engine, admin):
    csv = b"Emp Code,Dept,Date of Joining,Basic\nE1,Ops,31/02/2024,abc\nE2,Ops,01/04/2024,25000\n"
    out = services.import_bytes(engine, admin, "employee_master", "e.csv", csv)
    assert out["rows"] == 2 and out["issues"] == 1
    iss = pd.read_sql("SELECT * FROM import_issues", engine)
    assert iss.iloc[0].raw_value == "31/02/2024" and "not a valid date" in iss.iloc[0].message
    assert services.load_dataset(engine, "employee_master").employee_id.tolist() == ["E1", "E2"]
    csv2 = b'Emp Code,Month,Basic,Gross Salary\nE1,Apr-2025,10000,abc\nE2,Apr-2025,10000,"\xe2\x82\xb9 15,000"\n'
    out = services.import_bytes(engine, admin, "payroll_register", "p.csv", csv2)
    assert out["issues"] == 2 and out["suggestions"] == 1
    pend = cleaning.pending_suggestions(engine)
    assert pend.iloc[0].suggested == "15000" and pend.iloc[0].original == "₹ 15,000"


def test_9f_audit_on_empty_system_reports_skips_not_crashes(engine, admin):
    r = services.run_audit(engine, admin)
    assert r["total"] == 0 and len(r["skipped"]) == 13 and "not loaded" in next(iter(r["skipped"].values()))


# ============================================================ security & controls
def test_s1_pan_and_bank_numbers_are_never_stored_in_plaintext(loaded, datadir):
    frames = sample_data.generate(dirty=False)
    pans = [p for p in frames["employee_master"]["PAN No"].dropna() if p]
    banks = frames["employee_master"]["Bank Account No"].astype(str).tolist()
    loaded.dispose()
    raw = b"".join(p.read_bytes() for p in datadir.glob("payroll_audit.db*"))
    assert raw and not any(p.encode() in raw for p in pans[:20])
    assert not any(b.encode() in raw for b in banks[:20])
    m = services.load_dataset(loaded, "employee_master")
    assert m.pan_masked.str.startswith("*").all() and m.pan_masked.str.len().eq(10).all()
    assert "pan" not in m.columns and "bank_account" not in m.columns


def test_s2_passwords_are_hashed_salted_and_policy_enforced():
    h1, h2 = security.hash_password("Str0ngPassword!"), security.hash_password("Str0ngPassword!")
    assert h1 != h2 and h1.startswith("scrypt$") and "Str0ngPassword" not in h1
    assert security.verify_password("Str0ngPassword!", h1) and not security.verify_password("wrong", h1)
    assert security.password_problems("short") and not security.password_problems("LongEnough1")


def test_s3_login_lockout_and_audit(engine):
    for _ in range(5):
        user, msg = services.authenticate(engine, "admin", "bad-password")
        assert user is None and msg == "Invalid username or password."
    user, msg = services.authenticate(engine, "admin", "bad-password")
    assert user is None and "locked" in msg


def test_s4_role_based_access(engine, admin):
    hr = {"username": "hr", "role": "HR"}
    fin = {"username": "finance", "role": "Finance"}
    aud = {"username": "auditor", "role": "Auditor"}
    f = sample_data.generate(dirty=False)
    csv = f["payroll_register"].head(3).to_csv(index=False).encode()
    with pytest.raises(services.PermissionDenied):
        services.import_bytes(engine, hr, "payroll_register", "p.csv", csv)       # HR cannot upload payroll
    services.import_bytes(engine, fin, "payroll_register", "p.csv", csv)          # Finance can
    with pytest.raises(services.PermissionDenied):
        services.import_bytes(engine, fin, "employee_master", "m.csv", f["employee_master"].head(3).to_csv(index=False).encode())
    with pytest.raises(services.PermissionDenied):
        services.run_audit(engine, hr)
    with pytest.raises(services.PermissionDenied):
        services.save_rules(engine, aud, services.get_rules(engine))
    with pytest.raises(services.PermissionDenied):
        services.reset_all_data(engine, fin)
    with pytest.raises(services.PermissionDenied):
        cleaning.apply_edit(engine, aud, "payroll_register", 0, "basic", "1")
    assert not security.can("Finance", "view_names") and security.can("HR", "view_names")


def test_s5_audit_trail_is_append_only_and_tamper_evident(loaded, admin):
    ok, n, bad = db.verify_audit_chain(loaded)
    assert ok and n > 5 and bad is None
    with pytest.raises(Exception, match="append-only"):
        with loaded.begin() as con:
            con.exec_driver_sql("UPDATE audit_trail SET action='x' WHERE id=1")
    with pytest.raises(Exception, match="append-only"):
        with loaded.begin() as con:
            con.exec_driver_sql("DELETE FROM audit_trail")
    db.log_transform(loaded, "admin", "employee_master", 0, "E1", "department", "a", "b", "manual_edit", "t")
    with pytest.raises(Exception, match="append-only"):
        with loaded.begin() as con:
            con.exec_driver_sql("DELETE FROM transform_log")
    with pytest.raises(Exception, match="append-only"):
        with loaded.begin() as con:
            con.exec_driver_sql("UPDATE exception_events SET note='x'")
    # a determined attacker with file access who drops the trigger is still detected by the hash chain
    path = loaded.url.database
    con = sqlite3.connect(path)
    con.execute("DROP TRIGGER audit_trail_no_update")
    con.execute("UPDATE audit_trail SET details='{\"tampered\": true}' WHERE id=3")
    con.commit()
    con.close()
    ok, n, bad = db.verify_audit_chain(loaded)
    assert not ok and bad == 3


def test_s6_exception_workflow_records_every_change(loaded, admin):
    aud = {"username": "auditor", "role": "Auditor"}
    key = services.load_exceptions(loaded).iloc[0].exception_key
    ch = services.update_exception(loaded, aud, key, status="Verified", owner="finance", note="Bank advice obtained",
                                   corrective_action="Recover from October salary", recovered_amount=2500)
    assert set(ch) == {"status", "owner", "corrective_action", "recovered_amount", "note"}
    ev = services.exception_events(loaded, key)
    assert {"detected", "status", "owner", "corrective_action", "recovery", "note"} <= set(ev.event_type)
    assert (ev.username.iloc[1:] == "auditor").all() and ev.ts.notna().all()
    with pytest.raises(ValueError):
        services.update_exception(loaded, aud, key, status="Closed")
    with pytest.raises(ValueError):
        services.update_exception(loaded, aud, key, recovered_amount=-1)
    with pytest.raises(services.PermissionDenied):
        services.update_exception(loaded, {"username": "hr", "role": "HR"}, key, status="Resolved")
    assert services.exception_summary(services.load_exceptions(loaded))["recovered"] == 2500


def test_s7_ai_requires_authorisation_and_sends_no_identifiers(loaded, monkeypatch):
    import pais_ai as ai
    exc = services.load_exceptions(loaded)
    with pytest.raises(PermissionError, match="explicit authorisation"):
        ai.generate("summary", exc, {}, authorized=False)
    payload = ai.preview_payload(exc, {"latest_gross": 123.0})
    frames = sample_data.generate(dirty=False)
    names = frames["employee_master"]["Employee Name"].unique()
    assert not any(n in payload for n in names)
    assert "E1030" not in payload and "EMP-" in payload
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert ai.available()[0] is False
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        ai.generate("summary", exc, {}, authorized=True)


def test_s8_statistical_anomalies_are_ranked_not_removed(loaded):
    data = services.load_data(loaded)
    view = an.payroll_view(data, services.get_rules(loaded))
    a = anomaly.payroll_anomalies(view)
    assert 0 < len(a) < 25 and {"E1030", "E1031"} & set(a.employee_id)
    assert len(view) == len(data["payroll_register"])        # nothing was dropped


def test_s9_overtime_and_ctc_analytics_values(loaded):
    data = services.load_data(loaded)
    rules = services.get_rules(loaded)
    view = an.payroll_view(data, rules)
    fr = an.overtime_frame(data, rules, view)
    s = an.overtime_summary(fr, view)
    assert s["total_hours"] == pytest.approx(data["overtime"]["ot_hours"].sum())
    assert s["pct_of_payroll"] == pytest.approx(100 * s["total_cost"] / view["gross_pay"].sum())
    bd = an.flag_high_overtime_departments(an.overtime_by_department(fr, view), s, rules)
    assert bd.set_index("department").loc["Production", "high_overtime"]
    ct = an.ctc_table(data, rules)
    assert (ct["ctc_gap"].abs() < 1).all()                    # sample CTCs equal their components
    assert ct.loc[ct.employee_id == "E1001", "compa_ratio"].iloc[0] == pytest.approx(
        ct.loc[ct.employee_id == "E1001", "annual_ctc"].iloc[0] / ct.loc[ct.employee_id == "E1001", "band_mid"].iloc[0])
    assert set(ct.band_position) <= {"Below band", "Within band", "Above band", "No band"}
    bva = an.ctc_budget_vs_actual(view)
    assert len(bva) > 0 and bva.budget_ctc.notna().all()
