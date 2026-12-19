@echo off
setlocal
set "SCRIPT=%~dp0AlwaysOnTop.pyw"
set "PYW="

for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*") do if exist "%%D\pythonw.exe" set "PYW=%%D\pythonw.exe"
if defined PYW goto run

for %%P in (pyw.exe pythonw.exe) do if not defined PYW for /f "delims=" %%F in ('where %%P 2^>nul') do if not defined PYW set "PYW=%%F"
if defined PYW goto run

echo Python was not found on this PC.
echo Install it from https://www.python.org/downloads/ and click this file again.
pause
exit /b 1

:run
start "" "%PYW%" "%SCRIPT%"
