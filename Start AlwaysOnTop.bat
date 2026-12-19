@echo off
setlocal
cd /d "%~dp0"
if exist "AlwaysOnTop.exe" goto run

set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" set "CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if not exist "%CSC%" (
  echo Could not find the .NET Framework C# compiler on this PC.
  pause
  exit /b 1
)

echo Building AlwaysOnTop.exe, first run only...
"%CSC%" /nologo /target:winexe /optimize+ /win32icon:app.ico /out:AlwaysOnTop.exe /r:System.Windows.Forms.dll /r:System.Drawing.dll AlwaysOnTop.cs
if errorlevel 1 (
  echo Build failed.
  pause
  exit /b 1
)

:run
start "" "AlwaysOnTop.exe"
