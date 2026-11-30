Write-Host "=== ATLAS WHOLE SYSTEM GUARDIAN ===" -ForegroundColor Cyan
Get-ScheduledTask -TaskName "Atlas Whole System Guardian" -ErrorAction SilentlyContinue |
  Select-Object TaskName,State

Write-Host "`n=== LIVE STATUS ===" -ForegroundColor Cyan
if (Test-Path "D:\Atlas\guardian\guardian-status.json") {
  $s = Get-Content "D:\Atlas\guardian\guardian-status.json" -Raw | ConvertFrom-Json
  Write-Host ("Health: {0}/{1}" -f $s.healthy,$s.total)
  $s.services.PSObject.Properties | ForEach-Object {
    [PSCustomObject]@{
      Component = $_.Name
      Healthy   = $_.Value.healthy
      Kind      = $_.Value.kind
      Detail    = if ($_.Value.detail) { $_.Value.detail } elseif ($_.Value.free_gb) { "$($_.Value.free_gb) GB free" } else { "" }
    }
  } | Format-Table -AutoSize
} else {
  Write-Host "No status file yet. Wait ~25 seconds."
}

Write-Host "`n=== LAST REPAIRS ===" -ForegroundColor Cyan
if (Test-Path "D:\Atlas\guardian\repair-history.jsonl") {
  Get-Content "D:\Atlas\guardian\repair-history.jsonl" -Tail 12
}

Write-Host "`n=== LAST GUARDIAN EVENTS ===" -ForegroundColor Cyan
if (Test-Path "D:\Atlas\guardian\logs\guardian.log") {
  Get-Content "D:\Atlas\guardian\logs\guardian.log" -Tail 20
}
