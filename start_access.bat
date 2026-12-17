@echo off
setlocal
cd /d "%~dp0"
title Face Access Control

rem ---- 1. private virtual environment (keeps dependencies isolated and aligned) ----
if exist ".venv\Scripts\python.exe" goto have_venv

set "PY="
for %%V in (3.12 3.11 3.13 3.10) do (
    if not defined PY (
        py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
    )
)
if not defined PY (
    python -c "import sys; raise SystemExit(0 if (3,10)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo.
    echo Python 3.10 - 3.13 was not found.
    echo Install Python 3.12 from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
    echo ^(TensorFlow does not support newer or older versions yet.^)
    goto fail
)

echo Creating virtual environment with %PY% ...
%PY% -m venv .venv
if errorlevel 1 goto fail

:have_venv
set "VPY=.venv\Scripts\python.exe"

rem ---- 2. install dependencies only when requirements.txt changed ----
fc /b requirements.txt .venv\requirements.installed >nul 2>&1
if errorlevel 1 (
    echo.
    echo Installing dependencies. The first run downloads about 600 MB and takes a few minutes...
    "%VPY%" -m pip install --upgrade pip
    if errorlevel 1 goto fail
    "%VPY%" -m pip install -r requirements.txt
    if errorlevel 1 goto fail
    copy /y requirements.txt .venv\requirements.installed >nul
)

rem ---- 3. start the app; it opens your browser by itself ----
if not exist "known" mkdir "known"
echo.
echo Starting Face Access Control. Keep this window open; close it to stop.
"%VPY%" app.py
if errorlevel 1 goto fail
goto end

:fail
echo.
echo Something went wrong. See the messages above.
echo If TensorFlow reports 'DLL load failed', install the Microsoft Visual C++ Redistributable (x64)
echo from https://aka.ms/vs/17/release/vc_redist.x64.exe and run this file again.

:end
pause
