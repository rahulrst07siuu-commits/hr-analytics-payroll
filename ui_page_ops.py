"""Audit Exception Center, Management Reports (incl. optional AI) and Settings / Audit Trail."""
from __future__ import annotations

import json

import pandas as pd
import streamlit as st

import pais_ai as ai
import pais_analytics as an
import pais_audit_engine as audit_engine
import pais_config as config
import pais_db as db
import pais_reports as reports
import pais_security as security
import pais_services as services
from pais_utils import fmt_inr
import ui_state as state
import ui_theme as theme

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ----------------------------------------------------------------------------------------
def exception_center(f: dict):
    theme.page_header("Audit Exception Center", "Run the audit, then review, assign, investigate and close exceptions")
    eng = state.engine()
    data = state.bundle()
    if sum(len(v) for v in data.values()) == 0:
        theme.empty_state("No data loaded.")
        return
    last = db.get_setting(eng, "last_audit_run")
    c1, c2 = st.columns([1, 3])
    if c1.button("Run payroll audit", type="primary", key="run_audit", disabled=not state.can("run_audit")):
        with st.spinner("Running audit rules on the full imported data…"):
            try:
                r = services.run_audit(eng, state.user(), data)
                st.success(f"Audit complete: {r['total']} exception(s) - {r['new']} new, {r['updated']} re-confirmed, {r['no_longer_detected']} no longer detected.")
            except Exception as e:
                st.error(f"Audit failed: {e}")
        st.rerun()
    if not state.can("run_audit"):
        c2.caption("Your role can review but not run the audit.")
    if last:
        c2.caption(f"Last run {last['ts']} UTC · {last['total']} exceptions · {len(last['ran'])} rules executed · {len(last['skipped'])} skipped. The audit always runs on all imported data; the sidebar filters narrow what is shown.")
        if last["skipped"]:
            with st.expander(f"{len(last['skipped'])} rule(s) not executed"):
                for rid, why in last["skipped"].items():
                    st.markdown(f"- **{audit_engine.RULE_NAMES.get(rid, rid)}** - {why}")
    exc_all = state.exceptions()
    if len(exc_all) == 0:
        theme.empty_state("No exceptions recorded yet.", "Click 'Run payroll audit'.")
        return
    exc = state.filter_exceptions(exc_all, f, data)
    s = services.exception_summary(exc)
    theme.kpi_row([("Active exceptions", f"{s['total']:,}"), ("Open", f"{s.get('open', 0):,}", "pending + verified", "amber"),
                   ("Critical / High", f"{s.get('by_severity', {}).get('Critical', 0)} / {s.get('by_severity', {}).get('High', 0)}", "", "red"),
                   ("Leakage", theme.money(s.get("leakage")), "", "red"), ("Exposure", theme.money(s.get("exposure")), "", "amber"),
                   ("Recovered", theme.money(s.get("recovered")), "", "green")])
    st.write("")
    a, b, c, d, e = st.columns(5)
    sev = a.multiselect("Severity", audit_engine.SEVS, key="ex_sev")
    sts = b.multiselect("Status", config.EXCEPTION_STATUSES, default=["Pending", "Verified"], key="ex_sts")
    rl = c.multiselect("Rule", sorted(exc["rule_name"].unique()), key="ex_rule")
    own = d.multiselect("Owner", sorted(exc["owner"].dropna().unique()), key="ex_own")
    show_inactive = e.checkbox("Include no-longer-detected", key="ex_inact")
    v = exc if show_inactive else exc[exc["active"]]
    if sev:
        v = v[v["severity"].isin(sev)]
    if sts:
        v = v[v["status"].isin(sts)]
    if rl:
        v = v[v["rule_name"].isin(rl)]
    if own:
        v = v[v["owner"].isin(own)]
    q = st.text_input("Search", key="ex_q", placeholder="employee, department, text…", label_visibility="collapsed")
    if q:
        v = v[v.astype(str).apply(lambda col: col.str.contains(q, case=False, na=False, regex=False)).any(axis=1)]
    cols = ["employee_id", "department", "period", "rule_name", "severity", "financial_impact", "impact_type", "status", "owner", "recovered_amount", "explanation"]
    st.caption(f"{len(v):,} exception(s) shown - click a row to investigate.")
    sel = st.dataframe(theme.sev_style(v[cols].reset_index(drop=True)), width="stretch", height=360, hide_index=True, on_select="rerun", selection_mode="single-row", key="ex_tbl",
                       column_config={"financial_impact": st.column_config.NumberColumn("Financial impact", format="%.2f"),
                                      "recovered_amount": st.column_config.NumberColumn("Recovered", format="%.2f")})
    rows = sel.selection.rows if sel and sel.selection else []
    if not rows:
        st.info("Select an exception above to review it.")
        return
    row = v.reset_index(drop=True).iloc[rows[0]]
    _detail(eng, row)


def _detail(eng, row):
    st.markdown("---")
    st.markdown(f"### {row['rule_name']} · {row['employee_id']} · {row['period']}")
    st.markdown(f'<span class="pais-pill pill-{row["severity"]}">{row["severity"]}</span> &nbsp; {row["impact_type"]} &nbsp; <b>{fmt_inr(row["financial_impact"])}</b>', unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**What was found**")
        st.write(row["explanation"])
        st.markdown("**Recommended corrective action**")
        st.write(row["recommended_action"])
        st.markdown("**How the amount was calculated**")
        st.code(row["calculation"], language=None)
        st.caption(f"Department {row['department']} · first detected {row['first_detected']} UTC · last confirmed {row['last_detected']} UTC" + ("" if row["active"] else " · NO LONGER DETECTED"))
    with c2:
        if not state.can("manage_exceptions"):
            st.info("Your role can view but not update exceptions.")
        else:
            users = services.list_users(eng)
            owners = [""] + users[users["active"] == 1]["username"].tolist()
            cur_owner = row["owner"] if row["owner"] in owners else ""
            with st.form(f"exf_{row['exception_key']}"):
                status = st.selectbox("Status", config.EXCEPTION_STATUSES, index=config.EXCEPTION_STATUSES.index(row["status"]))
                owner = st.selectbox("Owner", owners, index=owners.index(cur_owner))
                corr = st.text_area("Corrective action taken", value=row["corrective_action"] or "", height=70)
                rec = st.number_input("Amount recovered (₹)", min_value=0.0, value=float(row["recovered_amount"] or 0.0), step=100.0)
                note = st.text_area("Add investigation note", placeholder="Appended with timestamp and your username", height=70)
                save = st.form_submit_button("Save changes", type="primary")
            if save:
                try:
                    ch = services.update_exception(eng, state.user(), row["exception_key"], status=status, owner=owner, note=note, corrective_action=corr, recovered_amount=rec)
                    if ch:
                        st.toast("Saved: " + ", ".join(ch))
                        st.rerun()
                    else:
                        st.info("No changes to save.")
                except Exception as e:
                    st.error(str(e))
    n1, n2 = st.columns(2)
    n1.markdown("**Investigation notes**")
    n1.text(row["investigation_notes"] or "(none)")
    n2.markdown("**Timestamped history (immutable)**")
    n2.dataframe(services.exception_events(eng, row["exception_key"]), width="stretch", hide_index=True, height=200)


# ----------------------------------------------------------------------------------------
def reports_page(f: dict):
    theme.page_header("Management Reports", "Downloadable PDF and Excel reports built from the filtered data - no placeholder content")
    eng = state.engine()
    data = state.bundle()
    if not state.require_perm("generate_reports"):
        return
    if not an.has_data(data, "payroll_register"):
        theme.empty_state("Load a payroll register to generate reports.")
        return
    rules = state.rules()
    fd = state.filtered(data, f)
    view = state.view(f)
    exc = state.filter_exceptions(state.exceptions(), f, data)
    ftxt = state.active_filter_text(f)
    run = db.get_setting(eng, "last_audit_run")
    if len(exc) == 0:
        theme.note("The audit has not produced exceptions yet - PDF findings sections and the exception register will be empty. Run the audit first for complete reports.")
    ver = db.data_version(eng)
    fkey = json.dumps(f, sort_keys=True, default=str)
    ai_text = st.session_state.get("ai_text") if st.session_state.get("ai_include", False) else None
    st.markdown("##### AI-assisted commentary (optional)")
    _ai_panel(exc, an.headline_kpis(fd, view, exc if len(exc) else None))
    st.write("")
    budgets = services.get_budgets(eng)
    specs = [
        ("Payroll Audit Report (PDF)", "audit_pdf", "application/pdf", "payroll_audit_report.pdf", lambda: reports.audit_report_pdf(fd, rules, view, exc, run, ftxt, ai_text)),
        ("Executive Management Summary (PDF)", "exec_pdf", "application/pdf", "executive_management_summary.pdf", lambda: reports.executive_summary_pdf(fd, rules, view, exc, ftxt, budgets, ai_text)),
        ("Payroll Variance (Excel)", "var_xlsx", XLSX, "payroll_variance.xlsx", lambda: reports.payroll_variance_excel(fd, rules, view, ftxt)),
        ("Overtime Analysis (Excel)", "ot_xlsx", XLSX, "overtime_analysis.xlsx", lambda: reports.overtime_excel(fd, rules, view, f)),
        ("CTC Analysis (Excel)", "ctc_xlsx", XLSX, "ctc_analysis.xlsx", lambda: reports.ctc_excel(fd, rules, view, ftxt, budgets)),
        ("Employee Exception Register (Excel)", "exc_xlsx", XLSX, "employee_exception_register.xlsx", lambda: reports.exception_register_excel(exc, ftxt)),
        ("Data Quality Report (Excel)", "dq_xlsx", XLSX, "data_quality_report.xlsx", lambda: reports.data_quality_excel(eng, data)),
    ]
    st.markdown("##### Reports")
    for label, key, mime, fname, fn in specs:
        c1, c2, c3 = st.columns([3, 1, 1])
        c1.markdown(f"**{label}**")
        ck = (key, ver, fkey, bool(ai_text))
        if c2.button("Generate", key=f"gen_{key}"):
            with st.spinner(f"Building {label}…"):
                try:
                    st.session_state[f"rep_{key}"] = (ck, fn())
                except Exception as e:
                    st.session_state.pop(f"rep_{key}", None)
                    st.error(f"Could not build {label}: {e}")
        got = st.session_state.get(f"rep_{key}")
        if got and got[0] == ck:
            c3.download_button("Download", got[1], fname, mime, key=f"dl_{key}")
            if got[0] == ck:
                c1.caption(f"{len(got[1]) / 1024:,.0f} KB · reflects the current data and filters")
        elif got:
            c3.caption("Out of date - regenerate")
    st.caption("PDF charts need Chrome/Chromium installed (used by Plotly's Kaleido); without it the PDFs are still produced, with tables only.")


def _ai_panel(exc: pd.DataFrame, kpis: dict):
    ok, msg = ai.available()
    with st.expander("Gemini commentary - off by default", expanded=False):
        st.caption("AI only drafts commentary from de-identified, already-calculated figures. It cannot approve payments, edit records or conclude that anyone committed fraud. "
                   "All amounts come from deterministic Python.")
        if not state.can("use_ai"):
            st.info("Your role cannot use AI features.")
            return
        if not ok:
            st.info(msg)
        task = st.selectbox("Task", list(ai.TASKS), format_func=lambda k: {"summary": "Summarise audit findings", "commentary": "Management commentary", "controls": "Suggest control improvements",
                                                                         "observations": "Draft audit observations", "explain": "Explain detected anomalies"}[k], key="ai_task")
        if len(exc):
            with st.expander("Exactly what would be sent to Gemini"):
                st.code(ai.preview_payload(exc[exc["active"]], kpis), language="json")
        auth = st.checkbox("I authorise sending the de-identified data shown above to Google Gemini for this request", key="ai_auth")
        if st.button("Generate", key="ai_go", disabled=not (ok and auth and len(exc) > 0)):
            try:
                with st.spinner("Asking Gemini…"):
                    st.session_state["ai_text"] = ai.generate(task, exc[exc["active"]], kpis, authorized=auth)
                db.log_audit(state.engine(), state.user()["username"], state.user()["role"], "ai_request", task, {"rows_sent": int(min(len(exc), 25)), "authorised": True})
            except Exception as e:
                st.error(f"AI request failed: {e}")
        if st.session_state.get("ai_text"):
            st.markdown("**Draft (review before use)**")
            st.write(st.session_state["ai_text"])
            st.checkbox("Include this commentary in the PDF reports", key="ai_include")


# ----------------------------------------------------------------------------------------
def settings_page(f: dict):
    theme.page_header("Settings & Audit Trail", "Account, audit rules, budgets, users and the immutable activity log")
    eng = state.engine()
    admin = state.can("edit_settings")
    tabs = st.tabs(["My account", "Audit rules", "Budgets", "Users", "Audit trail", "Data & environment"])
    with tabs[0]:
        u = state.user()
        st.write(f"Signed in as **{u['username']}** · role **{u['role']}**")
        with st.form("pw"):
            old, new, new2 = st.text_input("Current password", type="password"), st.text_input("New password", type="password"), st.text_input("Repeat new password", type="password")
            if st.form_submit_button("Change password"):
                if new != new2:
                    st.error("The new passwords do not match.")
                else:
                    err = services.change_password(eng, u["username"], old, new)
                    if err:
                        st.error(err)
                    else:
                        st.success("Password changed.")
                        st.session_state["user"]["must_change_password"] = False
    with tabs[1]:
        _rules_tab(eng, admin)
    with tabs[2]:
        _budgets_tab(eng, admin)
    with tabs[3]:
        if not admin:
            st.info("Only Administrators manage users.")
        else:
            st.dataframe(services.list_users(eng), width="stretch", hide_index=True)
            with st.form("newuser"):
                c1, c2, c3 = st.columns(3)
                un, fn, role = c1.text_input("Username"), c2.text_input("Full name"), c3.selectbox("Role", config.ROLES)
                pw = st.text_input("Initial password", type="password", help="Min 10 characters with upper, lower case and a digit. The user must change it at first login.")
                create = st.form_submit_button("Create user")
            if create:
                err = services.create_user(eng, state.user(), un, role, fn, pw)
                if err:
                    st.error(err)
                else:
                    st.success("User created.")
                    st.rerun()
            c1, c2 = st.columns(2)
            target = c1.selectbox("Activate / deactivate", services.list_users(eng)["username"].tolist(), key="u_t")
            if c2.button("Toggle active state"):
                cur = bool(services.list_users(eng).set_index("username").loc[target, "active"])
                err = services.set_user_active(eng, state.user(), target, not cur)
                if err:
                    st.error(err)
                else:
                    st.rerun()
    with tabs[4]:
        if not state.require_perm("view_audit_trail"):
            pass
        else:
            ok, n, bad = db.verify_audit_chain(eng)
            (st.success if ok else st.error)(f"Hash chain {'verified' if ok else 'BROKEN at entry ' + str(bad)}: {n:,} entries checked. Entries cannot be updated or deleted (database triggers).")
            with eng.connect() as con:
                log = pd.read_sql_query("SELECT id, ts, username, role, action, entity, details FROM audit_trail ORDER BY id DESC LIMIT 2000", con)
            theme.table(log, "trail", 420)
            st.download_button("Download audit trail (Excel)", reports._write_book([("Audit trail", log, (), ())]), "audit_trail.xlsx", XLSX, key="dl_trail")
    with tabs[5]:
        st.write(f"Data folder: `{config.data_dir()}`")
        ok, msg = ai.available()
        st.write(f"Gemini: {msg}")
        st.write("Passwords: scrypt with per-user salt. PAN / bank numbers: stored masked + keyed hash only. Set `PAIS_SECRET_KEY` to control the hashing key.")
        st.markdown("##### Counts")
        st.json(services.dataset_counts(eng))
        if state.can("reset_data"):
            st.markdown("##### Danger zone")
            conf = st.text_input("Type RESET to delete all imported datasets, exceptions and cleaning records (users and audit trail are kept)", key="reset_conf")
            if st.button("Delete all imported data", disabled=conf != "RESET"):
                services.reset_all_data(eng, state.user())
                st.success("All imported data removed.")
                st.rerun()


def _rules_tab(eng, admin: bool):
    rules = state.rules()
    if not admin:
        st.info("Only Administrators can change rules; current values are shown read-only.")
    st.caption("Changes apply the next time the audit runs and to all analytics immediately.")
    groups = {
        "Attendance & paid days": [("attendance_tolerance_days", "Tolerance (days)", 0.0, 5.0, 0.5)],
        "Salary variation": [("salary_variation_pct", "Monthly variation threshold (%)", 1.0, 200.0, 1.0)],
        "Overtime": [("overtime_monthly_limit_hours", "Monthly overtime limit (hours)", 1.0, 300.0, 1.0), ("overtime_multiplier", "Overtime multiplier", 1.0, 4.0, 0.25),
                     ("standard_hours_per_day", "Standard hours per day", 4.0, 12.0, 0.5), ("high_overtime_ratio_vs_company", "High-overtime department ratio vs company", 1.0, 10.0, 0.1)],
        "CTC & structure": [("ctc_tolerance_pct", "CTC tolerance (%)", 0.0, 50.0, 0.5), ("structure_tolerance_pct", "Structure tolerance (%)", 0.0, 50.0, 0.5),
                            ("structure_tolerance_abs", "Structure tolerance (₹)", 0.0, 10000.0, 5.0)],
        "Statutory (confirm against current law)": [("pf_employee_rate", "PF employee rate (%)", 0.0, 30.0, 0.25), ("pf_employer_rate", "PF employer rate (%)", 0.0, 30.0, 0.25),
                                                    ("pf_wage_ceiling", "PF wage ceiling (₹)", 0.0, 1000000.0, 500.0), ("esi_wage_ceiling", "ESI wage ceiling (₹)", 0.0, 1000000.0, 500.0),
                                                    ("esi_employee_rate", "ESI employee rate (%)", 0.0, 10.0, 0.05), ("esi_employer_rate", "ESI employer rate (%)", 0.0, 10.0, 0.05),
                                                    ("gratuity_pct_of_basic", "Gratuity provision (% of basic)", 0.0, 10.0, 0.01), ("statutory_tolerance_amount", "Statutory tolerance (₹)", 0.0, 1000.0, 1.0)],
        "Severity escalation (₹ impact)": [("severity_high_impact", "Escalate to High at", 0.0, 10_000_000.0, 1000.0), ("severity_critical_impact", "Escalate to Critical at", 0.0, 100_000_000.0, 5000.0)],
    }
    new = dict(rules)
    new["enabled"] = dict(rules.get("enabled", {}))
    for g, items in groups.items():
        with st.expander(g, expanded=g.startswith("Salary") or g.startswith("Overtime")):
            cols = st.columns(2)
            for i, (k, lab, lo, hi, step) in enumerate(items):
                new[k] = cols[i % 2].number_input(lab, lo, hi, float(rules[k]), step, key=f"rule_{k}", disabled=not admin)
    new["pf_apply_ceiling"] = st.checkbox("Apply PF wage ceiling", rules["pf_apply_ceiling"], key="rule_pfc", disabled=not admin)
    new["flag_salary_decreases"] = st.checkbox("Flag salary decreases", rules["flag_salary_decreases"], key="rule_dec", disabled=not admin)
    new["dayfirst"] = st.checkbox("Read ambiguous dates as day-first (DD/MM/YYYY)", rules["dayfirst"], key="rule_df", disabled=not admin)
    st.markdown("**Rule switches**")
    cols = st.columns(2)
    for i, r in enumerate(audit_engine.RULE_CATALOG):
        new["enabled"][r["id"]] = cols[i % 2].checkbox(r["name"], rules["enabled"].get(r["id"], True), key=f"rule_en_{r['id']}", help=r["description"], disabled=not admin)
    if new["severity_critical_impact"] < new["severity_high_impact"]:
        st.error("The Critical threshold must not be below the High threshold.")
    elif admin and st.button("Save rules", type="primary", key="save_rules"):
        services.save_rules(eng, state.user(), new)
        st.success("Rules saved.")
        st.rerun()


def _budgets_tab(eng, admin: bool):
    data = state.bundle()
    depts = sorted(set(an.employee_dim(data)["department"].dropna())) if an.has_data(data, "employee_master") else []
    cur = services.get_budgets(eng)
    if not depts:
        theme.note("Load the employee master to define department budgets.")
        return
    st.caption("Monthly employer-cost budget per department (₹). Used for 'Budget versus actual'. Empty = no budget; nothing is assumed.")
    df = pd.DataFrame({"department": depts, "monthly_budget": [cur.get(d) for d in depts]})
    ed = st.data_editor(df, hide_index=True, width="stretch", disabled=["department"] if admin else True, key="bud_ed",
                        column_config={"monthly_budget": st.column_config.NumberColumn("Monthly budget (₹)", min_value=0.0, step=10000.0)})
    if admin and st.button("Save budgets", type="primary", key="bud_save"):
        services.save_budgets(eng, state.user(), dict(zip(ed["department"], ed["monthly_budget"])))
        st.success("Budgets saved.")
        st.rerun()
    if admin and st.session_state.get("sample_budget_hint", True) and an.has_data(data, "salary_structure"):
        if st.button("Fill budgets at 102% of structure CTC (illustrative)", key="bud_auto"):
            import pais_sample_data as sample_data
            services.save_budgets(eng, state.user(), sample_data.sample_budgets(data))
            st.rerun()
