@echo off
title HandKeys setup
cd /d "%~dp0"
echo.
echo  Setting up HandKeys (only needed once)...
echo.
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% --version >nul 2>nul || (echo  Python not found. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH". & pause & exit /b 1)
if not exist .venv (%PY% -m venv .venv || (echo  Could not create the virtual environment. & pause & exit /b 1))
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
pip install -r requirements.txt || (echo. & echo  Install failed, see the messages above. & pause & exit /b 1)
echo.
echo  Done! Double-click run.bat to start HandKeys.
pause
