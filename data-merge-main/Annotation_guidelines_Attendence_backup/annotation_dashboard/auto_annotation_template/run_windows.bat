@echo off
REM Auto annotation - {{SHEET}} - one click run for Windows
cd /d "%~dp0"
if not exist .venv (
  echo Creating the virtual environment ...
  python -m venv .venv || py -m venv .venv
)
call .venv\Scripts\activate
pip install -r requirements.txt
python auto_annotate.py %*
echo.
pause
