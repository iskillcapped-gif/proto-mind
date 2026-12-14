#ifndef Work
  #error Pass the output folder from assemble.py as /DWork
#endif
#ifndef Version
  #error Missing version
#endif
[Setup]
AppId={{37AAECFA-5B71-417F-8252-AE1856BCCF91}
AppName=Proto-Mind
AppVersion={#Version}
AppPublisher=VIRENCORE
AppPublisherURL=https://virencore.com/
AppSupportURL=https://github.com/iskillcapped-gif/proto-mind/issues
AppUpdatesURL=https://github.com/iskillcapped-gif/proto-mind/releases
VersionInfoVersion={#Version}.0
VersionInfoCompany=VIRENCORE
DefaultDirName={localappdata}\Programs\VIRENCORE\Proto-Mind
PrivilegesRequired=lowest
MinVersion=10.0.19041
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
DisableDirPage=yes
WizardStyle=modern
SetupIconFile={#Work}\app.ico
UninstallDisplayIcon={app}\Proto-Mind.exe
OutputDir={#Work}\output
OutputBaseFilename=Proto-Mind-{#Version}-Windows-x64-Setup
AppMutex=Local\VIRENCORE.ProtoMind.Desktop.Active
CloseApplications=no
RestartApplications=no
Compression=lzma2/fast
SolidCompression=yes
ChangesAssociations=no
SetupLogging=no
UsePreviousLanguage=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#Work}\app\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{userprograms}\Proto-Mind"; Filename: "{app}\Proto-Mind.exe"; WorkingDir: "{app}"; AppUserModelID: "VIRENCORE.ProtoMind.Desktop"
Name: "{userdesktop}\Proto-Mind"; Filename: "{app}\Proto-Mind.exe"; WorkingDir: "{app}"; AppUserModelID: "VIRENCORE.ProtoMind.Desktop"; Tasks: desktopicon

[Run]
Filename: "{app}\Proto-Mind.exe"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,Proto-Mind}"; Flags: nowait postinstall skipifsilent
