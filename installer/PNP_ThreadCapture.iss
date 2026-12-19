[Setup]
AppId={{8F4E2C1A-9D7B-4A3E-B5F1-2C6D8E0A1B3C}
AppName=PNP ThreadCapture
AppVersion=1.0.0
AppPublisher=PNP-ACG Imus Prototype
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\PNP_ThreadCapture
DisableProgramGroupPage=yes
CloseApplications=yes
OutputDir=C:\dev_cache\pnp_acg\dist\installer
OutputBaseFilename=PNP_ThreadCapture_Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\PNP_ThreadCapture.exe

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "C:\dev_cache\pnp_acg\dist\PNP_ThreadCapture\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\PNP ThreadCapture"; Filename: "{app}\PNP_ThreadCapture.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\PNP ThreadCapture"; Filename: "{app}\PNP_ThreadCapture.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\PNP_ThreadCapture.exe"; Description: "Launch PNP ThreadCapture"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\SHA256SUMS.txt"
Type: files; Name: "{app}\README_SOP.md"
Type: filesandordirs; Name: "{app}\_internal"
