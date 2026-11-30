"""Keep Atlas's local server and microphone worker alive while Windows is running."""
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from recovery import recent_validated_backup, restore

ROOT = Path(__file__).resolve().parent
STATUS = ROOT / "data" / "repair-status.json"
LOG = ROOT.parent / "logs" / "atlas-repair.log"


def health():
    try:
        with urllib.request.urlopen("http://127.0.0.1:9120/api/health", timeout=2) as response:
            return json.load(response).get("ok") is True
    except Exception:
        return False


def voice_alive():
    try:
        state = json.loads((ROOT / "data" / "voice-status.json").read_text(encoding="utf-8"))
        import psutil
        process = psutil.Process(int(state["pid"]))
        timeout = 300 if state.get("voice_state") in ("thinking", "speaking") else (90 if state.get("voice_state") == "recognizing" else 30)
        return process.is_running() and time.time() - float(state["updated_at"]) < timeout
    except Exception:
        return False


def record(event):
    STATUS.parent.mkdir(exist_ok=True)
    event = {"at": datetime.now(timezone.utc).isoformat(), "event": event}
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(event), encoding="utf-8")
    tmp.replace(STATUS)
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event) + "\n")


def launch(script, name):
    LOG.parent.mkdir(exist_ok=True)
    with (LOG.parent / ("atlas-" + name + "-output.log")).open("a", encoding="utf-8") as output:
        subprocess.Popen([sys.executable if name == "server" else str(ROOT.parent / "voice-live" / ".venv" / "Scripts" / "python.exe"),
                          "-u", str(ROOT / script)], cwd=ROOT, stdin=subprocess.DEVNULL,
                         stdout=output, stderr=output,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0))
    record(name + " restarted")


def main():
    last_server = last_voice = 0
    voice_errors = 0
    server_errors = 0
    while True:
        now = time.monotonic()
        server_errors = server_errors + 1 if not health() else 0
        if server_errors >= 3:
            if os.environ.get("ATLAS_AUTO_RESTORE_CODE") == "1":
                backup = recent_validated_backup(ROOT.parent)
                if backup:
                    try:
                        count = restore(ROOT.parent, backup)
                        record(f"restored {count} Atlas code files after server failure")
                    except Exception as exc:
                        record("code restore failed: " + str(exc)[:200])
            server_errors = 0
        if not health() and now - last_server > 30:
            launch("server.py", "server")
            last_server = now
            time.sleep(5)
        try:
            state = json.loads((ROOT / "data" / "voice-status.json").read_text(encoding="utf-8"))
        except Exception:
            state = {}
        voice_errors = voice_errors + 1 if state.get("voice_state") == "error" else 0
        if voice_errors >= 3:
            try:
                import psutil
                psutil.Process(int(state["pid"])).terminate()
            except Exception:
                pass
        if health() and (not voice_alive() or voice_errors >= 3) and now - last_voice > 30:
            launch("voice.py", "voice")
            last_voice = now
            voice_errors = 0
        time.sleep(10)


if __name__ == "__main__":
    main()
