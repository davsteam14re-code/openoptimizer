; Instalador do Open - Inno Setup 6
; Gera dist\OpenSetup-<versao>.exe a partir de dist\Open.exe
; Uso: ISCC.exe installer.iss  (ou o script build_installer.ps1)

#define MyAppName "Open"
#define MyAppVersion "2.19.0"
#define MyAppPublisher "Davi Nunes Oliveira"
#define MyAppURL "https://github.com/davsteam14re-code/openoptimizer"

[Setup]
AppId={{7B0C3E64-3E4B-4B8E-9B7E-4C6E5F0A1D23}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={localappdata}\Programs\Open
DefaultGroupName=Open
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=OpenSetup-{#MyAppVersion}
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\Open.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na área de trabalho"; GroupDescription: "Atalhos:"; Flags: unchecked

[Files]
Source: "dist\Open.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Open"; Filename: "{app}\Open.exe"
Name: "{autodesktop}\Open"; Filename: "{app}\Open.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Open.exe"; Description: "Abrir o Open"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
