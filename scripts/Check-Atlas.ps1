$ErrorActionPreference = "SilentlyContinue"

Write-Host "Atlas Health Check" -ForegroundColor Cyan
Write-Host "------------------" -ForegroundColor Cyan

# 1. Ping Health Endpoint
try {
    $response = Invoke-RestMethod -Uri "http://127.0.0.1:9120/api/health" -Method Get -TimeoutSec 5
    if ($response.ok -eq $true) {
        Write-Host "[OK]  Core API is responding" -ForegroundColor Green
    } else {
        Write-Host "[ERR] Core API returned unknown status" -ForegroundColor Red
    }
} catch {
    Write-Host "[ERR] Core API is down ($($_.Exception.Message))" -ForegroundColor Red
}

# 2. Check server.py
$serverProcess = Get-WmiObject Win32_Process -Filter "CommandLine LIKE '%server.py%'" | Where-Object { $_.CommandLine -match "python(w)?\.exe.*server\.py" }
if ($serverProcess) {
    Write-Host "[OK]  server.py is running (PID: $($serverProcess.ProcessId))" -ForegroundColor Green
} else {
    Write-Host "[ERR] server.py is NOT running" -ForegroundColor Red
}

# 3. Check watchdog.py
$watchdogProcess = Get-WmiObject Win32_Process -Filter "CommandLine LIKE '%watchdog.py%'" | Where-Object { $_.CommandLine -match "python(w)?\.exe.*watchdog\.py" }
if ($watchdogProcess) {
    Write-Host "[OK]  watchdog.py is running" -ForegroundColor Green
} else {
    Write-Host "[ERR] watchdog.py is NOT running" -ForegroundColor Red
}

# 4. Check Guardian status.json
$statusFile = "D:\Atlas\app\bar\status.json"
if (Test-Path $statusFile) {
    $content = Get-Content $statusFile | ConvertFrom-Json
    $now = [int][double]::Parse((Get-Date -UFormat %s))
    if ($content.guardian_active -eq $true -and $content.last_scan) {
        $diff = $now - $content.last_scan
        if ($diff -lt 300) {
            Write-Host "[OK]  Guardian is active (last scan $diff seconds ago)" -ForegroundColor Green
        } else {
            Write-Host "[ERR] Guardian is active but stale (last scan $diff seconds ago)" -ForegroundColor Red
        }
    } else {
        Write-Host "[ERR] Guardian is inactive or missing last_scan in status.json" -ForegroundColor Red
    }
} else {
    Write-Host "[ERR] Guardian status.json not found" -ForegroundColor Red
}
