; Installer LiteLaunch (Inno Setup 6) - construit automat de GitHub Actions
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{8C2F4E1A-5B7D-4C3E-9A61-2F0D7B4E9C11}
AppName=LiteLaunch
AppVersion={#AppVersion}
AppPublisher=LiteLaunch
DefaultDirName={localappdata}\Programs\LiteLaunch
DefaultGroupName=LiteLaunch
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=Output
OutputBaseFilename=LiteLaunch-Setup
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\LiteLaunch.exe
Compression=lzma2/ultra
CloseApplications=yes
RestartApplications=no
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"
Name: "it"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "pt"; MessagesFile: "compiler:Languages\Portuguese.isl"
Name: "br"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "pl"; MessagesFile: "compiler:Languages\Polish.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\LiteLaunch.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\LiteLaunch"; Filename: "{app}\LiteLaunch.exe"
Name: "{autodesktop}\LiteLaunch"; Filename: "{app}\LiteLaunch.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\LiteLaunch.exe"; Description: "{cm:LaunchProgram,LiteLaunch}"; Flags: nowait postinstall skipifsilent

[Code]
// Inchide orice LiteLaunch ramas pornit (si procesele lui), ca fisierele sa poata fi inlocuite.
function InitializeSetup(): Boolean;
var R: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM LiteLaunch.exe', '', SW_HIDE, ewWaitUntilTerminated, R);
  Sleep(800);
  Result := True;
end;

// Limba aleasa in installer devine limba launcherului (doar la instalarea facuta de om, nu la update-ul automat).
procedure CurStepChanged(CurStep: TSetupStep);
var D: String;
begin
  if (CurStep = ssPostInstall) and (not WizardSilent) then
  begin
    D := ExpandConstant('{userappdata}\.litelaunch');
    ForceDirectories(D);
    SaveStringToFile(D + '\setup_lang.txt', ActiveLanguage, False);
  end;
end;
