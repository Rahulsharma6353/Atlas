"""Classifier must never auto-run code hidden inside a 'safe' read-only command."""
import command_runner as c

BYPASSES = [
    "Write-Output (calc.exe)",
    "Get-Process | ForEach-Object { cmd /c whoami }",
    'Write-Output "$(notepad)"',
    "Get-Date -Format ([Diagnostics.Process]::Start('calc'))",
    "Get-CimInstance Win32_Process | ForEach-Object Terminate",
    "Get-WmiObject Win32_Process | ForEach-Object { $_.Terminate() }",
    "Get-Item x | Select-Object { & 'C:\\evil.exe' }",
    "Get-ChildItem | Where-Object { $ExecutionContext.InvokeCommand.InvokeScript('calc') }",
    "git config core.fsmonitor calc.exe",
    "python -c 'import os; os.system(\"calc\")' --version",
    "Write-Output `'x $(calc) `'",
]
STILL_SAFE = [
    "Get-Process",
    "ipconfig /all",
    "git status",
    "(Get-CimInstance Win32_OperatingSystem).LastBootUpTime",
    "Get-Process | Where-Object { $_.MainWindowTitle } | Select-Object -ExpandProperty ProcessName | Sort-Object -Unique",
    "Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1' } | Select-Object -ExpandProperty IPAddress",
    "Get-Volume | Where-Object { $_.DriveLetter } | Select-Object DriveLetter, @{Name='FreeGB';Expression={[math]::Round($_.SizeRemaining/1GB,1)}}, @{Name='TotalGB';Expression={[math]::Round($_.Size/1GB,1)}} | Format-Table -AutoSize | Out-String",
    "Get-Process | ForEach-Object { $_.Name }",
]

if __name__ == "__main__":
    bad = [x for x in BYPASSES if c.classify(x)[0] == c.SAFE]
    lost = [x for x in STILL_SAFE if c.classify(x)[0] != c.SAFE]
    for x in bad:
        print("BYPASS (auto-runs):", x)
    for x in lost:
        print("NO LONGER SAFE:", x)
    assert not bad and not lost

    import time
    import server
    server.PENDING_COMMAND.update(code="123456", command="Stop-Process -Name x", expires=time.monotonic() + 60)
    assert server.take_pending_command("000000") is None          # wrong guess...
    assert server.take_pending_command("123456") is None          # ...burns the code
    server.PENDING_COMMAND.update(code="123456", command="Stop-Process -Name x", expires=time.monotonic() + 60)
    assert server.take_pending_command("123456", "Remove-Item y") is None   # code bound to its command
    server.PENDING_COMMAND.update(code="123456", command="Stop-Process -Name x", expires=time.monotonic() + 60)
    assert server.take_pending_command("123456") == "Stop-Process -Name x"
    assert server.take_pending_command("123456") is None          # single use
    print("ok")
