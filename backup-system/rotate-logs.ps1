$logDir = "D:\Atlas\logs"
$daysToKeep = 30
$limitDate = (Get-Date).AddDays(-$daysToKeep)

if (Test-Path $logDir) {
    Get-ChildItem -Path $logDir -Filter "*.log" | Where-Object { $_.LastWriteTime -lt $limitDate } | Remove-Item -Force
}
