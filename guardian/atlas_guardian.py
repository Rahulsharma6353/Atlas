from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(r"D:\Atlas")
GUARDIAN = ROOT / "guardian"
LOGS = GUARDIAN / "logs"
SNAPSHOTS = GUARDIAN / "snapshots"
STATUS_FILE = GUARDIAN / "guardian-status.json"
HISTORY_FILE = GUARDIAN / "repair-history.jsonl"
LOCK_FILE = GUARDIAN / "guardian.pid"
POLICY_FILE = GUARDIAN / "repair-policy.json"

VOICE_PY = ROOT / "voice-live" / "atlas_voice.py"
VOICE_PYTHON = ROOT / "voice-live" / ".venv" / "Scripts" / "python.exe"

HERMES_PYTHON = Path(r"C:\Users\User\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe")
HERMES_HOME = ROOT / "home"

UV_PYTHON = Path(r"C:\Users\User\AppData\Roaming\uv\python\cpython-3.11-windows-x86_64-none\python.exe")
LIFECYCLE_PY = ROOT / "atlas-dashboard" / "lifecycle.py"

ANTIGRAVITY_TASK = "Atlas Antigravity Background"
ANTIGRAVITY_EXE = Path(r"C:\Users\User\AppData\Local\Programs\Antigravity IDE\Antigravity IDE.exe")

VOICE_ENV = ROOT / "voice-live" / ".env"

CHECK_SECONDS = 15
STARTUP_GRACE_SECONDS = 20
MAX_SIMPLE_ATTEMPTS = 2
MAX_SNAPSHOTS = 20

SERVICES = {
    "hermes": {"port": 8642},
    "antigravity": {"port": 11435},
    "hud_backend": {"port": 4173},
    "hermes_dashboard": {"port": 9119},
    "voice": {"process_contains": str(VOICE_PY)},
}

DEFAULT_POLICY = {
    "enabled": True,
    "autonomous_deep_repair": True,
    "check_interval_seconds": 15,
    "simple_restart_attempts": 2,
    "deep_repair_cooldown_seconds": 600,
    "allowed_roots": [
        r"D:\Atlas\voice-live",
        r"D:\Atlas\atlas-dashboard",
        r"D:\Atlas\startup",
        r"D:\Atlas\home",
    ],
    "never_modify": [
        r"D:\Atlas\voice-live\.env",
        r"D:\Atlas\home\.env",
        r"D:\Atlas\Obsidian",
        r"D:\Atlas\Backups",
        r"D:\Atlas\models",
    ],
    "forbidden_actions": [
        "delete user data",
        "modify API keys or credentials",
        "disable Windows security",
        "format or repartition drives",
        "reboot or shut down Windows",
        "install unknown software",
        "change unrelated files",
    ],
}


def now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def log(msg: str):
    LOGS.mkdir(parents=True, exist_ok=True)
    line = f"[{now_iso()}] {msg}"
    with (LOGS / "guardian.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def history(event: dict):
    event = {"ts": now_iso(), **event}
    with HISTORY_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


def atomic_json(path: Path, data: dict):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def load_policy():
    if not POLICY_FILE.exists():
        POLICY_FILE.write_text(json.dumps(DEFAULT_POLICY, indent=2), encoding="utf-8")
        return DEFAULT_POLICY.copy()
    try:
        data = json.loads(POLICY_FILE.read_text(encoding="utf-8"))
        merged = DEFAULT_POLICY.copy()
        merged.update(data)
        return merged
    except Exception:
        return DEFAULT_POLICY.copy()


def parse_env(path: Path):
    out = {}
    if not path.exists():
        return out
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#") or "=" not in raw:
            continue
        k, v = raw.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def port_open(port: int, timeout=1.0):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def hidden_flags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run_hidden(args, cwd=None, env=None, log_name="child.log"):
    LOGS.mkdir(parents=True, exist_ok=True)
    fp = open(LOGS / log_name, "ab", buffering=0)
    return subprocess.Popen(
        [str(x) for x in args],
        cwd=str(cwd) if cwd else None,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=fp,
        stderr=fp,
        creationflags=hidden_flags(),
    )


def powershell_output(script: str, timeout=15):
    cp = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=hidden_flags(),
    )
    return cp.returncode, cp.stdout.strip(), cp.stderr.strip()


def process_exists_contains(text: str):
    safe = text.replace("'", "''")
    code, out, _ = powershell_output(
        f"$p=Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        f"Where-Object {{ $_.CommandLine -like '*{safe}*' -and $_.ProcessId -ne $PID }} | "
        f"Select-Object -First 1 -ExpandProperty ProcessId; if($p){{$p}}"
    )
    return code == 0 and bool(out.strip())


def service_healthy(name: str):
    cfg = SERVICES[name]
    if "port" in cfg:
        return port_open(cfg["port"])
    return process_exists_contains(cfg["process_contains"])


def wait_healthy(name: str, seconds=35):
    end = time.time() + seconds
    while time.time() < end:
        if service_healthy(name):
            return True
        time.sleep(2)
    return False


def restart_hermes():
    if port_open(8642):
        return True
    if not HERMES_PYTHON.exists():
        log(f"Hermes interpreter missing: {HERMES_PYTHON}")
        return False
    env = os.environ.copy()
    env["HERMES_HOME"] = str(HERMES_HOME)
    for key in ("ELECTRON_RUN_AS_NODE", "NODE_OPTIONS", "HERMES_DESKTOP", "HERMES_PROFILE",
                "HERMES_WEB_DIST", "HERMES_SERVE_HEADLESS"):
        env.pop(key, None)
    log("Starting Hermes Gateway.")
    run_hidden(
        [HERMES_PYTHON, "-m", "hermes_cli.main", "gateway", "run"],
        cwd=HERMES_HOME,
        env=env,
        log_name="hermes-restart.log",
    )
    return wait_healthy("hermes", 45)


def restart_antigravity():
    if port_open(11435):
        return True
    log("Starting Antigravity background task.")
    code, _, err = powershell_output(
        f"Start-ScheduledTask -TaskName '{ANTIGRAVITY_TASK}' -ErrorAction SilentlyContinue; "
        f"Start-Sleep -Seconds 2"
    )
    if code != 0:
        log(f"Antigravity scheduled task start returned: {err}")
    if wait_healthy("antigravity", 30):
        return True
    # Fallback only if the scheduled task is missing/broken.
    if ANTIGRAVITY_EXE.exists():
        log("Antigravity task did not recover bridge. Starting IDE minimized as fallback.")
        powershell_output(
            f"Start-Process -FilePath '{str(ANTIGRAVITY_EXE).replace(chr(39), chr(39)*2)}' "
            f"-WindowStyle Minimized",
            timeout=10,
        )
    return wait_healthy("antigravity", 30)


def restart_dashboard_stack():
    if port_open(4173) and port_open(9119):
        return True
    py = UV_PYTHON if UV_PYTHON.exists() else HERMES_PYTHON
    if not py.exists() or not LIFECYCLE_PY.exists():
        log("Dashboard lifecycle launcher is missing.")
        return False
    log("Starting Atlas dashboard lifecycle.")
    run_hidden(
        [py, LIFECYCLE_PY, "--always"],
        cwd=LIFECYCLE_PY.parent,
        env=os.environ.copy(),
        log_name="dashboard-restart.log",
    )
    deadline = time.time() + 40
    while time.time() < deadline:
        if port_open(4173) and port_open(9119):
            return True
        time.sleep(2)
    return False


def restart_voice():
    if process_exists_contains(str(VOICE_PY)):
        return True
    if not VOICE_PYTHON.exists() or not VOICE_PY.exists():
        log("Voice runtime path is missing.")
        return False
    log("Starting Atlas voice runtime.")
    env = os.environ.copy()
    run_hidden(
        [VOICE_PYTHON, VOICE_PY],
        cwd=VOICE_PY.parent,
        env=env,
        log_name="voice-restart.log",
    )
    return wait_healthy("voice", 20)


def simple_repair(name: str):
    history({"type": "simple_repair_started", "service": name})
    if name == "hermes":
        ok = restart_hermes()
    elif name == "antigravity":
        ok = restart_antigravity()
    elif name in ("hud_backend", "hermes_dashboard"):
        ok = restart_dashboard_stack()
    elif name == "voice":
        ok = restart_voice()
    else:
        ok = False
    history({"type": "simple_repair_finished", "service": name, "ok": ok})
    return ok


def tail(path: Path, max_chars=8000):
    try:
        data = path.read_text(encoding="utf-8", errors="ignore")
        return data[-max_chars:]
    except Exception:
        return ""


def snapshot_for(service: str):
    sid = dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + service
    dest = SNAPSHOTS / sid
    dest.mkdir(parents=True, exist_ok=True)

    files = []
    if service == "voice":
        files = [VOICE_PY]
    elif service in ("hud_backend", "hermes_dashboard"):
        files = [
            ROOT / "atlas-dashboard" / "console_server.py",
            ROOT / "atlas-dashboard" / "lifecycle.py",
            ROOT / "atlas-dashboard" / "telemetry.py",
            ROOT / "atlas-dashboard" / "index.html",
            ROOT / "atlas-dashboard" / "app" / "resources" / "app" / "main.cjs",
        ]
    elif service == "antigravity":
        files = [ROOT / "startup" / "keep-antigravity-alive.ps1"]
    elif service == "hermes":
        files = [ROOT / "home" / "config.yaml"]

    manifest = []
    for src in files:
        if src.exists() and src.is_file():
            rel = src.relative_to(ROOT)
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
            manifest.append({"src": str(src), "backup": str(out)})

    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    prune_snapshots()
    return dest


def rollback_snapshot(snapshot: Path):
    mf = snapshot / "manifest.json"
    if not mf.exists():
        return
    try:
        manifest = json.loads(mf.read_text(encoding="utf-8"))
        for item in manifest:
            src = Path(item["src"])
            backup = Path(item["backup"])
            if backup.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup, src)
        history({"type": "rollback", "snapshot": str(snapshot)})
    except Exception as e:
        log(f"Rollback failed: {e}")


def prune_snapshots():
    if not SNAPSHOTS.exists():
        return
    dirs = sorted([p for p in SNAPSHOTS.iterdir() if p.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)
    for old in dirs[MAX_SNAPSHOTS:]:
        shutil.rmtree(old, ignore_errors=True)


def deep_repair_context(service: str):
    chunks = []
    chunks.append("Guardian service status:")
    for name in SERVICES:
        chunks.append(f"- {name}: {'HEALTHY' if service_healthy(name) else 'DOWN'}")
    if service == "voice":
        chunks.append("\nvoice-restart.log tail:\n" + tail(LOGS / "voice-restart.log"))
        chunks.append("\nHUD voice-runtime.log tail:\n" + tail(ROOT / "atlas-dashboard" / "voice-runtime.log"))
    elif service in ("hud_backend", "hermes_dashboard"):
        chunks.append("\ndashboard-restart.log tail:\n" + tail(LOGS / "dashboard-restart.log"))
    elif service == "hermes":
        chunks.append("\nhermes-restart.log tail:\n" + tail(LOGS / "hermes-restart.log"))
    return "\n".join(chunks)[-12000:]


def ask_hermes_repair(service: str, snapshot: Path):
    if not port_open(8642):
        return False, "Hermes unavailable for deep repair."

    env = parse_env(VOICE_ENV)
    api_key = env.get("HERMES_API_KEY", "atlas-voice-local-2026")
    model = env.get("HERMES_MODEL", "atlas")
    url = env.get("HERMES_API_URL", "http://127.0.0.1:8642/v1/chat/completions")

    policy = load_policy()
    system = f"""
You are Atlas Autonomous Repair Agent running under the Atlas Guardian.

Repair ONLY the failing service named by the user message.

Allowed roots:
{json.dumps(policy.get("allowed_roots", []), indent=2)}

Never modify:
{json.dumps(policy.get("never_modify", []), indent=2)}

Forbidden:
{json.dumps(policy.get("forbidden_actions", []), indent=2)}

Rules:
1. Diagnose using available Hermes tools.
2. Prefer the smallest reversible fix.
3. Do not delete user data.
4. Do not touch API keys, passwords, tokens, or .env files.
5. Do not disable security controls.
6. Do not reboot/shutdown Windows.
7. Do not install unknown software.
8. Do not change unrelated projects.
9. A Guardian snapshot already exists at: {snapshot}
10. Actually execute safe repairs with your tools, do not merely describe them.
11. Verify the affected service after repair.
12. Before writing code, follow D:\\Atlas\\tools\\ponytail\\AGENTS.md. If the same logic already exists, change that one place instead of writing it again. Do not delete backups, snapshots, or last-known-good copies.
13. Finish with exactly one final line:
REPAIR_RESULT: SUCCESS
or
REPAIR_RESULT: FAILED
""".strip()

    user = f"""Failing service: {service}

Observed state:
{deep_repair_context(service)}

Autonomously diagnose and safely repair this service now."""

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-Hermes-Session-Id": "atlas-guardian",
        "X-Hermes-Session-Key": "atlas-guardian",
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
        answer = str(data["choices"][0]["message"]["content"])
        (LOGS / f"hermes-repair-{service}.log").write_text(answer, encoding="utf-8")
        return "REPAIR_RESULT: SUCCESS" in answer, answer[-2000:]
    except Exception as e:
        return False, f"Hermes repair call failed: {e}"


def deep_repair(service: str):
    if service == "hermes":
        # Hermes cannot be its own repair brain while its gateway is down.
        return False

    policy = load_policy()
    if not policy.get("autonomous_deep_repair", True):
        return False
    if not port_open(8642):
        restart_hermes()
    if not port_open(8642):
        return False

    snapshot = snapshot_for(service)
    history({"type": "deep_repair_started", "service": service, "snapshot": str(snapshot)})
    ok, summary = ask_hermes_repair(service, snapshot)
    log(f"Hermes deep repair for {service}: {summary[-800:]}")
    time.sleep(4)

    # Verify using the Guardian, not Hermes' own claim.
    healthy = service_healthy(service)
    if service in ("hud_backend", "hermes_dashboard"):
        healthy = port_open(4173) and port_open(9119)

    if ok and healthy:
        history({"type": "deep_repair_finished", "service": service, "ok": True})
        return True

    log(f"Deep repair for {service} failed verification. Rolling back snapshot.")
    rollback_snapshot(snapshot)

    # Restart restored service after rollback.
    simple_repair(service)
    healthy = service_healthy(service)
    if service in ("hud_backend", "hermes_dashboard"):
        healthy = port_open(4173) and port_open(9119)

    history({"type": "deep_repair_finished", "service": service, "ok": healthy, "rolled_back": True})
    return healthy


def acquire_lock():
    GUARDIAN.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.exists():
        try:
            old_pid = int(LOCK_FILE.read_text().strip())
            code, out, _ = powershell_output(
                f"if(Get-Process -Id {old_pid} -ErrorAction SilentlyContinue){{'alive'}}"
            )
            if out.strip() == "alive":
                return False
        except Exception:
            pass
    LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
    return True


def main():
    GUARDIAN.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    if not POLICY_FILE.exists():
        POLICY_FILE.write_text(json.dumps(DEFAULT_POLICY, indent=2), encoding="utf-8")

    if not acquire_lock():
        return

    log("Atlas Guardian started.")
    time.sleep(STARTUP_GRACE_SECONDS)

    failures = {name: 0 for name in SERVICES}
    simple_attempts = {name: 0 for name in SERVICES}
    last_deep = {name: 0.0 for name in SERVICES}

    while True:
        policy = load_policy()
        if not policy.get("enabled", True):
            atomic_json(STATUS_FILE, {
                "ts": now_iso(),
                "guardian": "paused",
                "services": {n: service_healthy(n) for n in SERVICES},
            })
            time.sleep(max(5, int(policy.get("check_interval_seconds", CHECK_SECONDS))))
            continue

        states = {name: service_healthy(name) for name in SERVICES}

        # HUD stack is one lifecycle unit.
        if not states["hud_backend"] or not states["hermes_dashboard"]:
            states["hud_backend"] = states["hermes_dashboard"] = (
                port_open(4173) and port_open(9119)
            )

        for name, healthy in states.items():
            if healthy:
                failures[name] = 0
                simple_attempts[name] = 0
                continue

            failures[name] += 1
            log(f"Detected unhealthy service: {name} (count={failures[name]}).")

            if simple_attempts[name] < int(policy.get("simple_restart_attempts", MAX_SIMPLE_ATTEMPTS)):
                simple_attempts[name] += 1
                if simple_repair(name):
                    failures[name] = 0
                    simple_attempts[name] = 0
                    states[name] = True
                    continue

            cooldown = int(policy.get("deep_repair_cooldown_seconds", 600))
            if (
                policy.get("autonomous_deep_repair", True)
                and name != "hermes"
                and time.time() - last_deep[name] >= cooldown
            ):
                last_deep[name] = time.time()
                if deep_repair(name):
                    failures[name] = 0
                    simple_attempts[name] = 0
                    states[name] = True

        atomic_json(STATUS_FILE, {
            "ts": now_iso(),
            "guardian": "armed",
            "autonomous_deep_repair": bool(policy.get("autonomous_deep_repair", True)),
            "services": {
                name: {
                    "healthy": service_healthy(name),
                    "failures": failures[name],
                    "simple_attempts": simple_attempts[name],
                }
                for name in SERVICES
            },
        })

        time.sleep(max(5, int(policy.get("check_interval_seconds", CHECK_SECONDS))))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        try:
            log(f"GUARDIAN FATAL: {exc!r}")
        finally:
            raise
