#ifndef AppVersion
  #error AppVersion must be provided by build_installer.ps1
#endif
#ifndef Payload
  #error Payload must point at a verified distribution
#endif
[Setup]
AppId=LoopKite
AppName=LoopKite
AppVersion={#AppVersion}
AppPublisher=LoopKite
AppUpdatesURL=https://github.com/ztzpro/LoopKite/releases
DefaultDirName={localappdata}\Programs\LoopKite
DefaultGroupName=LoopKite
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
DisableDirPage=no
UninstallDisplayIcon={app}\loopkite-web.exe
OutputBaseFilename=LoopKite-v{#AppVersion}-Setup-x64
VersionInfoVersion={#AppVersion}.0
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#Payload}\loopkite.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\loopkite-web.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\version.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\runtime.lock"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\LICENSE-Python.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\examples\public-notes.md"; DestDir: "{app}\examples"; Flags: ignoreversion
Source: "{#Payload}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\LoopKite Web"; Filename: "{app}\loopkite-web.exe"; WorkingDir: "{app}"
Name: "{group}\LoopKite CLI"; Filename: "{app}\loopkite.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\LoopKite"; Filename: "{app}\loopkite-web.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\loopkite-web.exe"; Description: "{cm:LaunchProgram,LoopKite Web}"; Flags: nowait postinstall skipifsilent unchecked

[UninstallDelete]
; This directory is reserved for the replaceable runtime, including files added by updates.
Type: filesandordirs; Name: "{app}\_internal"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\portable.flag')) then
    Result := 'Choose a directory outside the portable copy of LoopKite.'
  else if DirExists(ExpandConstant('{app}\_internal')) and not FileExists(ExpandConstant('{app}\runtime.lock')) then
    Result := 'This directory already contains a different runtime. Choose a clean folder.';
end;
