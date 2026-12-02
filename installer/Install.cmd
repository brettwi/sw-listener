@echo off
rem SW Listener installer: copies the program to your user Programs folder and
rem adds Start Menu and Desktop shortcuts.  No administrator rights needed.
setlocal
set "SRC=%~dp0"
set "DEST=%LOCALAPPDATA%\Programs\SW Listener"
echo Installing SW Listener to "%DEST%" ...
tasklist /FI "IMAGENAME eq SWListener.exe" 2>nul | find /I "SWListener.exe" >nul && (
  echo SW Listener is running. Close it first, then run Install again.
  pause
  exit /b 1
)
if exist "%DEST%" rmdir /S /Q "%DEST%"
mkdir "%DEST%"
robocopy "%SRC%." "%DEST%" /E /NFL /NDL /NJH /NJS /NP /XF Install.cmd >nul
if errorlevel 8 (
  echo Copy failed.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s = New-Object -ComObject WScript.Shell;" ^
  "foreach ($dir in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) {" ^
  "  $l = $s.CreateShortcut((Join-Path $dir 'SW Listener.lnk'));" ^
  "  $l.TargetPath = '%DEST%\SWListener.exe'; $l.WorkingDirectory = '%DEST%';" ^
  "  $l.IconLocation = '%DEST%\SWListener.exe,0'; $l.Description = 'Shortwave broadcast listener'; $l.Save() }"
echo.
echo Done. Start SW Listener from the Start Menu or the Desktop shortcut.
echo To remove it later, run Uninstall.cmd in "%DEST%".
pause
