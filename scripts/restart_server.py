import subprocess
import time
import urllib.request
import json
import os
import sys

def restart():
    # Kill old server process
    ps_cmd = 'Get-CimInstance Win32_Process -Filter "CommandLine LIKE \'%atlas-core\\\\server.py%\'" | Where-Object { $_.CommandLine -match "python(w)?\\.exe.*atlas-core[\\\\/]server\\.py" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "Stopped PID" $_.ProcessId }'
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd])
    time.sleep(1.5)

    # Start new server
    python = sys.executable
    log_dir = "D:/Atlas/logs"
    out_log = open(os.path.join(log_dir, "atlas-core-startup.log"), "a", encoding="utf-8")
    err_log = open(os.path.join(log_dir, "atlas-core-error.log"), "a", encoding="utf-8")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | 0x00000008 | 0x00000200 # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        [python, "-u", "D:/Atlas/atlas-core/server.py"],
        cwd="D:/Atlas/atlas-core",
        stdout=out_log,
        stderr=err_log,
        creationflags=creationflags
    )
    print("Started new server PID:", proc.pid)

    for i in range(15):
        time.sleep(1)
        try:
            with urllib.request.urlopen("http://127.0.0.1:9120/api/health", timeout=2) as r:
                data = json.load(r)
                print("Server online, health:", data)
                return True
        except Exception:
            pass
    print("Server failed to respond to health check.")
    return False

if __name__ == "__main__":
    restart()
