param(
    [string]$OutDir = "D:\Atlas\backups\weekly\",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$logFile = "D:\Atlas\logs\weekly-backup.log"

function Log-Msg {
    param([string]$Message)
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $fullMsg = "[$ts] $Message"
    Write-Host $fullMsg
    if (-not $DryRun) {
        if (-not (Test-Path (Split-Path $logFile))) {
            New-Item -ItemType Directory -Path (Split-Path $logFile) -Force | Out-Null
        }
        Add-Content -Path $logFile -Value $fullMsg
    }
}

Log-Msg "Starting Atlas weekly backup"

$timestamp = Get-Date -Format "yyyyMMdd-HHmm"
$zipName = "atlas-weekly-$timestamp.zip"
$zipPath = Join-Path $OutDir $zipName

$basePath = "D:\Atlas"

$includeList = @()

function Add-Files {
    param([string]$Path, [string]$Filter = "*", [switch]$Recurse)
    $fullPath = Join-Path $basePath $Path
    if (Test-Path $fullPath) {
        if ($Recurse) {
            $script:includeList += @(Get-ChildItem -Path $fullPath -Filter $Filter -Recurse -File)
        } else {
            $script:includeList += @(Get-ChildItem -Path $fullPath -Filter $Filter -File)
        }
    }
}

Add-Files -Path "atlas-core" -Filter "*.py"
Add-Files -Path "atlas-core\data" -Filter "settings.json"
Add-Files -Path "atlas-core\data" -Filter "voice-control.json"
Add-Files -Path "atlas-core\data" -Filter "task-shortcuts.json"
Add-Files -Path "atlas-dashboard" -Filter "index.html"
Add-Files -Path "atlas-dashboard\app\resources\app" -Filter "*.cjs"
Add-Files -Path "atlas-dashboard\app\resources\app" -Filter "*.html"

if (Test-Path (Join-Path $basePath "guardian")) {
    $guardianFiles = @(Get-ChildItem -Path (Join-Path $basePath "guardian") -File | Where-Object { $_.Extension -in ".py", ".json" })
    $includeList += $guardianFiles
}

if (Test-Path (Join-Path $basePath "startup")) {
    $includeList += @(Get-ChildItem -Path (Join-Path $basePath "startup") -Recurse -File)
}

Add-Files -Path "knowledge-ingest" -Filter "*.py"
Add-Files -Path "knowledge-ingest" -Filter "channels.json"
Add-Files -Path "knowledge-ingest" -Filter "state.json"

if (Test-Path (Join-Path $basePath "Obsidian\Vault\Atlas")) {
    $includeList += @(Get-ChildItem -Path (Join-Path $basePath "Obsidian\Vault\Atlas") -Recurse -File | Where-Object { $_.Extension -match '^\.(md|txt)$' })
}

if (Test-Path (Join-Path $basePath "atlas")) {
    $includeList += @(Get-ChildItem -Path (Join-Path $basePath "atlas") -Recurse -File | Where-Object { $_.FullName -notmatch '\\\.git\\' })
}

$finalList = @()
foreach ($f in $includeList) {
    if (-not $f) { continue }
    $path = $f.FullName
    $name = $f.Name

    if ($name -eq ".env" -or
        $name -eq "auth.json" -or
        $name -like "*.dpapi" -or
        $name -match "token" -or
        $path -match '\\\.venv\\' -or
        $path -match '\\node_modules\\' -or
        $path -match '\\models\\' -or
        ($name -like "*.sqlite3" -and $f.Length -gt 200MB) -or
        $path -match '\\logs\\'
    ) {
        continue
    }

    $finalList += $f
}

if ($DryRun) {
    Log-Msg "DRY RUN mode. Files that would be archived:"
    foreach ($f in $finalList) {
        Write-Host $f.FullName
    }
    Log-Msg "Found $($finalList.Count) files."
    exit 0
}

if (-not (Test-Path $OutDir)) {
    New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
}

Log-Msg "Creating archive $zipPath with $($finalList.Count) files..."

try {
    $tempStage = Join-Path $OutDir ".stage-$timestamp"
    New-Item -ItemType Directory -Path $tempStage -Force | Out-Null
    
    foreach ($f in $finalList) {
        $relPath = $f.FullName.Substring($basePath.Length).TrimStart('\')
        $destPath = Join-Path $tempStage $relPath
        $destDir = Split-Path $destPath
        if (-not (Test-Path $destDir)) {
            New-Item -ItemType Directory -Path $destDir -Force | Out-Null
        }
        Copy-Item -Path $f.FullName -Destination $destPath -Force
    }
    
    Compress-Archive -Path "$tempStage\*" -DestinationPath $zipPath -Force
    Remove-Item -Path $tempStage -Recurse -Force
    Log-Msg "Archive created successfully."
} catch {
    Log-Msg "Failed to create archive: $_"
    if (Test-Path $tempStage) { Remove-Item -Path $tempStage -Recurse -Force }
    exit 1
}

exit 0
