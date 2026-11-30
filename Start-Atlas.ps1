$ErrorActionPreference = 'Stop'
$Root = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$Url = 'http://127.0.0.1:9120/'
$Health = 'http://127.0.0.1:9120/api/health'

if ($args.Count -gt 0 -and $args[0] -eq 'chat') {
    Set-Location $Root
    $CodexCmd = Get-Command codex -ErrorAction SilentlyContinue
    $CodexExe = if ($CodexCmd) { $CodexCmd.Source } else {
        Get-ChildItem "$env:LOCALAPPDATA\OpenAI\Codex\bin\*\codex.exe" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
    if (-not $CodexExe) { throw "codex.exe not found on PATH or in $env:LOCALAPPDATA\OpenAI\Codex\bin" }
    & $CodexExe
    exit $LASTEXITCODE
}

function Test-AtlasReady {
    try {
        $response = Invoke-RestMethod -Uri $Health -TimeoutSec 2
        return $response.service -eq 'atlas-core'
    } catch { return $false }
}

if (-not (Test-AtlasReady)) {
    $Python = (Get-Command python -ErrorAction Stop).Source
    $Log = "$Root\logs\atlas-core-startup.log"
    $ErrorLog = "$Root\logs\atlas-core-error.log"
    Start-Process -FilePath $Python -ArgumentList @('-u', "$Root\atlas-core\server.py") -WorkingDirectory "$Root\atlas-core" -WindowStyle Hidden -RedirectStandardOutput $Log -RedirectStandardError $ErrorLog
    $ready = $false
    for ($i=0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 300
        if (Test-AtlasReady) { $ready = $true; break }
    }
    if (-not $ready) { throw "Atlas did not start. Check $ErrorLog" }
}

Start-Process $Url
