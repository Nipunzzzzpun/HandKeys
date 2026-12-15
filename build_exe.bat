@echo off
title Build HandKeys.exe
cd /d "%~dp0"
if not exist .venv call setup.bat
call .venv\Scripts\activate.bat
pip install pyinstaller
pyinstaller --noconfirm --windowed --name HandKeys --add-data "assets;assets" --collect-all mediapipe main.py
echo.
echo  Built: dist\HandKeys\HandKeys.exe  (zip the whole dist\HandKeys folder to share it)
pause
