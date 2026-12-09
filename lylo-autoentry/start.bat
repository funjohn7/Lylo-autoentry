@echo off
setlocal
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto install
where py >nul 2>nul
if errorlevel 1 (
  python -m venv .venv
) else (
  py -3 -m venv .venv
)
if errorlevel 1 goto fail
:install
fc /b requirements.txt .venv\installed.txt >nul 2>nul
if not errorlevel 1 goto run
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto fail
copy /y requirements.txt .venv\installed.txt >nul
:run
.venv\Scripts\python.exe run.py %*
if not errorlevel 1 exit /b 0
:fail
echo Startup failed. See README.md.
pause
exit /b 1
