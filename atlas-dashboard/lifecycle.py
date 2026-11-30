"""Atlas installed-app supervisor.

Manages the local dashboard services and Atlas voice runtime without touching
Hermes agent execution. Existing listeners are never replaced. The voice
runtime is restarted when enabled and stopped only when the HUD explicitly
turns voice off.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import psutil

ROOT = Path(__file__).resolve().parent
SOURCE = Path(r"C:\Users\User\AppData\Local\hermes\hermes-agent")
DESKTOP_EXE = SOURCE / "apps/desktop/release/win-unpacked/Hermes.exe"
STATUS = ROOT / "lifecycle-status.json"

VOICE_DIR = Path(r"D:\Atlas\voice-live")
VOICE_PYTHON = VOICE_DIR / ".venv/Scripts/python.exe"
VOICE_SCRIPT = VOICE_DIR / "atlas_voice.py"
VOICE_CONTROL = VOICE_DIR / "atlas_voice_control.json"
VOICE_STATUS = VOICE_DIR / "atlas_voice_status.json"
VOICE_LOG = ROOT / "voice-runtime.log"


def norm(value):
    return str(value or "").replace("\\", "/").lower()


def is_desktop(info):
    return norm(info.get("exe")) == norm(DESKTOP_EXE)


def child_env(base=None):
    env = dict(os.environ if base is None else base)
    for key in (
        "HERMES_DESKTOP",
        "HERMES_WEB_DIST",
        "HERMES_SERVE_HEADLESS",
        "HERMES_PROFILE",
    ):
        env.pop(key, None)
    env["HERMES_HOME"] = r"D:/Atlas/home"
    return env


def voice_env():
    env = child_env()
    env["PYTHONUNBUFFERED"] = "1"
    env["ATLAS_VOICE_CONTROL"] = str(VOICE_CONTROL)
    env["ATLAS_VOICE_STATUS"] = str(VOICE_STATUS)
    env.setdefault("WAKE_WORD", "Atlas")
    env.setdefault("WAKE_ENABLED", "true")
    return env


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def read_control():
    default = {
        "voice_enabled": True,
        "wake_enabled": True,
        "wake_word": "Atlas",
        "followup_seconds": 12,
        "output_volume": 82,
        "privacy_mode": False,
    }
    try:
        if VOICE_CONTROL.exists():
            loaded = json.loads(VOICE_CONTROL.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                default.update(loaded)
    except Exception:
        pass
    return default


def process_running_script(script: Path):
    target = norm(script)
    for proc in psutil.process_iter(["pid", "cmdline", "exe"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or [])
            if target in norm(cmd):
                return proc.info.get("pid")
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return None


def terminate_managed(proc):
    if not proc or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def atomic_json(path: Path, data):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temp.replace(path)


def run(once=False):
    lock = socket.socket()
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        lock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        lock.bind(("127.0.0.1", 4174))
        lock.listen(1)
    except OSError:
        return

    children = {}
    last_attempt = {}
    generation = 0

    while True:
        desktop = any(
            is_desktop(p.info)
            for p in psutil.process_iter(["exe"])
        )

        control = read_control()
        voice_enabled = bool(control.get("voice_enabled", True))

        if desktop or once or "--always" in sys.argv:
            fixed_services = [
                (
                    "console",
                    4173,
                    [sys.executable, str(ROOT / "console_server.py")],
                    ROOT,
                    child_env(),
                    ROOT / "console-runtime.log",
                ),
                (
                    "native",
                    9119,
                    [
                        str(SOURCE / "venv/Scripts/hermes.exe"),
                        "dashboard",
                        "--skip-build",
                        "--no-open",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        "9119",
                    ],
                    SOURCE,
                    child_env(),
                    ROOT / "native-runtime.log",
                ),
            ]

            for name, port, command, cwd, env, logfile in fixed_services:
                if (
                    not listening(port)
                    and time.monotonic() - last_attempt.get(name, -999) > 20
                ):
                    last_attempt[name] = time.monotonic()
                    with logfile.open("ab") as log:
                        children[name] = subprocess.Popen(
                            command,
                            cwd=cwd,
                            env=env,
                            stdin=subprocess.DEVNULL,
                            stdout=log,
                            stderr=log,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )

            existing_voice_pid = process_running_script(VOICE_SCRIPT)
            managed_voice = children.get("voice")
            managed_voice_running = bool(
                managed_voice and managed_voice.poll() is None
            )

            if voice_enabled:
                if (
                    not existing_voice_pid
                    and VOICE_PYTHON.exists()
                    and VOICE_SCRIPT.exists()
                    and time.monotonic() - last_attempt.get("voice", -999) > 10
                ):
                    last_attempt["voice"] = time.monotonic()
                    with VOICE_LOG.open("ab") as log:
                        children["voice"] = subprocess.Popen(
                            [str(VOICE_PYTHON), "-u", str(VOICE_SCRIPT)],
                            cwd=VOICE_DIR,
                            env=voice_env(),
                            stdin=subprocess.DEVNULL,
                            stdout=log,
                            stderr=log,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
            else:
                # Only stop the process if this supervisor started it.
                if managed_voice_running:
                    terminate_managed(managed_voice)
                    children.pop("voice", None)

        generation += 1
        voice_pid = process_running_script(VOICE_SCRIPT)

        status = {
            "pid": os.getpid(),
            "updated_at": time.time(),
            "desktop_open": desktop,
            "poll_seconds": 5,
            "console_listening": listening(4173),
            "native_listening": listening(9119),
            "voice_enabled": voice_enabled,
            "voice_running": bool(voice_pid),
            "voice_pid": voice_pid,
            "voice_python": str(VOICE_PYTHON),
            "voice_script": str(VOICE_SCRIPT),
            "managed_children": {
                k: p.pid
                for k, p in children.items()
                if p.poll() is None
            },
            "generation": generation,
            "policy": (
                "Keep dashboard services alive; manage only Atlas voice; "
                "never stop Hermes agents"
            ),
        }
        atomic_json(STATUS, status)

        if once:
            return
        time.sleep(5)


if __name__ == "__main__":
    run("--once" in sys.argv)
