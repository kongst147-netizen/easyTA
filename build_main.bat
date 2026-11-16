@echo off
setlocal
cd /d "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" (
    echo Create .venv and install requirements-lock.txt as described in README.md.
    exit /b 1
)

".venv\Scripts\python.exe" -B -I "packaging\build.py" %*
exit /b %errorlevel%
