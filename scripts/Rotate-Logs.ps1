$ErrorActionPreference = "SilentlyContinue"

$logDir = "D:\Atlas\logs"
if (-not (Test-Path $logDir)) {
    Write-Host "Log directory not found."
    exit
}

$largeLogs = Get-ChildItem -Path $logDir -Filter "*.log" | Where-Object { $_.Length -gt 5MB }

if ($largeLogs.Count -eq 0) {
    Write-Host "No logs over 5MB found."
    exit
}

Write-Host "Stopping services to release locks..."
# Stop server.py
$serverProcs = Get-WmiObject Win32_Process -Filter "CommandLine LIKE '%server.py%'" | Where-Object { $_.CommandLine -match "python(w)?\.exe.*server\.py" }
$serverProcs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

# Stop watchdog.py
$watchdogProcs = Get-WmiObject Win32_Process -Filter "CommandLine LIKE '%watchdog.py%'" | Where-Object { $_.CommandLine -match "python(w)?\.exe.*watchdog\.py" }
$watchdogProcs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

Start-Sleep -Seconds 2

$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"

foreach ($log in $largeLogs) {
    $newName = "$($log.BaseName)_$timestamp.log"
    $newPath = Join-Path -Path $log.Directory.FullName -ChildPath $newName
    
    Rename-Item -Path $log.FullName -NewName $newName
    
    $zipPath = Join-Path -Path $log.Directory.FullName -ChildPath "$($log.BaseName)_$timestamp.zip"
    Compress-Archive -Path $newPath -DestinationPath $zipPath
    
    Remove-Item -Path $newPath -Force
    
    # Create empty log file so tail/processes won't fail
    New-Item -ItemType File -Path $log.FullName -Force | Out-Null
    
    Write-Host "Rotated and compressed $($log.Name) to $($log.BaseName)_$timestamp.zip"
}

Write-Host "Starting services..."
Start-Process "C:\Program Files\Python313\pythonw.exe" -ArgumentList "D:\Atlas\atlas-core\server.py" -WorkingDirectory "D:\Atlas\atlas-core" -WindowStyle Hidden
# Assuming watchdog is in supervisor
Start-Process "C:\Program Files\Python313\pythonw.exe" -ArgumentList "D:\Atlas\projects\atlas-build\supervisor\watchdog.py" -WorkingDirectory "D:\Atlas\projects\atlas-build\supervisor" -WindowStyle Hidden

Write-Host "Log rotation complete."
