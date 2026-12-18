[Setup]
AppName=Mortgage Moratorium Manager
AppVersion=1.0
DefaultDirName={autopf}\MortgageMoratorium
; Paths are relative to this .iss file. Build dist\main.exe with PyInstaller first.
OutputDir=Installer
OutputBaseFilename=MortgageMoratoriumSetup
Compression=lzma
SolidCompression=yes
; No admin rights needed: the app no longer installs Strawberry Perl or MiKTeX.
PrivilegesRequired=lowest

[Files]
Source: "dist\main.exe"; DestDir: "{app}"
Source: "README.md"; DestDir: "{app}"

[Run]
Filename: "{app}\main.exe"; Description: "Launch Mortgage Moratorium Manager"; Flags: postinstall nowait

[Icons]
Name: "{group}\Mortgage Moratorium Manager"; Filename: "{app}\main.exe"
Name: "{autodesktop}\Mortgage Moratorium Manager"; Filename: "{app}\main.exe"
