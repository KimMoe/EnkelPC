; Inno Setup 6 script for EnkelPC
; Build with: ISCC.exe /DMyAppVersion=0.9.0 packaging\enkelpc.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.9.0"
#endif

#define MyAppName "EnkelPC"
#define MyAppExeName "EnkelPC.exe"

[Setup]
; Stable AppId so future EnkelPC-Setup versions upgrade cleanly in place.
AppId={{B4E2F9A1-7C3D-4E5F-9A1B-2C3D4E5F6A7B}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=EnkelPC
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; Per-user install: no UAC administrator prompt.
PrivilegesRequired=lowest
CloseApplications=yes
RestartApplications=no
OutputDir=..\dist_installer
OutputBaseFilename=EnkelPC-Setup-{#MyAppVersion}
SetupIconFile=..\assets\enkelpc.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
#if FileExists(CompilerPath + "Languages\Norwegian.isl")
Name: "norwegian"; MessagesFile: "compiler:Languages\Norwegian.isl"
#else
Name: "english"; MessagesFile: "compiler:Default.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "..\dist\EnkelPC\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; NOTE: .env and user data are never part of dist\EnkelPC and are never installed.

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\_internal\assets\enkelpc.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\_internal\assets\enkelpc.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Start EnkelPC"; Flags: nowait postinstall skipifsilent
