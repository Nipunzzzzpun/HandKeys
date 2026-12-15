@echo off
cd /d "%~dp0"
rem Gives this folder the HandKeys icon in File Explorer.
if exist desktop.ini attrib -h -s -r desktop.ini
(
echo [.ShellClassInfo]
echo IconResource=assets\folder.ico,0
echo InfoTip=HandKeys - type with your hands
) > desktop.ini
attrib +h +s desktop.ini
attrib +r "%~dp0."
ie4uinit.exe -show >nul 2>nul
echo.
echo  Folder icon set! If it doesn't change right away, press F5 in File Explorer
echo  (Windows caches icons, so it can take a minute).
pause
