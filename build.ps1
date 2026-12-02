# Builds dist\SW Listener\ (PyInstaller, one folder) and the installer
# dist\SWListener-Setup-<version>.exe (Inno Setup 6).
# Hamlib comes from a WSJT-X installation (rigctld + DLLs); pass -HamlibDir to
# use another Hamlib 4.x bin folder.
param([string]$HamlibDir = "C:\WSJT\wsjtx\bin")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$version = (Select-String -Path app_paths.py -Pattern 'APP_VERSION = "(.+)"').Matches[0].Groups[1].Value

# 1. Hamlib files
Remove-Item -Recurse -Force hamlib -ErrorAction SilentlyContinue
New-Item -ItemType Directory hamlib | Out-Null
$rigctld = @("rigctld.exe", "rigctld-wsjtx.exe") | ForEach-Object { Join-Path $HamlibDir $_ } |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $rigctld) { throw "No rigctld in $HamlibDir" }
Copy-Item $rigctld hamlib\
foreach ($dll in "libhamlib-4.dll", "libusb-1.0.dll", "libgcc_s_seh-1.dll", "libstdc++-6.dll",
                 "libwinpthread-1.dll") {
    Copy-Item (Join-Path $HamlibDir $dll) hamlib\
}

# 2. PyInstaller
python -m PyInstaller --noconfirm --clean --windowed --name SWListener `
    --icon swlistener.ico --add-data "swlistener.ico;." --add-data "hamlib;hamlib" --add-data "docs;docs" `
    --distpath dist --workpath build SWListener.py
if ($LASTEXITCODE) { throw "PyInstaller failed" }

# 3. Program folder (what the installer installs)
$rel = "dist\SW Listener"
Remove-Item -Recurse -Force $rel -ErrorAction SilentlyContinue
Move-Item dist\SWListener $rel
Copy-Item installer\README.txt, HAMLIB-NOTICE.txt, LICENSE $rel

# 4. Installer (Inno Setup 6, free: winget install JRSoftware.InnoSetup)
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
          "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found. Install it with: winget install JRSoftware.InnoSetup" }
& $iscc /Q "/DAppVersion=$version" installer\SWListener.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed." }
Write-Host "Built dist\SWListener-Setup-$version.exe"
