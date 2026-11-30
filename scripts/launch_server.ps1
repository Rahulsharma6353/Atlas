$Root = "D:\Atlas"
$ErrorActionPreference = "Stop"

# Stop existing server
Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%atlas-core\\server.py%'" | Where-Object { $_.CommandLine -match "python(w)?\.exe.*atlas-core[\\/]server\.py" } | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force
    Write-Host "Stopped old server PID:" $_.ProcessId
}

Start-Sleep -Seconds 1

$Python = (Get-Command pythonw -ErrorAction SilentlyContinue)
if (-not $Python) {
    $Python = (Get-Command python -ErrorAction Stop)
}

Start-Process -FilePath $Python.Source -ArgumentList @("$Root\atlas-core\server.py") -WorkingDirectory "$Root\atlas-core" -WindowStyle Hidden

for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Seconds 1
    try {
        $res = Invoke-RestMethod -Uri "http://127.0.0.1:9120/api/health" -TimeoutSec 2
        if ($res.service -eq "atlas-core") {
            Write-Host "Atlas core is online and healthy!"
            exit 0
        }
    } catch {
        # Retry
    }
}

Write-Host "Server failed to respond to health check."
exit 1
