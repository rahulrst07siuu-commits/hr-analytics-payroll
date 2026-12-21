@echo off
REM One-time setup on Windows. Requires Python 3.11+ from python.org (tick "Add Python to PATH").
setlocal
cd /d "%~dp0"
where python >nul 2>nul || (echo Python was not found. Install Python 3.11 or newer from https://www.python.org/downloads/ and re-run. & exit /b 1)
python -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" || (echo Python 3.11 or newer is required. & python --version & exit /b 1)
if not exist .venv (python -m venv .venv || exit /b 1)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip || exit /b 1
pip install -r requirements.txt || exit /b 1
python init_db.py || exit /b 1
echo.
echo Setup complete. Start the application with run_app.bat
endlocal
