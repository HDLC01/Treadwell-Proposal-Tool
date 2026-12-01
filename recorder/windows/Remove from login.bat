@echo off
rem Stops the Call recorder starting at Windows login. Quit it from its tray menu to stop it now.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m treadwell_recorder --uninstall
pause
