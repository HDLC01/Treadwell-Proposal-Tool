@echo off
rem Starts the Treadwell Call recorder in the background. Its icon appears by the clock.
call "%~dp0_setup.cmd" || (pause & exit /b 1)
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m treadwell_recorder
