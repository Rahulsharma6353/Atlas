$ErrorActionPreference = "SilentlyContinue"

Write-Host "Atlas Health Check" -ForegroundColor Cyan
Write-Host "------------------" -ForegroundColor Cyan

# 1. Ports
$conn9120 = Get-NetTCPConnection -LocalPort 9120 -State Listen -ErrorAction SilentlyContinue
if ($conn9120) {
    Write-Host "[OK]  Port 9120 (Atlas Core + Dashboard) is listening" -ForegroundColor Green
} else {
    Write-Host "[ERR] Port 9120 (Atlas Core + Dashboard) is NOT listening" -ForegroundColor Red
}

$conn9119 = Get-NetTCPConnection -LocalPort 9119 -State Listen -ErrorAction SilentlyContinue
if ($conn9119) {
    Write-Host "[OK]  Port 9119 (Voicebox local TTS) is listening" -ForegroundColor Green
} else {
    Write-Host "[INFO] Port 9119 (Voicebox optional) is on standby (using Google speech)" -ForegroundColor Gray
}

# 2. Processes
$serverProcess = Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%server.py%'" | Where-Object { $_.CommandLine -match "python(w)?\.exe.*server\.py" }
if ($serverProcess) {
    Write-Host "[OK]  server.py is running (PID: $($serverProcess.ProcessId -join ', '))" -ForegroundColor Green
} else {
    Write-Host "[ERR] server.py is NOT running" -ForegroundColor Red
}

$voiceProcess = Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%voice.py%'" | Where-Object { $_.CommandLine -match "python(w)?\.exe.*voice\.py" }
if ($voiceProcess) {
    Write-Host "[OK]  voice.py is running (PID: $($voiceProcess.ProcessId -join ', '))" -ForegroundColor Green
} else {
    Write-Host "[ERR] voice.py is NOT running" -ForegroundColor Red
}

$dashProcess = Get-Process -Name "Atlas Dashboard" -ErrorAction SilentlyContinue
if ($dashProcess) {
    Write-Host "[OK]  Atlas Dashboard & Bar running (PID: $(($dashProcess | Select-Object -ExpandProperty Id) -join ', '))" -ForegroundColor Green
} else {
    Write-Host "[WARN] Atlas Dashboard desktop app is not open" -ForegroundColor Yellow
}

$watchdogProcess = Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%watchdog%'" | Where-Object { $_.CommandLine -match "watchdog\.(py|ps1)" }
if ($watchdogProcess) {
    Write-Host "[OK]  watchdog is running (PID: $($watchdogProcess.ProcessId -join ', '))" -ForegroundColor Green
} else {
    Write-Host "[INFO] watchdog is on standby" -ForegroundColor Gray
}

# 3. Core API Health
try {
    $response = Invoke-RestMethod -Uri "http://127.0.0.1:9120/api/health" -Method Get -TimeoutSec 5
    if ($response.ok -eq $true) {
        Write-Host "[OK]  Core API is responding (/api/health ok)" -ForegroundColor Green
    } else {
        Write-Host "[ERR] Core API returned unknown status" -ForegroundColor Red
    }
} catch {
    Write-Host "[ERR] Core API is down ($($_.Exception.Message))" -ForegroundColor Red
}

# 4. Weekly Backup Age
$backupDir = "D:\Atlas\backups\weekly"
if (Test-Path $backupDir) {
    $lastBackup = Get-ChildItem -Path $backupDir -Filter "*.zip" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($lastBackup) {
        $age = (Get-Date) - $lastBackup.LastWriteTime
        if ($age.TotalDays -lt 8) {
            Write-Host "[OK]  Last weekly backup is fresh ($([math]::Round($age.TotalDays, 1)) days old)" -ForegroundColor Green
        } else {
            Write-Host "[ERR] Last weekly backup is old ($([math]::Round($age.TotalDays, 1)) days old)" -ForegroundColor Red
        }
    } else {
        Write-Host "[ERR] No weekly backups found in $backupDir" -ForegroundColor Red
    }
} else {
    Write-Host "[ERR] Weekly backup directory $backupDir not found" -ForegroundColor Red
}

# 5. Ingest Status
$ingestHold = "D:\Atlas\projects\atlas-build\supervisor\ingest.hold"
$ingestComplete = "D:\Atlas\projects\atlas-build\ingest.complete"
$ingestStateFile = "D:\Atlas\knowledge-ingest\state.json"
if (Test-Path $ingestHold) {
    Write-Host "[WARN] Ingest is ON HOLD (ingest.hold exists)" -ForegroundColor Yellow
} elseif (Test-Path $ingestComplete) {
    Write-Host "[OK]  Ingest is COMPLETE (ingest.complete exists)" -ForegroundColor Green
} else {
    $ingestProc = Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%ingest.py%'" | Where-Object { $_.CommandLine -match "python(w)?\.exe.*ingest\.py" }
    if ($ingestProc) {
        Write-Host "[OK]  Ingest is currently RUNNING" -ForegroundColor Green
    } elseif (Test-Path $ingestStateFile) {
        $ingState = Get-Content $ingestStateFile -Raw | ConvertFrom-Json
        $vidCount = if ($ingState.videos) { ($ingState.videos.PSObject.Properties | Measure-Object).Count } else { 0 }
        Write-Host "[OK]  Ingest ready on-demand ($vidCount distilled videos in state.json)" -ForegroundColor Green
    } else {
        Write-Host "[ERR] Ingest is neither complete, on hold, nor running" -ForegroundColor Red
    }
}

# 6. Disk Space
$disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='D:'"
if ($disk) {
    $freeGB = [math]::Round($disk.FreeSpace / 1GB, 2)
    if ($freeGB -gt 10) {
        Write-Host "[OK]  Disk space is healthy ($freeGB GB free)" -ForegroundColor Green
    } else {
        Write-Host "[ERR] Disk space is low ($freeGB GB free)" -ForegroundColor Red
    }
}

# 7. Repair / Guardian Status
$repairFile = "D:\Atlas\atlas-core\data\repair-status.json"
$guardianFile = "D:\Atlas\guardian\guardian-status.json"
if (Test-Path $repairFile) {
    $repairData = Get-Content $repairFile -Raw | ConvertFrom-Json
    Write-Host "[OK]  Atlas Repair status: $($repairData.event) (last event: $($repairData.at))" -ForegroundColor Green
} elseif (Test-Path $guardianFile) {
    $guardianData = Get-Content $guardianFile | ConvertFrom-Json
    if ($guardianData.ts) {
        try {
            $tsDate = [datetime]$guardianData.ts
            $age = (Get-Date) - $tsDate
            if ($age.TotalMinutes -lt 10 -and $guardianData.guardian -ne "offline") {
                Write-Host "[OK]  Guardian is ACTIVE ($([math]::Round($age.TotalMinutes, 1)) mins ago)" -ForegroundColor Green
            } else {
                Write-Host "[ERR] Guardian is OFFLINE (last seen $([math]::Round($age.TotalMinutes, 1)) mins ago)" -ForegroundColor Red
            }
        } catch {
            Write-Host "[ERR] Guardian status.json ts parse error" -ForegroundColor Red
        }
    } else {
        Write-Host "[ERR] Guardian status.json missing ts field" -ForegroundColor Red
    }
} else {
    Write-Host "[ERR] Repair/Guardian status not found" -ForegroundColor Red
}