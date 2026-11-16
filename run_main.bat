@echo off
setlocal
cd /d "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" (
    echo Create .venv and install requirements-lock.txt as described in README.md.
    exit /b 1
)

".venv\Scripts\python.exe" -E -s "main.py" %*
exit /b %errorlevel%
