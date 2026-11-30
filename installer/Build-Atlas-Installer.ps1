$ErrorActionPreference = 'Stop'
$Root = 'D:\Atlas'
$Csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$Ico = Join-Path $Root 'atlas-dashboard\desktop-app\atlas.ico'
$Src = Join-Path $Root 'installer\src'
$OutInstallerDir = Join-Path $Root 'installer'

if (-not (Test-Path $Csc)) { throw "C# compiler not found at $Csc" }

Write-Host "[0/4] Building multi-DPI Atlas icon & patching Atlas Dashboard.exe PE icon..."
python "$Root\installer\sync_atlas_icon.py"
if ($LASTEXITCODE -ne 0) { throw "Failed to sync Atlas icon" }
if (-not (Test-Path $Ico)) { throw "Icon not found at $Ico" }

Write-Host "[1/4] Syncing Electron desktop-app files to packaged app\resources\app..."
Copy-Item "$Root\atlas-dashboard\desktop-app\*" "$Root\atlas-dashboard\app\resources\app\" -Force

Write-Host "[2/4] Compiling native Windows launcher D:\Atlas\Atlas.exe..."
& $Csc /nologo /target:winexe /optimize+ "/out:$Root\Atlas.exe" "/win32icon:$Ico" `
    /r:System.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll `
    (Join-Path $Src 'AtlasLauncher.cs')
if ($LASTEXITCODE -ne 0) { throw "Failed to compile Atlas.exe" }
Copy-Item "$Root\Atlas.exe" "$Root\app\Atlas.exe" -Force

Write-Host "[3/4] Compiling native Windows uninstaller D:\Atlas\app\Uninstall-Atlas.exe..."
& $Csc /nologo /target:winexe /optimize+ "/out:$Root\app\Uninstall-Atlas.exe" "/win32icon:$Ico" `
    /r:System.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll `
    (Join-Path $Src 'AtlasUninstaller.cs')
if ($LASTEXITCODE -ne 0) { throw "Failed to compile Uninstall-Atlas.exe" }

Write-Host "[4/4] Compiling native Windows Setup Wizard D:\Atlas\Atlas-Setup.exe..."
& $Csc /nologo /target:winexe /optimize+ "/out:$Root\Atlas-Setup.exe" "/win32icon:$Ico" `
    /r:System.dll /r:System.Core.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:Microsoft.CSharp.dll `
    (Join-Path $Src 'AtlasSetup.cs')
if ($LASTEXITCODE -ne 0) { throw "Failed to compile Atlas-Setup.exe" }
Copy-Item "$Root\Atlas-Setup.exe" (Join-Path $OutInstallerDir 'Atlas-Setup-2.0.0.exe') -Force

Write-Host "Build succeeded:"
Get-Item "$Root\Atlas.exe", "$Root\Atlas-Setup.exe", "$Root\app\Uninstall-Atlas.exe", "$OutInstallerDir\Atlas-Setup-2.0.0.exe" | Select-Object FullName, Length, LastWriteTime
