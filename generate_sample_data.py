"""Write the fictional sample workbooks next to this file as sample_*.xlsx / sample_overtime_register.csv.

    python generate_sample_data.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import pais_sample_data as sample_data  # noqa: E402

out = sample_data.write_files(ROOT, dirty=True, prefix="sample_")
print("Written:", ", ".join(p.name for p in out.values()))
