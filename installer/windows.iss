[Setup]
AppId=TickTickSheetsSync
AppName=TickTick Sheets Sync
AppVersion=1.1.1
DefaultDirName={localappdata}\Programs\TickTickSheetsSync
DefaultGroupName=TickTick Sheets Sync
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
OutputDir=..\dist
OutputBaseFilename=TickTickSheetsSync-Setup
WizardStyle=modern
UninstallDisplayIcon={app}\TickTickSheetsSync.exe
CloseApplications=yes

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Files]
Source: "..\dist\TickTickSheetsSync\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\TickTick Sheets Sync"; Filename: "{app}\TickTickSheetsSync.exe"; WorkingDir: "{app}"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "TickTickSheetsSync"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\TickTickSheetsSync.exe"; Description: "Открыть настройки синхронизации"; Flags: nowait postinstall skipifsilent
