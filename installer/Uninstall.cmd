@echo off
rem Removes SW Listener, its shortcuts and (optionally) its settings.
setlocal
set "DEST=%LOCALAPPDATA%\Programs\SW Listener"
tasklist /FI "IMAGENAME eq SWListener.exe" 2>nul | find /I "SWListener.exe" >nul && (
  echo SW Listener is running. Close it first.
  pause
  exit /b 1
)
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\SW Listener.lnk" 2>nul
powershell -NoProfile -Command "Remove-Item -LiteralPath (Join-Path ([Environment]::GetFolderPath('Desktop')) 'SW Listener.lnk') -ErrorAction SilentlyContinue"
choice /M "Also delete settings and the schedule cache (%APPDATA%\SW Listener)"
if errorlevel 2 goto keep
rmdir /S /Q "%APPDATA%\SW Listener" 2>nul
:keep
echo SW Listener removed.
cd /d "%TEMP%"
start "" /b cmd /c "timeout /t 2 >nul & rmdir /S /Q ""%DEST%"""
