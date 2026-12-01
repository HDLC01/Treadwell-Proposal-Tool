@echo off
rem Makes the recorder's own Python environment (.venv in this folder) the first time, and again
rem whenever requirements.txt changes. The other .bat files call this; it needs no admin rights.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto make
fc /b requirements.txt ".venv\requirements.txt" >nul 2>&1 && exit /b 0
goto install

:make
echo Setting up the Call recorder the first time. This takes a few minutes.
set "PYEXE="
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python311\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%ProgramFiles%\Python311\python.exe" "%ProgramFiles%\Python312\python.exe") do (
  if not defined PYEXE if exist "%%~P" set "PYEXE=%%~P"
)
if defined PYEXE goto venv
py -3.11 -m venv .venv >nul 2>&1 && goto install
py -3.12 -m venv .venv >nul 2>&1 && goto install
python -m venv .venv >nul 2>&1 && goto install
echo Python 3.11 is needed: https://www.python.org/downloads/
exit /b 1

:venv
"%PYEXE%" -m venv .venv || (echo Could not make the Python environment. & exit /b 1)

:install
echo Installing what the Call recorder needs...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo Setup failed. Check the internet connection and try again.
  exit /b 1
)
copy /y requirements.txt ".venv\requirements.txt" >nul
exit /b 0
