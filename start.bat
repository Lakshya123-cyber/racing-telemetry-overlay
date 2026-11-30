@echo off
setlocal
if not "%ACC_OVERLAY_HIDDEN%"=="1" (
    wscript.exe "%~dp0start.vbs" %*
    exit /b
)
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv
    if errorlevel 1 goto :error
)
".venv\Scripts\python.exe" -c "from PySide6 import QtWidgets; import atomics; import cbor2" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto :error
)
".venv\Scripts\python.exe" app.py %*
if errorlevel 1 goto :error
exit /b 0
:error
echo.
echo Could not start the overlay. Install Python 3.11 or newer and check the error above.
if not "%ACC_OVERLAY_HIDDEN%"=="1" pause
exit /b 1
