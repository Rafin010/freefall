@echo off
setlocal
set "ROOT=%~dp0..\..\.."
set "VENV_PYW=%ROOT%\.venv\Scripts\pythonw.exe"
set "VENV_PY=%ROOT%\.venv\Scripts\python.exe"

if exist "%VENV_PYW%" (
    start "" "%VENV_PYW%" "%~dp0app.py"
    exit /b 0
)

if exist "%VENV_PY%" (
    start "" "%VENV_PY%" "%~dp0app.py"
    exit /b 0
)

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0app.py"
    exit /b 0
)

python "%~dp0app.py"
