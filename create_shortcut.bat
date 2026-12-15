@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe call setup.bat
if not exist .venv\Scripts\pythonw.exe exit /b 1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcut.ps1"
echo.
echo  Added HandKeys to your Desktop and Start Menu.
echo  Tip: right-click it in the Start Menu and pick "Pin to Start" or "Pin to taskbar".
pause
