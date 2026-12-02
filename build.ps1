# Builds dist\SW Listener\ (PyInstaller, one folder) and the release zip.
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
    --icon swlistener.ico --add-data "swlistener.ico;." --add-data "hamlib;hamlib" `
    --distpath dist --workpath build SWListener.py
if ($LASTEXITCODE) { throw "PyInstaller failed" }

# 3. Release folder and zip
$rel = "dist\SW Listener"
Remove-Item -Recurse -Force $rel -ErrorAction SilentlyContinue
Move-Item dist\SWListener $rel
Copy-Item installer\Install.cmd, installer\Uninstall.cmd, installer\README.txt,
          HAMLIB-NOTICE.txt, LICENSE $rel
$zip = "dist\SWListener-$version-win64.zip"
Remove-Item $zip -ErrorAction SilentlyContinue
Compress-Archive -Path $rel -DestinationPath $zip
Write-Host "Built $zip"
