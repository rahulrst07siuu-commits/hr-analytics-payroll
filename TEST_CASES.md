# Sample dataset - intentional test cases

All people and figures are fictional. Load via *Data Hub → Load sample dataset* (or the `sample_*` files), then run the audit.

| Rule | Employee | Period | Scenario |
|---|---|---|---|
| Duplicate / shared identifiers | E1007 | — | employee master row duplicated |
| Duplicate salary payment | E1012 | 2025-07 | identical payroll line paid twice |
| Duplicate / shared identifiers | E1033 | — | bank account shared with E1020 |
| Duplicate / shared identifiers | E1034 | — | PAN shared with E1021 |
| Salary after last working date | E1015 | 2025-07 | left 30-Jun, still paid Jul and Aug |
| Salary after last working date | E1015 | 2025-08 | left 30-Jun, still paid Jul and Aug |
| Salary after last working date | E1018 | 2025-07 | LWD 15-Jul, full month paid |
| Attendance mismatch (paid 31 days, 5 LOP) | E1025 | 2025-08 | payroll 31 days, attendance 26 |
| Unapproved bonus | E1030 | 2025-09 | bonus 50,000, no register entry |
| Unapproved bonus | E1031 | 2025-09 | bonus 40,000, register status Pending |
| Excessive / unsupported overtime | E1046 | 2025-08 | 96 overtime hours (limit 50) |
| Excessive / unsupported overtime | E1047 | 2025-09 | 12,000 overtime paid, no register entry |
| Salary increase above threshold (+40%) | E1050 | 2025-08 | fixed pay x1.4 without revision |
| Payroll without master record | E9001 | — | paid for 4 months, absent from employee master |
| Incorrect paid days (32 in a 31-day month) | E1055 | 2025-08 |  |
| Salary structure mismatch (+3,000 allowances) | E1058 | 2025-09 |  |
| PF not deducted | E1060 | 2025-08 |  |

## Data-quality problems (the `sample_*` files)

| Problem | Where |
|---|---|
| Inconsistent department names | E1002 `Hr`, E1003 `H.R.`, E1004 `Human Resource` (→ Human Resources) |
| Invalid date | E1005 date of joining `31/02/2023` (needs manual correction) |
| Missing value | E1006 manager blank |
| Text salary | E1003 basic in salary structure `₹ 24,880` |
| Text gross | E1010 July gross in payroll `57,100` |

## Legitimate cases that must NOT be flagged

Mid-month joiners (E1052, E1053), clean exits (E1038 left 20-Aug, E1029 left 31-May), ordinary LOP, approved bonuses (E1026-E1028), supported overtime in Production / Operations. The test-suite asserts that none of the other employees produces any exception.
