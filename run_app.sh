#!/usr/bin/env bash
# macOS / Linux equivalent of run_app.bat
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt && python init_db.py; }
. .venv/bin/activate
streamlit run app.py --server.address 127.0.0.1 --server.port 8501 --theme.base dark --theme.primaryColor "#14B8A6" --theme.backgroundColor "#0B1B33" --theme.secondaryBackgroundColor "#1F2937" --theme.textColor "#F8FAFC" --server.maxUploadSize 100 --browser.gatherUsageStats false
