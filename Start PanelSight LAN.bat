@echo off
setlocal
cd /d "%~dp0"
if errorlevel 1 goto failed
if not exist ".venv\Scripts\python.exe" (
    echo ERROR: The configured Python environment was not found in .venv.
    echo See README.md for environment setup.
    goto failed
)
".venv\Scripts\python.exe" "panelsight\lan_launcher.py"
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo PanelSight could not start or stopped with an error. See the messages above.
pause
exit /b 1
