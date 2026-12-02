@echo off
rem Checks this PC end to end without a real call. Quit the Call recorder first (its tray menu, Quit).
call "%~dp0_setup.cmd" || (pause & exit /b 1)
cd /d "%~dp0"
".venv\Scripts\python.exe" -m treadwell_recorder --selftest
pause
