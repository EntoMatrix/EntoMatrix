; The Windows installer, made by Inno Setup from the folder of packaging/build_folder.py:
;   ISCC /DVersion=0.1.0 /DSource=<folder> /DIcon=<file.ico> /DPictures=<folder> /O<output folder> packaging\windows\setup.iss
; For one user, without administrator rights. It never touches a data folder.
; AppName must be app/paths.py APP_NAME.
#define AppName "EntoMatrix"

[Setup]
AppId={{6C0B7C1E-3B52-4B0C-9B7B-5E2C7A5B1D40}
AppName={#AppName}
AppVersion={#Version}
AppPublisher=Curculio Institute
AppPublisherURL=https://github.com/EntoMatrix/EntoMatrix
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; The name run.py holds while the app is open. Setup and uninstall ask to close it first.
AppMutex=EntoMatrixIsRunning
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\app.ico
OutputBaseFilename=EntoMatrix-{#Version}-Windows-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; Made by packaging/windows/pictures.py. The first page is shown, so that one sees what is installed.
WizardImageFile={#Pictures}\tall-*.bmp
WizardSmallImageFile={#Pictures}\small-*.bmp
DisableWelcomePage=no

; An update leaves nothing of the old version behind. Only what is named here is ever deleted.
[InstallDelete]
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\alembic"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\pango"
Type: filesandordirs; Name: "{app}\browsers"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#Icon}"; DestDir: "{app}"; DestName: "app.ico"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\run.py"" --auto-shutdown"; WorkingDir: "{app}"; IconFilename: "{app}\app.ico"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\run.py"" --auto-shutdown"; WorkingDir: "{app}"; IconFilename: "{app}\app.ico"; Tasks: desktopicon

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\run.py"" --auto-shutdown"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\alembic"
Type: filesandordirs; Name: "{app}\python"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Text: AnsiString;
  Pointer: String;
begin
  Pointer := ExpandConstant('{localappdata}\{#AppName}\data_folder.txt');
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    if LoadStringFromFile(Pointer, Text) then
      MsgBox('Your collection was not removed. It is in this folder:' + #13#10#13#10 + Trim(UTF8Decode(Text)),
             mbInformation, MB_OK);
end;
