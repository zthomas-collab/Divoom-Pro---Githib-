[Setup]
AppId=DitooTray
AppName=Ditoo Tray
AppVersion=1.2.0
DefaultDirName={autopf}\DitooTray
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
AppMutex=DitooTray
OutputDir=installer
OutputBaseFilename=DitooTraySetup
SetupIconFile=build\ditoo.ico
UninstallDisplayIcon={app}\DitooTray.exe
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "startup"; Description: "Start with Windows"
Name: "hooks"; Description: "Make the buddy react to Claude Code (edits your Claude Code settings)"

[Files]
Source: "dist\DitooTray\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Ditoo Tray"; Filename: "{app}\DitooTray.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "DitooTray"; ValueData: """{app}\DitooTray.exe"" --background"; Tasks: startup

[Run]
Filename: "{app}\DitooTray.exe"; Parameters: "--install-hooks"; Tasks: hooks
Filename: "{app}\DitooTray.exe"; Description: "Start Ditoo Tray now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\DitooTray.exe"; Parameters: "--cleanup"; RunOnceId: "cleanup"
