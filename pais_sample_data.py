"""Entirely fictional Indian payroll data with deliberately injected audit test cases.

`generate()` returns company-style DataFrames (non-canonical headers such as "Emp Code" or
"Special Allowance") so the column-mapping engine is exercised exactly as with real files.
`INJECTED` lists every intentional exception so tests can assert it is detected - and that
every *other* employee produces no exception at all.
"""
from __future__ import annotations

import calendar
from pathlib import Path

import numpy as np
import pandas as pd

import pais_config as config
import pais_statutory as statutory

PERIODS = ["2025-04", "2025-05", "2025-06", "2025-07", "2025-08", "2025-09"]

# (rule_id, employee_id, period or None)
INJECTED = [
    ("duplicate_identifiers", "E1007", None),        # duplicate employee master record
    ("duplicate_salary", "E1012", "2025-07"),        # duplicate salary payment
    ("duplicate_identifiers", "E1033", None),        # bank account shared with E1020
    ("duplicate_identifiers", "E1034", None),        # PAN shared with E1021
    ("salary_after_exit", "E1015", "2025-07"),       # paid after last working date
    ("salary_after_exit", "E1015", "2025-08"),
    ("salary_after_exit", "E1018", "2025-07"),       # paid full month though LWD is 15-Jul
    ("attendance_recon", "E1025", "2025-08"),        # attendance mismatch (5 LOP days, paid 31)
    ("unapproved_bonus", "E1030", "2025-09"),        # no register entry
    ("unapproved_bonus", "E1031", "2025-09"),        # register status Pending
    ("overtime_limit", "E1046", "2025-08"),          # 96 OT hours
    ("overtime_limit", "E1047", "2025-09"),          # OT paid, no register entry
    ("salary_variation", "E1050", "2025-08"),        # +40% fixed pay
    ("missing_employee", "E9001", None),             # payroll without master record
    ("paid_days", "E1055", "2025-08"),               # 32 paid days in a 31-day month
    ("structure_mismatch", "E1058", "2025-09"),      # allowances +3,000 over structure
    ("statutory_mismatch", "E1060", "2025-08"),      # PF not deducted
]
INJECTED_EMPLOYEES = {e for _, e, _ in INJECTED}

# employees whose behaviour is legitimate but non-trivial (mid-month join / clean exit)
CLEAN_SPECIAL = {"E1052": "joined 16-Jun", "E1053": "joined 10-Jul", "E1038": "left 20-Aug", "E1029": "left 31-May"}

DEPT_BLOCKS = [
    ("Human Resources", "E1001", 6, ["G4", "G3", "G3", "G2", "G2", "G2"], ["Meera Kulkarni", "Sanjay Trivedi"]),
    ("Finance", "E1007", 8, ["G5", "G4", "G3", "G3", "G3", "G2", "G2", "G2"], ["Harsh Bhatt", "Divya Menon"]),
    ("Information Technology", "E1015", 10, ["G5", "G4", "G4", "G3", "G3", "G3", "G3", "G2", "G2", "G2"], ["Vikram Iyer", "Tanvi Rao"]),
    ("Sales", "E1025", 10, ["G4", "G3", "G3", "G3", "G2", "G2", "G2", "G2", "G1", "G1"], ["Nikhil Chauhan", "Kavya Pillai"]),
    ("Operations", "E1035", 8, ["G4", "G3", "G2", "G2", "G2", "G1", "G1", "G1"], ["Jignesh Parmar", "Komal Desai"]),
    ("Production", "E1043", 18, ["G4", "G3", "G3", "G2", "G2", "G2", "G2"] + ["G1"] * 11, ["Hitesh Solanki", "Bhavesh Shah"]),
]
BANDS = {"G1": (240000, 300000, 360000), "G2": (360000, 480000, 600000), "G3": (600000, 800000, 1000000),
         "G4": (1000000, 1400000, 1800000), "G5": (1800000, 2500000, 3200000)}
VAR_PCT = {"G1": 0.0, "G2": 0.05, "G3": 0.08, "G4": 0.10, "G5": 0.12}
TDS_PCT = {"G1": 0.0, "G2": 0.0, "G3": 0.05, "G4": 0.10, "G5": 0.15}
DESIG = {"G1": "Operator / Executive", "G2": "Senior Executive", "G3": "Assistant Manager", "G4": "Manager", "G5": "Senior Manager"}
FIRST = ["Aarav", "Vivaan", "Aditya", "Ishaan", "Kabir", "Rohan", "Arjun", "Dhruv", "Neha", "Priya", "Ananya", "Kavya", "Sneha",
         "Pooja", "Riya", "Meera", "Isha", "Divya", "Tanvi", "Nisha", "Rahul", "Amit", "Suresh", "Vikram", "Manoj", "Deepak",
         "Sanjay", "Nikhil", "Harsh", "Yash", "Jignesh", "Hitesh", "Mehul", "Bhavesh", "Kiran", "Anjali", "Shreya", "Komal"]
LAST = ["Sharma", "Patel", "Mehta", "Desai", "Shah", "Joshi", "Iyer", "Nair", "Reddy", "Gupta", "Verma", "Singh", "Kulkarni",
        "Bhatt", "Trivedi", "Chauhan", "Parmar", "Solanki", "Pillai", "Menon", "Rao", "Das", "Banerjee", "Kapoor", "Malhotra"]
LOCATIONS = ["Surat", "Ahmedabad", "Mumbai", "Pune", "Bengaluru"]

DIRTY_CASES = {
    "dept_variants": {"E1002": "Hr", "E1003": "H.R.", "E1004": "Human Resource"},
    "invalid_join_date": "E1005",           # '31/02/2023' - needs manual correction
    "missing_manager": "E1006",
    "salary_text": ("E1003", "basic"),      # '₹ 22,000'-style text in salary structure
    "payroll_text": ("E1010", "2025-07"),   # gross as '1,05,000'-style text
}


def _pan(rng, i):
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    return "".join(rng.choice(list(letters), 3)) + "P" + rng.choice(list(letters)) + f"{1000 + (i * 37) % 9000:04d}" + rng.choice(list(letters))


def _sundays(period: str) -> int:
    y, m = int(period[:4]), int(period[5:7])
    return sum(1 for d in range(1, calendar.monthrange(y, m)[1] + 1) if calendar.weekday(y, m, d) == 6)


def generate(dirty: bool = False, seed: int = 42) -> dict[str, pd.DataFrame]:
    rules = config.default_rules()
    rng = np.random.RandomState(seed)
    emps = []
    n = 0
    for dept, start, count, grades, managers in DEPT_BLOCKS:
        base = int(start[1:])
        for k in range(count):
            n += 1
            eid = f"E{base + k}"
            g = grades[k]
            name = f"{FIRST[(n * 7) % len(FIRST)]} {LAST[(n * 11) % len(LAST)]}"
            join = pd.Timestamp("2016-04-01") + pd.Timedelta(days=int(rng.randint(0, 3200)))
            lo, mid, hi = BANDS[g]
            ctc_target = rng.uniform(0.92 * lo, 1.04 * hi)
            gross = max(round(ctc_target * (1 - VAR_PCT[g]) / 12 / 1.115, -2), 12000)
            basic = round(0.40 * gross)
            hra = round(0.50 * basic)
            allow = gross - basic - hra
            erpf = float(statutory.expected_pf_employer(basic, rules))
            eresi = float(statutory.expected_esi_employer(np.array([gross]), rules)[0])
            grat = float(statutory.gratuity_provision(basic, rules))
            variable = round(VAR_PCT[g] * 12 * gross)
            annual = 12 * (gross + erpf + eresi + grat) + variable
            emps.append(dict(employee_id=eid, name=name, department=dept, grade=g, designation=DESIG[g], manager=managers[k % 2],
                             location=LOCATIONS[(n * 3) % 5], join=join, exit=pd.NaT, status="Active",
                             pan=_pan(rng, n), bank=str(int(rng.randint(10 ** 11, 10 ** 12 - 1))),
                             basic=basic, hra=hra, allow=allow, variable=variable, annual=annual))
    E = {e["employee_id"]: e for e in emps}
    # joiners / exits
    E["E1052"]["join"] = pd.Timestamp("2025-06-16")
    E["E1053"]["join"] = pd.Timestamp("2025-07-10")
    for eid, lwd in {"E1015": "2025-06-30", "E1018": "2025-07-15", "E1038": "2025-08-20", "E1029": "2025-05-31"}.items():
        E[eid]["exit"] = pd.Timestamp(lwd)
        E[eid]["status"] = "Resigned"
    # duplicate bank / PAN identifiers
    E["E1033"]["bank"] = E["E1020"]["bank"]
    E["E1034"]["pan"] = E["E1021"]["pan"]

    def comps(e, paid, cal, mult=1.0, allow_add=0.0):
        f = paid / cal
        b, h, a = round(e["basic"] * f * mult), round(e["hra"] * f * mult), round(e["allow"] * f * mult + allow_add)
        return b, h, a

    def ot_rate(e, cal):
        return e["basic"] / (cal * rules["standard_hours_per_day"]) * rules["overtime_multiplier"]

    pay_rows, att_rows, ot_rows, bonus_rows = [], [], [], []

    def build_pay(e, period, paid, cal, bonus=0.0, ot_hours=0.0, mult=1.0, allow_add=0.0, pf_zero=False, ot_pay=None, ref=None):
        b, h, a = comps(e, paid, cal, mult, allow_add)
        otp = round(ot_hours * ot_rate(e, cal)) if ot_pay is None else ot_pay
        gross = b + h + a + bonus + otp
        pf = 0.0 if pf_zero else float(statutory.expected_pf_employee(b, rules))
        esi = float(statutory.expected_esi_employee(np.array([gross]), rules)[0])
        pt = 200.0 if gross > 12000 else 0.0
        tds = float(round(TDS_PCT[e["grade"]] * gross))
        net = gross - pf - esi - pt - tds
        return dict(emp=e["employee_id"], period=period, paid=paid, basic=b, hra=h, allow=a, bonus=bonus, ot=otp, gross=gross,
                    pf=pf, esi=esi, pt=pt, tds=tds, net=net, erpf=float(statutory.expected_pf_employer(b, rules)),
                    eresi=float(statutory.expected_esi_employer(np.array([gross]), rules)[0]),
                    ref=ref or f"PAY-{period}-{e['employee_id']}", pdate=pd.Timestamp(f"{period}-{calendar.monthrange(int(period[:4]), int(period[5:]))[1]:02d}"),
                    bank=e["bank"])

    approved_bonus = {"E1026": 20000, "E1027": 25000, "E1028": 30000}
    unapproved_bonus = {"E1030": 50000, "E1031": 40000}
    ot_eligible = {"Production": (4, 30), "Operations": (0, 15)}

    for e in emps:
        eid = e["employee_id"]
        for period in PERIODS:
            cal = calendar.monthrange(int(period[:4]), int(period[5:]))[1]
            ps, pe = pd.Timestamp(f"{period}-01"), pd.Timestamp(f"{period}-{cal:02d}")
            if e["join"] > pe:
                continue
            if pd.notna(e["exit"]) and e["exit"] < ps:
                continue
            lop = 0
            if e["join"] > ps:
                lop += e["join"].day - 1
            if pd.notna(e["exit"]) and e["exit"] < pe:
                lop += cal - e["exit"].day
            if lop == 0 and eid not in INJECTED_EMPLOYEES and rng.rand() < 0.08:
                lop = int(rng.randint(1, 3))
            paid = cal - lop
            att_lop = lop
            bonus = 0.0
            ot_h = 0.0
            kw: dict = {}
            if e["department"] in ot_eligible and e["grade"] in ("G1", "G2", "G3") and rng.rand() < 0.6:
                lo_, hi_ = ot_eligible[e["department"]]
                ot_h = float(rng.randint(lo_, hi_ + 1))
            if period == "2025-09" and eid in approved_bonus:
                bonus = approved_bonus[eid]
            # ---- injected anomalies ----
            if eid == "E1025" and period == "2025-08":
                att_lop, paid = 5, cal
            if eid == "E1030" and period == "2025-09":
                bonus = unapproved_bonus[eid]
            if eid == "E1031" and period == "2025-09":
                bonus = unapproved_bonus[eid]
            if eid == "E1046" and period == "2025-08":
                ot_h = 96.0
            if eid == "E1047" and period == "2025-09":
                ot_h = 0.0
                kw["ot_pay"] = 12000.0
            if eid == "E1050" and period == "2025-08":
                kw["mult"] = 1.4
            if eid == "E1055" and period == "2025-08":
                paid = 32
            if eid == "E1058" and period == "2025-09":
                kw["allow_add"] = 3000.0
            if eid == "E1060" and period == "2025-08":
                kw["pf_zero"] = True
            if eid == "E1018" and period == "2025-07":
                paid = cal            # paid full month though LWD is 15-Jul
            pay_rows.append(build_pay(e, period, paid, cal, bonus=bonus, ot_hours=ot_h, **kw))
            if eid == "E1012" and period == "2025-07":
                pay_rows.append(dict(pay_rows[-1]))                      # exact duplicate line
            if eid != "E1015" or period < "2025-07":
                weekly = _sundays(period)
                leave = int(rng.rand() < 0.2) * int(rng.randint(1, 3))
                present = max(cal - att_lop - weekly - leave, 0)
                att_rows.append(dict(emp=eid, period=period, cal=cal, present=present, leave=leave, weekly=weekly, lop=att_lop))
            if ot_h > 0:
                ot_rows.append(dict(emp=eid, period=period, hours=ot_h, approved=ot_h, status="Approved"))
            if bonus > 0 and eid in approved_bonus:
                bonus_rows.append(dict(emp=eid, period=period, amount=bonus, status="Approved", by="Regional Sales Head",
                                       date=pd.Timestamp("2025-09-12")))
            if eid == "E1031" and period == "2025-09":
                bonus_rows.append(dict(emp=eid, period=period, amount=bonus, status="Pending", by=None, date=pd.NaT))
    # post-exit payments for E1015 (July and August, paid in full)
    e15 = E["E1015"]
    for period in ("2025-07", "2025-08"):
        cal = calendar.monthrange(2025, int(period[5:]))[1]
        pay_rows.append(build_pay(e15, period, cal, cal))
    # bonus register: a rejected request that was (correctly) not paid
    bonus_rows.append(dict(emp="E1034", period="2025-09", amount=15000, status="Rejected", by="Regional Sales Head", date=pd.Timestamp("2025-09-10")))
    # ghost employee without master record
    ghost = dict(employee_id="E9001", name="n/a", department="Operations", grade="G1", designation="", manager="", location="", join=pd.Timestamp("2025-01-01"),
                 exit=pd.NaT, status="Active", pan="", bank="555500001111", basic=18000, hra=9000, allow=18000, variable=0, annual=0)
    for period in ("2025-06", "2025-07", "2025-08", "2025-09"):
        cal = calendar.monthrange(2025, int(period[5:]))[1]
        ghost["grade"] = "G1"
        pay_rows.append(build_pay(ghost, period, cal, cal))
        att_rows.append(dict(emp="E9001", period=period, cal=cal, present=cal - _sundays(period), leave=0, weekly=_sundays(period), lop=0))

    # ------------------------------------------------------------------ company-style frames
    def fmt_date(ts):
        return ts if pd.notna(ts) else pd.NaT

    master = pd.DataFrame([{
        "Emp Code": e["employee_id"], "Employee Name": e["name"], "Department": e["department"], "Grade": e["grade"],
        "Designation": e["designation"], "Reporting Manager": e["manager"], "Location": e["location"],
        "Date of Joining": e["join"], "Date of Exit": e["exit"], "Last Working Day": e["exit"], "Status": e["status"],
        "PAN No": e["pan"], "Bank Account No": e["bank"]} for e in emps])
    # duplicate employee master record (slightly different name)
    dup = master[master["Emp Code"] == "E1007"].copy()
    dup["Employee Name"] = dup["Employee Name"].str.replace("a", "aa", n=1, regex=False)
    master = pd.concat([master, dup], ignore_index=True)
    attendance = pd.DataFrame([{"Emp Code": r["emp"], "Month": pd.Timestamp(r["period"] + "-01").strftime("%b-%Y"), "Days in Month": r["cal"],
                                "Days Present": r["present"], "Paid Leave": r["leave"], "Weekly Off & Holidays": r["weekly"],
                                "LOP Days": r["lop"]} for r in att_rows])
    payroll = pd.DataFrame([{
        "Emp Code": r["emp"], "Pay Month": pd.Timestamp(r["period"] + "-01") + pd.offsets.MonthEnd(0), "Paid Days": r["paid"],
        "Basic": r["basic"], "HRA": r["hra"], "Special Allowance": r["allow"], "Bonus": r["bonus"], "Overtime Pay": r["ot"],
        "Gross Salary": r["gross"], "PF (Employee)": r["pf"], "ESI (Employee)": r["esi"], "Professional Tax": r["pt"], "TDS": r["tds"],
        "Net Salary": r["net"], "PF (Employer)": r["erpf"], "ESI (Employer)": r["eresi"], "Payment Ref": r["ref"],
        "Payment Date": r["pdate"], "Bank A/C No": r["bank"]} for r in pay_rows])
    structure = pd.DataFrame([{"Emp Code": e["employee_id"], "Annual CTC": e["annual"], "Basic (Monthly)": e["basic"], "HRA (Monthly)": e["hra"],
                               "Allowances (Monthly)": e["allow"], "Variable Pay (Annual)": e["variable"],
                               "Effective From": pd.Timestamp("2025-04-01")} for e in emps])
    overtime = pd.DataFrame([{"Emp Code": r["emp"], "Month": r["period"], "OT Hours": r["hours"], "Approved OT Hours": r["approved"],
                              "Approval Status": r["status"]} for r in ot_rows])
    performance = pd.DataFrame([{"Emp Code": e["employee_id"], "Grade": e["grade"], "Performance Rating": float(rng.choice([2, 3, 3, 3, 4, 4, 5])),
                                 "Band Min (Annual)": BANDS[e["grade"]][0], "Band Mid (Annual)": BANDS[e["grade"]][1],
                                 "Band Max (Annual)": BANDS[e["grade"]][2]} for e in emps])
    bonus_df = pd.DataFrame([{"Emp Code": r["emp"], "Payout Month": pd.Timestamp(r["period"] + "-01").strftime("%B %Y"), "Bonus Amount": r["amount"],
                              "Approval Status": r["status"], "Approved By": r["by"], "Approval Date": r["date"]} for r in bonus_rows])
    out = {"employee_master": master, "attendance": attendance, "payroll_register": payroll, "salary_structure": structure,
           "overtime": overtime, "performance_grade": performance, "bonus_register": bonus_df}
    if dirty:
        _make_dirty(out)
    return out


def _make_dirty(d: dict) -> None:
    m = d["employee_master"].astype({"Department": object, "Date of Joining": object, "Reporting Manager": object})
    for eid, v in DIRTY_CASES["dept_variants"].items():
        m.loc[m["Emp Code"] == eid, "Department"] = v
    m.loc[m["Emp Code"] == DIRTY_CASES["invalid_join_date"], "Date of Joining"] = "31/02/2023"
    m.loc[m["Emp Code"] == DIRTY_CASES["missing_manager"], "Reporting Manager"] = None
    d["employee_master"] = m
    s = d["salary_structure"].astype({"Basic (Monthly)": object})
    eid, col = DIRTY_CASES["salary_text"]
    val = s.loc[s["Emp Code"] == eid, "Basic (Monthly)"].iloc[0]
    s.loc[s["Emp Code"] == eid, "Basic (Monthly)"] = f"₹ {val:,.0f}"
    d["salary_structure"] = s
    p = d["payroll_register"].astype({"Gross Salary": object})
    eid, period = DIRTY_CASES["payroll_text"]
    mask = (p["Emp Code"] == eid) & (p["Pay Month"].dt.strftime("%Y-%m") == period)
    val = p.loc[mask, "Gross Salary"].iloc[0]
    p.loc[mask, "Gross Salary"] = f"{val:,.0f}"
    d["payroll_register"] = p


FILE_NAMES = {
    "employee_master": "employee_master.xlsx", "attendance": "attendance_register.xlsx", "payroll_register": "payroll_register.xlsx",
    "salary_structure": "salary_structure.xlsx", "overtime": "overtime_register.csv", "performance_grade": "performance_grade.xlsx",
    "bonus_register": "bonus_register.xlsx",
}


def write_files(folder: Path | str, dirty: bool = True, prefix: str = "") -> dict[str, Path]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    frames = generate(dirty=dirty)
    paths = {}
    for kind, df in frames.items():
        p = folder / (prefix + FILE_NAMES[kind])
        if p.suffix == ".csv":
            df.to_csv(p, index=False)
        else:
            with pd.ExcelWriter(p, engine="openpyxl", datetime_format="DD-MM-YYYY", date_format="DD-MM-YYYY") as xw:
                df.to_excel(xw, index=False, sheet_name="Data")
        paths[kind] = p
    return paths


def sample_budgets(data: dict) -> dict[str, float]:
    """Illustrative monthly department budgets for the sample data only: 102% of monthly structure CTC of the department."""
    import pais_analytics as an
    ct = an.ctc_table(data, config.default_rules())
    if len(ct) == 0:
        return {}
    g = ct.groupby("department")["monthly_ctc"].sum() * 1.02
    return {k: round(float(v), 0) for k, v in g.items() if k != "Unmapped"}
