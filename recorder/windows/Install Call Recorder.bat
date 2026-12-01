@echo off
rem Sets the Call recorder up, makes it start at every Windows login, and starts it now.
call "%~dp0_setup.cmd" || (pause & exit /b 1)
cd /d "%~dp0"
".venv\Scripts\python.exe" -m treadwell_recorder --install || (echo Could not add it to the Startup folder. & pause & exit /b 1)
start "" ".venv\Scripts\pythonw.exe" -m treadwell_recorder
echo.
echo Done. The Call recorder now starts when you log into Windows.
echo Look for its icon by the clock. The first start downloads the speech model, about 500 MB.
pause
