@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\activate.bat (echo Run install_windows.bat first. & exit /b 1)
call .venv\Scripts\activate.bat
REM Optional: enable Gemini commentary (never stored by the app, never sent without your authorisation in the UI)
REM set GEMINI_API_KEY=your-key-here
REM Optional: fixed key for PAN / bank hashing and a custom data folder
REM set PAIS_SECRET_KEY=long-random-string
REM set PAIS_DATA_DIR=D:\PayrollAuditData
streamlit run app.py --server.address 127.0.0.1 --server.port 8501 --theme.base dark --theme.primaryColor "#14B8A6" --theme.backgroundColor "#0B1B33" --theme.secondaryBackgroundColor "#1F2937" --theme.textColor "#F8FAFC" --server.maxUploadSize 100 --browser.gatherUsageStats false
endlocal
