@echo off
setlocal
cd /d "%~dp0"
call .venv\Scripts\activate.bat
pip install -q -r requirements-dev.txt || exit /b 1
python -m pytest -q
endlocal
