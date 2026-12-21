"""One or more unit tests for every audit rule, each with a positive case, a negative case and a check of the financial arithmetic."""
import pandas as pd
import pytest

import tests_helpers as h
import pais_audit_engine as ae
import pais_statutory as statutory


def run(rid, data, **rules):
    return ae.run_rule(rid, data, h.rules(**rules))


# ---------------------------------------------------------------- 1 attendance reconciliation
def test_attendance_over_payment_detected_with_traceable_amount():
    d = h.bundle([h.emp()], [h.pay(paid=31)], [h.att(lop=5)])
    r = run("attendance_recon", d)
    assert len(r) == 1
    x = r.iloc[0]
    per_day = 35000 / 31
    assert x.impact_type == "leakage" and x.employee_id == "E1" and x.department == "Finance" and x.period == "2025-07"
    assert x.financial_impact == pytest.approx(round(per_day * 5, 2), abs=0.01)
    assert "5" in x.calculation and "1,129.03" in x.calculation
    for col in ("rule_name", "severity", "explanation", "recommended_action"):
        assert x[col]


def test_attendance_matching_has_no_exception():
    d = h.bundle([h.emp()], [h.pay(paid=26)], [h.att(lop=5)])
    assert len(run("attendance_recon", d)) == 0


def test_attendance_short_payment_is_underpayment_not_leakage():
    d = h.bundle([h.emp()], [h.pay(paid=20)], [h.att(lop=5)])
    r = run("attendance_recon", d)
    assert list(r.impact_type) == ["underpayment"] and r.iloc[0].severity == "Low"


def test_attendance_missing_row_flagged_only_when_register_covers_period():
    d = h.bundle([h.emp("E1"), h.emp("E2")], [h.pay("E1"), h.pay("E2")], [h.att("E1")])
    r = run("attendance_recon", d)
    assert list(r.employee_id) == ["E2"]


def test_attendance_skips_without_data():
    with pytest.raises(ae.Skip):
        run("attendance_recon", h.bundle([h.emp()], [h.pay()]))


# ---------------------------------------------------------------- 2 active / exited verification
def test_salary_before_joining_flagged():
    d = h.bundle([h.emp(join="2025-08-10")], [h.pay(period="2025-07")])
    r = run("employee_status", d)
    assert len(r) == 1 and "joined on 10-Aug-2025" in r.iloc[0].explanation and r.iloc[0].financial_impact == 35000


def test_exited_status_without_exit_date_still_paid_flagged():
    d = h.bundle([h.emp(status="Resigned")], [h.pay()])
    r = run("employee_status", d)
    assert len(r) == 1 and r.iloc[0].impact_type == "exposure"


def test_active_employee_missing_from_payroll_flagged_as_info():
    d = h.bundle([h.emp("E1"), h.emp("E2")], [h.pay("E1", "2025-06"), h.pay("E1", "2025-07"), h.pay("E2", "2025-06")])
    r = run("employee_status", d)
    assert list(r.employee_id) == ["E2"] and r.iloc[0].impact_type == "info" and r.iloc[0].period == "2025-07"


def test_midmonth_joiner_and_clean_exit_not_flagged():
    d = h.bundle([h.emp("E1", join="2025-07-16"), h.emp("E2", exit="2025-06-30", status="Resigned")],
                 [h.pay("E1", paid=16), h.pay("E2", "2025-06")])
    assert len(run("employee_status", d)) == 0


# ---------------------------------------------------------------- 3 salary after last working date
def test_salary_paid_for_period_after_exit_is_critical():
    d = h.bundle([h.emp(exit="2025-06-30", status="Resigned")], [h.pay(period="2025-07")])
    r = run("salary_after_exit", d)
    assert len(r) == 1 and r.iloc[0].severity == "Critical" and r.iloc[0].financial_impact == 35000


def test_partial_month_after_exit_pays_only_excess_days():
    d = h.bundle([h.emp(exit="2025-07-15", status="Resigned")], [h.pay(period="2025-07", paid=31)])
    r = run("salary_after_exit", d)
    assert len(r) == 1
    assert r.iloc[0].financial_impact == pytest.approx(round(35000 / 31 * 16, 2), abs=0.01)


def test_exit_month_paid_correctly_not_flagged():
    d = h.bundle([h.emp(exit="2025-07-15", status="Resigned")], [h.pay(period="2025-07", paid=15)])
    assert len(run("salary_after_exit", d)) == 0


# ---------------------------------------------------------------- 4 duplicate salary payments
def test_duplicate_payroll_line_flagged_once_with_gross_impact():
    p = h.pay()
    d = h.bundle([h.emp()], [p, dict(p)])
    r = run("duplicate_salary", d)
    assert len(r) == 1 and r.iloc[0].financial_impact == 35000 and r.iloc[0].impact_type == "leakage"


def test_no_duplicate_when_single_line():
    assert len(run("duplicate_salary", h.bundle([h.emp()], [h.pay(), h.pay(period="2025-08")]))) == 0


def test_reused_payment_reference_flagged():
    d = h.bundle([h.emp("E1"), h.emp("E2")], [h.pay("E1", payment_ref="UTR1"), h.pay("E2", payment_ref="UTR1")])
    r = run("duplicate_salary", d)
    assert len(r) == 1 and "UTR1" in r.iloc[0].explanation


# ---------------------------------------------------------------- 5 duplicate identifiers
def test_duplicate_employee_id_in_master():
    d = h.bundle([h.emp("E1"), h.emp("E1", name="Other")], [h.pay()])
    r = run("duplicate_identifiers", d)
    assert len(r) == 1 and "2 times" in r.iloc[0].explanation


def test_shared_pan_and_bank_flagged_for_second_employee():
    d = h.bundle([h.emp("E1", pan="ABCDE1234F", bank="123456789012"), h.emp("E2", pan="ABCDE1234F", bank="123456789012"), h.emp("E3", pan="ZZZZZ9999Z", bank="999999999999")],
                 [h.pay("E1"), h.pay("E2"), h.pay("E3")])
    r = run("duplicate_identifiers", d)
    assert sorted(r.explanation.str.extract(r"same (PAN|bank account)")[0]) == ["PAN", "bank account"]
    assert set(r.employee_id) == {"E2"}


def test_unique_identifiers_clean():
    d = h.bundle([h.emp("E1", pan="ABCDE1234F"), h.emp("E2", pan="ABCDE1235F")], [h.pay("E1"), h.pay("E2")])
    assert len(run("duplicate_identifiers", d)) == 0


# ---------------------------------------------------------------- 6 unapproved bonus
@pytest.mark.parametrize("status,by,expected", [("Pending", "CFO", 10000), ("Rejected", "CFO", 10000), ("Approved", None, 10000), ("Approved", "CFO", 0), ("Not Approved", "CFO", 10000)])
def test_bonus_approval_matrix(status, by, expected):
    # a second, fully approved row makes the approver column "populated", so a blank approver on E1 is meaningful
    d = h.bundle([h.emp("E1"), h.emp("E2")], [h.pay("E1", bonus=10000)], bonuses=[h.bonus("E1", status=status, by=by), h.bonus("E2", amount=500)])
    r = run("unapproved_bonus", d)
    assert (r.financial_impact.sum() if len(r) else 0) == expected


def test_bonus_without_register_entry_and_partial_approval():
    d = h.bundle([h.emp("E1"), h.emp("E2")], [h.pay("E1", bonus=10000), h.pay("E2", bonus=10000)], bonuses=[h.bonus("E2", amount=6000)])
    r = run("unapproved_bonus", d).set_index("employee_id")
    assert r.loc["E1", "financial_impact"] == 10000 and "no entry" in r.loc["E1", "explanation"]
    assert r.loc["E2", "financial_impact"] == 4000 and "approved amount is only" in r.loc["E2", "explanation"]


# ---------------------------------------------------------------- 7 salary variation
def test_increase_above_threshold_flagged_below_ignored():
    d = h.bundle([h.emp()], [h.pay(period="2025-06"), h.pay(period="2025-07", basic=28000), h.pay(period="2025-08", basic=28000 * 1.1)], structs=[h.struct()])
    r = run("salary_variation", d)
    assert list(r.period) == ["2025-07"]
    assert r.iloc[0].financial_impact == pytest.approx(8000)


def test_threshold_is_configurable():
    d = h.bundle([h.emp()], [h.pay(period="2025-06"), h.pay(period="2025-07", basic=22000)], structs=[h.struct()])
    assert len(run("salary_variation", d, salary_variation_pct=20)) == 0
    assert len(run("salary_variation", d, salary_variation_pct=5)) == 1


def test_proration_does_not_trigger_variation():
    d = h.bundle([h.emp()], [h.pay(period="2025-06", paid=30), h.pay(period="2025-07", paid=15, basic=10000 * 31 / 30 * 0 + 20000 * 15 / 31, hra=10000 * 15 / 31, allow=5000 * 15 / 31)], structs=[h.struct()])
    assert len(run("salary_variation", d)) == 0


def test_documented_revision_suppresses_variation():
    d = h.bundle([h.emp()], [h.pay(period="2025-06"), h.pay(period="2025-07", basic=28000)],
                 structs=[h.struct(eff="2025-01-01"), h.struct(basic=28000, eff="2025-07-01")])
    assert len(run("salary_variation", d)) == 0


def test_decrease_flagged_as_underpayment_and_switchable():
    d = h.bundle([h.emp()], [h.pay(period="2025-06"), h.pay(period="2025-07", basic=10000)], structs=[h.struct()])
    assert list(run("salary_variation", d).impact_type) == ["underpayment"]
    assert len(run("salary_variation", d, flag_salary_decreases=False)) == 0


# ---------------------------------------------------------------- 8 overtime limit
def test_overtime_over_limit_exposure_uses_excess_hours():
    d = h.bundle([h.emp()], [h.pay(ot=0)], ots=[h.ot(hours=60)], structs=[h.struct()])
    r = run("overtime_limit", d)
    assert len(r) == 1 and r.iloc[0].impact_type == "exposure"
    rate = 20000 / (31 * 8) * 2
    assert r.iloc[0].financial_impact == pytest.approx(round(10 * rate, 2), abs=0.01)


def test_overtime_within_limit_and_supported_pay_clean():
    rate = 20000 / (31 * 8) * 2
    d = h.bundle([h.emp()], [h.pay(ot=round(10 * rate))], ots=[h.ot(hours=10)])
    assert len(run("overtime_limit", d)) == 0


def test_unsupported_overtime_pay_is_leakage():
    d = h.bundle([h.emp()], [h.pay(ot=12000)], ots=[h.ot("E9", hours=1)])
    r = run("overtime_limit", d)
    assert len(r) == 1 and r.iloc[0].impact_type == "leakage" and r.iloc[0].financial_impact == 12000


def test_overtime_limit_configurable():
    d = h.bundle([h.emp()], [h.pay()], ots=[h.ot(hours=30)])
    assert len(run("overtime_limit", d, overtime_monthly_limit_hours=50)) == 0
    assert len(run("overtime_limit", d, overtime_monthly_limit_hours=20)) == 1


# ---------------------------------------------------------------- 9 paid days
def test_paid_days_above_calendar_days():
    r = run("paid_days", h.bundle([h.emp()], [h.pay(paid=32)]))
    assert len(r) == 1 and r.iloc[0].financial_impact == pytest.approx(round(35000 / 32, 2), abs=0.01)


def test_negative_and_fractional_paid_days():
    r = run("paid_days", h.bundle([h.emp()], [h.pay(paid=-1), h.pay(period="2025-08", paid=20.3)]))
    assert len(r) == 2


def test_valid_paid_days_clean():
    assert len(run("paid_days", h.bundle([h.emp()], [h.pay(paid=31), h.pay(period="2025-08", paid=20.5)]))) == 0


# ---------------------------------------------------------------- 10 CTC reconciliation
def test_payroll_cost_above_ctc_flagged():
    d = h.bundle([h.emp()], [h.pay(allow=10000)], structs=[h.struct()])
    r = run("ctc_recon", d)
    assert len(r) == 1 and r.iloc[0].financial_impact == pytest.approx(5000, abs=0.5)


def test_payroll_within_ctc_clean():
    assert len(run("ctc_recon", h.bundle([h.emp()], [h.pay()], structs=[h.struct()]))) == 0


def test_ctc_not_equal_to_components_flagged():
    d = h.bundle([h.emp()], [h.pay()], structs=[h.struct(annual=600000)])
    r = run("ctc_recon", d)
    assert any("components" in e for e in r.explanation)


# ---------------------------------------------------------------- 11 salary structure mismatch
def test_structure_mismatch_amount_and_components():
    r = run("structure_mismatch", h.bundle([h.emp()], [h.pay(allow=8000)], structs=[h.struct()]))
    assert len(r) == 1 and r.iloc[0].financial_impact == 3000 and "allowances paid 8,000 vs structure 5,000" in r.iloc[0].explanation


def test_structure_prorated_for_paid_days_is_clean():
    f = 20 / 31
    d = h.bundle([h.emp()], [h.pay(paid=20, basic=round(20000 * f), hra=round(10000 * f), allow=round(5000 * f))], structs=[h.struct()])
    assert len(run("structure_mismatch", d)) == 0


def test_underpaid_structure_is_underpayment():
    r = run("structure_mismatch", h.bundle([h.emp()], [h.pay(allow=1000)], structs=[h.struct()]))
    assert list(r.impact_type) == ["underpayment"]


# ---------------------------------------------------------------- 12 missing employee
def test_payroll_without_master_record_is_critical_and_sums_all_lines():
    d = h.bundle([h.emp("E1")], [h.pay("E1"), h.pay("E9", "2025-06"), h.pay("E9", "2025-07")])
    r = run("missing_employee", d)
    assert len(r) == 1 and r.iloc[0].employee_id == "E9" and r.iloc[0].severity == "Critical" and r.iloc[0].financial_impact == 70000


def test_other_datasets_missing_master_flagged_as_info():
    d = h.bundle([h.emp("E1")], [h.pay("E1")], atts=[h.att("E7")], bonuses=[h.bonus("E8")])
    r = run("missing_employee", d)
    assert set(r.employee_id) == {"E7", "E8"} and set(r.impact_type) == {"info"}


def test_all_ids_present_is_clean():
    assert len(run("missing_employee", h.bundle([h.emp("E1")], [h.pay("E1")]))) == 0


# ---------------------------------------------------------------- 13 statutory (PF / ESI)
def test_pf_not_deducted_flagged():
    r = run("statutory_mismatch", h.bundle([h.emp()], [h.pay(pf=0)]))
    assert len(r) == 1 and r.iloc[0].financial_impact == 1800


def test_correct_pf_clean_and_ceiling_applied():
    assert len(run("statutory_mismatch", h.bundle([h.emp()], [h.pay(basic=40000, pf=1800, erpf=1800)]))) == 0
    assert len(run("statutory_mismatch", h.bundle([h.emp()], [h.pay(basic=40000, pf=4800, erpf=4800)]))) == 1
    assert len(run("statutory_mismatch", h.bundle([h.emp()], [h.pay(basic=40000, pf=4800, erpf=4800)]), pf_apply_ceiling=False)) == 0


def test_esi_below_ceiling_expected():
    gross = 18000
    r = run("statutory_mismatch", h.bundle([h.emp()], [h.pay(basic=9000, hra=4500, allow=4500, pf=1080, erpf=1080, esi=0, eresi=0)]))
    assert len(r) == 1 and "ESI" in r.iloc[0].explanation
    ok = h.pay(basic=9000, hra=4500, allow=4500, pf=1080, erpf=1080, esi=float(statutory.expected_esi_employee([gross], h.rules())[0]),
               eresi=float(statutory.expected_esi_employer([gross], h.rules())[0]))
    assert len(run("statutory_mismatch", h.bundle([h.emp()], [ok]))) == 0


# ---------------------------------------------------------------- engine level
def test_every_exception_has_all_required_fields_and_unique_key():
    d = h.bundle([h.emp()], [h.pay(paid=32, pf=0, bonus=5000)], atts=[h.att(lop=5)], structs=[h.struct()], bonuses=[h.bonus(status="Pending")])
    res = ae.run_all(d, h.rules())
    e = res.exceptions
    assert len(e) >= 3
    for c in ("employee_id", "department", "period", "rule_name", "severity", "financial_impact", "explanation", "recommended_action", "calculation"):
        assert e[c].notna().all() and (e[c].astype(str).str.len() > 0).all()
    assert e["exception_key"].is_unique
    assert set(e.severity) <= set(ae.SEVS)


def test_severity_escalates_with_financial_impact():
    base = h.bundle([h.emp()], [h.pay(bonus=30000)], bonuses=[h.bonus("E2", amount=1)])
    assert run("unapproved_bonus", base).iloc[0].severity == "High"
    big = h.bundle([h.emp()], [h.pay(bonus=150000)], bonuses=[h.bonus("E2")])
    assert run("unapproved_bonus", big).iloc[0].severity == "Critical"


def test_bonus_rule_is_skipped_not_guessed_when_no_register_loaded():
    with pytest.raises(ae.Skip):
        run("unapproved_bonus", h.bundle([h.emp()], [h.pay(bonus=30000)]))


def test_rules_can_be_disabled_and_missing_data_is_reported_not_hidden():
    d = h.bundle([h.emp()], [h.pay(paid=32)])
    res = ae.run_all(d, h.rules(enabled={"paid_days": False}))
    assert "paid_days" not in res.ran and res.skipped["paid_days"] == "Disabled in settings."
    assert "attendance" in res.skipped["attendance_recon"]


def test_dedup_impact_prevents_double_counting():
    d = h.bundle([h.emp()], [h.pay(paid=32)], atts=[h.att(lop=5)])
    e = ae.run_all(d, h.rules()).exceptions
    dd = ae.dedup_impact(e)
    assert dd["financial_impact"].sum() <= e[e.impact_type.isin(["leakage", "exposure", "underpayment"])]["financial_impact"].sum()
    assert not dd.duplicated(["employee_id", "period", "impact_type"]).any()
