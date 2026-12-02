; SW Listener installer (Inno Setup 6). Built by build.ps1; output in dist\.
; Per-user install (no administrator password): installs to
; %LOCALAPPDATA%\Programs\SW Listener and adds Start menu entries for this Windows user.

#define AppName "SW Listener"
#ifndef AppVersion
  #define AppVersion "1.2.1"
#endif
#define AppExe "SWListener.exe"

[Setup]
AppId={{2DCA3E3D-7020-40A3-B626-6A28D94606D6}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Brett Williams, WA6SXU
AppContact=WA6SXU@ARRL.NET
AppPublisherURL=https://github.com/brettwi/sw-listener
AppSupportURL=https://github.com/brettwi/sw-listener/issues
AppUpdatesURL=https://github.com/brettwi/sw-listener/releases
AppComments=Receive-only shortwave broadcast listener for any Hamlib radio
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=SWListener-Setup-{#AppVersion}
SetupIconFile=..\swlistener.ico
WizardSmallImageFile=wizard_small.bmp,wizard_small_2x.bmp
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
WizardSizePercent=110
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
InfoBeforeFile=welcome.txt
LicenseFile=..\LICENSE
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} Setup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[InstallDelete]
; Left over from the 1.0.x zip install (Install.cmd): its scripts and its
; top-level Start menu shortcut, which would otherwise duplicate ours.
Type: files; Name: "{app}\Install.cmd"
Type: files; Name: "{app}\Uninstall.cmd"
Type: files; Name: "{userprograms}\SW Listener.lnk"

[Files]
Source: "..\dist\SW Listener\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "Shortwave broadcast listener"
Name: "{group}\{#AppName} Help"; Filename: "{app}\_internal\docs\help.html"; Comment: "How to set up your radio, scan, search and choose a station"
Name: "{group}\{#AppName} log folder"; Filename: "{userappdata}\{#AppName}"; Comment: "Settings, schedule cache and logs"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName} now"; Flags: nowait postinstall skipifsilent
Filename: "{app}\_internal\docs\help.html"; Description: "Open the SW Listener Help (recommended the first time)"; Flags: postinstall shellexec skipifsilent

[UninstallRun]
; Ask SW Listener to close normally first (it puts the radio back as it was),
; then stop any Hamlib rigctld it left behind.
Filename: "{cmd}"; Parameters: "/C taskkill /IM {#AppExe} >nul 2>&1 & timeout /t 6 /nobreak >nul & taskkill /IM rigctld-wsjtx.exe /F >nul 2>&1"; Flags: runhidden; RunOnceId: "CloseApp"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  SettingsDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    SettingsDir := ExpandConstant('{userappdata}\SW Listener');
    { Ask only in an interactive uninstall; silent uninstalls (and upgrades) keep settings. }
    if DirExists(SettingsDir) and not UninstallSilent() then
      if SuppressibleMsgBox('Also delete your SW Listener settings, schedule cache and logs?'
                + #13#10#13#10 + 'Choose No to keep them for a future reinstall.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
        DelTree(SettingsDir, True, True, True);
  end;
end;
