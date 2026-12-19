@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto python
py -3 paperdesk.py
goto done
:python
python paperdesk.py
:done
if errorlevel 1 (
 echo Install Python 3.10 or newer from https://www.python.org/downloads/windows/
 pause
)
