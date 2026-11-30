from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(r"D:\Atlas")
G = ROOT / "guardian"
LOGS = G / "logs"
SNAPS = G / "snapshots"
LKG = G / "last-known-good"
STATUS = G / "guardian-status.json"
HUD_STATUS = ROOT / "atlas-dashboard" / "guardian-status.json"
HISTORY = G / "repair-history.jsonl"
POLICY = G / "repair-policy.json"
PIDFILE = G / "guardian.pid"

VOICE_DIR = ROOT / "voice-live"
VOICE_PY = VOICE_DIR / "atlas_voice.py"
VOICE_PYTHON = VOICE_DIR / ".venv" / "Scripts" / "python.exe"
VOICE_ENV = VOICE_DIR / ".env"
VOICE_LOG_CANDIDATES = [
    ROOT / "atlas-dashboard" / "voice-runtime.log",
    LOGS / "voice-restart.log",
]

HERMES_HOME = ROOT / "home"
HERMES_CONFIG = HERMES_HOME / "config.yaml"
HERMES_PYTHON = Path(r"C:\Users\User\AppData\Local\hermes\hermes-agent\venv\Scripts\python.exe")
UV_PYTHON = Path(r"C:\Users\User\AppData\Roaming\uv\python\cpython-3.11-windows-x86_64-none\python.exe")

DASH = ROOT / "atlas-dashboard"
LIFECYCLE = DASH / "lifecycle.py"
CONSOLE = DASH / "console_server.py"
TELEMETRY = DASH / "telemetry.py"
HUD_HTML = DASH / "index.html"
ELECTRON_EXE = DASH / "app" / "Atlas Dashboard.exe"
ELECTRON_MAIN = DASH / "app" / "resources" / "app" / "main.cjs"

OBSIDIAN = ROOT / "Obsidian" / "Vault"
ATLAS_NOTE = OBSIDIAN / "Atlas" / "Atlas.md"
MEMORY_PLUGIN = HERMES_HOME / "plugins" / "obsidian-fast-context" / "__init__.py"

STARTUP = ROOT / "startup"
ANTIGRAVITY_KEEPALIVE = STARTUP / "keep-antigravity-alive.ps1"
ANTIGRAVITY_TASK = "Atlas Antigravity Background"
ANTIGRAVITY_EXE = Path(r"C:\Users\User\AppData\Local\Programs\Antigravity IDE\Antigravity IDE.exe")

BACKUP_SCRIPT = ROOT / "backup-system" / "weekly-backup.ps1"
BACKUP_TASK = "Atlas Weekly Backup"

CHECK_DEFAULT = 15
SLOW_PROBE_EVERY = 300
EXTERNAL_QUOTA_MARKERS = (
    "exceeded your current quota",
    "resource_exhausted",
    "quota exceeded",
)
TRANSIENT_MARKERS = (
    "connection reset",
    "connection closed",
    "timed out",
    "websocket",
    "temporarily unavailable",
)

DEFAULT_POLICY = {
    "enabled": True,
    "autonomous_deep_repair": True,
    "check_interval_seconds": 15,
    "simple_restart_attempts": 2,
    "deep_repair_cooldown_seconds": 600,
    "minimum_free_disk_gb": 5,
    "ensure_electron_ui": False,
    "repair_weekly_backup_task": True,
    "repair_antigravity_task": True,
    "allowed_roots": [
        r"D:\Atlas",
        r"C:\Users\User\AppData\Local\hermes\hermes-agent\venv"
    ],
    "protected_paths": [
        r"D:\Atlas\voice-live\.env",
        r"D:\Atlas\home\.env",
        r"D:\Atlas\Obsidian",
        r"D:\Atlas\Backups",
        r"D:\Atlas\models"
    ],
    "forbidden_actions": [
        "delete user data",
        "modify credentials, API keys, passwords, or tokens",
        "disable Windows security",
        "format or repartition drives",
        "reboot or shut down Windows",
        "install unknown software",
        "delete Obsidian memory",
        "delete backups",
        "change unrelated projects"
    ]
}

CRITICAL_FILES = [
    HERMES_CONFIG,
    VOICE_PY,
    LIFECYCLE,
    CONSOLE,
    TELEMETRY,
    HUD_HTML,
    ELECTRON_MAIN,
    MEMORY_PLUGIN,
    ANTIGRAVITY_KEEPALIVE,
]

def iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")

def ensure_dirs():
    for p in (G, LOGS, SNAPS, LKG):
        p.mkdir(parents=True, exist_ok=True)

def log(msg):
    ensure_dirs()
    line = f"[{iso()}] {msg}"
    with (LOGS / "guardian.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")

def history(kind, **data):
    ensure_dirs()
    with HISTORY.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": iso(), "type": kind, **data}, ensure_ascii=False) + "\n")

def write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)

def policy():
    if not POLICY.exists():
        write_json(POLICY, DEFAULT_POLICY)
        return DEFAULT_POLICY.copy()
    try:
        p = DEFAULT_POLICY.copy()
        p.update(json.loads(POLICY.read_text(encoding="utf-8")))
        return p
    except Exception:
        return DEFAULT_POLICY.copy()

def ps(script, timeout=20):
    cp = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return cp.returncode, cp.stdout.strip(), cp.stderr.strip()

def tcp(port, timeout=1.0):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False

def http_ok(url):
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return 200 <= r.status < 500
    except Exception:
        return False

def proc_contains(text):
    safe = text.replace("'", "''")
    _, out, _ = ps(
        "$p=Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        f"Where-Object {{$_.CommandLine -like '*{safe}*' -and $_.ProcessId -ne $PID}} | "
        "Select-Object -First 1 -ExpandProperty ProcessId; if($p){$p}"
    )
    return bool(out.strip())

def proc_path(path: Path):
    safe = str(path).replace("'", "''")
    _, out, _ = ps(
        "$p=Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        f"Where-Object {{$_.ExecutablePath -eq '{safe}'}} | "
        "Select-Object -First 1 -ExpandProperty ProcessId; if($p){$p}"
    )
    return bool(out.strip())

def task_exists(name):
    safe = name.replace("'", "''")
    _, out, _ = ps(
        f"$t=Get-ScheduledTask -TaskName '{safe}' -ErrorAction SilentlyContinue; if($t){{'yes'}}"
    )
    return out.strip() == "yes"

def hidden_popen(args, cwd=None, env=None, name="child.log"):
    fp = open(LOGS / name, "ab", buffering=0)
    return subprocess.Popen(
        [str(x) for x in args],
        cwd=str(cwd) if cwd else None,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=fp,
        stderr=fp,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

def wait(check, timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return True
        time.sleep(2)
    return False

def parse_env(path):
    out = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return out

def tail(path, max_chars=12000):
    try:
        return path.read_text(encoding="utf-8", errors="ignore")[-max_chars:]
    except Exception:
        return ""

def latest_voice_log():
    texts = []
    for p in VOICE_LOG_CANDIDATES:
        t = tail(p, 10000)
        if t:
            texts.append(t)
    return "\n".join(texts)[-16000:]

def free_disk_gb():
    try:
        return shutil.disk_usage(ROOT).free / (1024**3)
    except Exception:
        return 0.0

def file_basic_ok(path: Path):
    try:
        return path.exists() and path.is_file() and path.stat().st_size > 0
    except Exception:
        return False

def py_syntax_ok(path: Path, python: Path):
    if not file_basic_ok(path) or not python.exists():
        return False
    cp = subprocess.run(
        [str(python), "-m", "py_compile", str(path)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return cp.returncode == 0

def hermes_config_ok():
    if not file_basic_ok(HERMES_CONFIG):
        return False
    txt = HERMES_CONFIG.read_text(encoding="utf-8", errors="ignore").lower()
    return "antigravity" in txt and "11435" in txt

def obsidian_ok():
    return OBSIDIAN.exists() and ATLAS_NOTE.exists()

def memory_plugin_ok():
    return file_basic_ok(MEMORY_PLUGIN)

def voice_files_ok():
    return file_basic_ok(VOICE_PY) and VOICE_PYTHON.exists() and VOICE_ENV.exists()

def dashboard_files_ok():
    return all(file_basic_ok(p) for p in [LIFECYCLE, CONSOLE, TELEMETRY, HUD_HTML, ELECTRON_MAIN])

def slow_voice_dependency_probe():
    if not VOICE_PYTHON.exists():
        return False, "voice python missing"
    code = (
        "import importlib.util as u; "
        "mods=['httpx','sounddevice','dotenv','google.genai']; "
        "missing=[m for m in mods if u.find_spec(m) is None]; "
        "print(','.join(missing))"
    )
    cp = subprocess.run(
        [str(VOICE_PYTHON), "-c", code],
        capture_output=True, text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    missing = cp.stdout.strip()
    return cp.returncode == 0 and not missing, missing

def slow_audio_device_probe():
    if not VOICE_PYTHON.exists():
        return False, "voice python missing"
    code = (
        "import sounddevice as sd; "
        "i=sd.query_devices(kind='input'); o=sd.query_devices(kind='output'); "
        "print(i['name']); print(o['name'])"
    )
    cp = subprocess.run(
        [str(VOICE_PYTHON), "-c", code],
        capture_output=True, text=True, timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return cp.returncode == 0, (cp.stdout + cp.stderr)[-1000:]

def subsystem_states(last_slow):
    vlog = latest_voice_log().lower()
    quota = any(m in vlog for m in EXTERNAL_QUOTA_MARKERS)
    transient = any(m in vlog for m in TRANSIENT_MARKERS)

    states = {
        "hermes_gateway": {"healthy": tcp(8642), "kind": "core"},
        "antigravity": {"healthy": tcp(11435), "kind": "core"},
        "hud_backend": {"healthy": http_ok("http://127.0.0.1:4173/api/health"), "kind": "core"},
        "hermes_dashboard": {"healthy": http_ok("http://127.0.0.1:9119/api/health"), "kind": "core"},
        "voice_runtime": {"healthy": proc_contains(str(VOICE_PY)), "kind": "core"},
        "electron_app": {"healthy": proc_path(ELECTRON_EXE), "kind": "ui"},
        "hermes_config": {"healthy": hermes_config_ok(), "kind": "config"},
        "voice_files": {"healthy": voice_files_ok(), "kind": "config"},
        "dashboard_files": {"healthy": dashboard_files_ok(), "kind": "config"},
        "obsidian_vault": {"healthy": obsidian_ok(), "kind": "data"},
        "memory_plugin": {"healthy": memory_plugin_ok(), "kind": "config"},
        "antigravity_task": {"healthy": task_exists(ANTIGRAVITY_TASK), "kind": "task"},
        "weekly_backup_task": {"healthy": task_exists(BACKUP_TASK), "kind": "task"},
        "disk_space": {"healthy": free_disk_gb() >= float(policy().get("minimum_free_disk_gb", 5)), "kind": "resource",
                       "free_gb": round(free_disk_gb(), 2)},
        "gemini_live": {
            "healthy": proc_contains(str(VOICE_PY)) and not quota,
            "kind": "external" if quota else "voice",
            "external_quota": quota,
            "transient_error_seen": transient,
        },
        "microphone": {
            "healthy": bool(last_slow.get("audio_ok", True)),
            "kind": "hardware",
            "detail": last_slow.get("audio_detail", ""),
        },
        "voice_dependencies": {
            "healthy": bool(last_slow.get("deps_ok", True)),
            "kind": "dependency",
            "detail": last_slow.get("deps_detail", ""),
        },
    }
    return states

def restart_hermes():
    if tcp(8642):
        return True
    if not HERMES_PYTHON.exists():
        return False
    env = os.environ.copy()
    env["HERMES_HOME"] = str(HERMES_HOME)
    for k in ("ELECTRON_RUN_AS_NODE", "NODE_OPTIONS", "HERMES_DESKTOP", "HERMES_PROFILE",
              "HERMES_WEB_DIST", "HERMES_SERVE_HEADLESS"):
        env.pop(k, None)
    hidden_popen(
        [HERMES_PYTHON, "-m", "hermes_cli.main", "gateway", "run"],
        cwd=HERMES_HOME, env=env, name="hermes-restart.log"
    )
    return wait(lambda: tcp(8642), 45)

def ensure_antigravity_task():
    if task_exists(ANTIGRAVITY_TASK):
        return True
    if not ANTIGRAVITY_KEEPALIVE.exists():
        return False
    script = str(ANTIGRAVITY_KEEPALIVE).replace("'", "''")
    cmd = (
        "$a=New-ScheduledTaskAction -Execute 'powershell.exe' "
        f"-Argument '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File \"{script}\"'; "
        "$t=New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
        "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-StartWhenAvailable -MultipleInstances IgnoreNew; "
        f"Register-ScheduledTask -TaskName '{ANTIGRAVITY_TASK}' -Action $a -Trigger $t -Settings $s -Force | Out-Null"
    )
    code, _, _ = ps(cmd)
    return code == 0 and task_exists(ANTIGRAVITY_TASK)

def restart_antigravity():
    if tcp(11435):
        return True
    ensure_antigravity_task()
    ps(f"Start-ScheduledTask -TaskName '{ANTIGRAVITY_TASK}' -ErrorAction SilentlyContinue")
    if wait(lambda: tcp(11435), 30):
        return True
    if ANTIGRAVITY_EXE.exists():
        ps(f"Start-Process -FilePath '{str(ANTIGRAVITY_EXE).replace(chr(39), chr(39)*2)}' -WindowStyle Minimized")
    return wait(lambda: tcp(11435), 30)

def restart_dashboard():
    if http_ok("http://127.0.0.1:4173/api/health") and http_ok("http://127.0.0.1:9119/api/health"):
        return True
    py = UV_PYTHON if UV_PYTHON.exists() else HERMES_PYTHON
    if not py.exists() or not LIFECYCLE.exists():
        return False
    hidden_popen([py, LIFECYCLE, "--always"], cwd=DASH, env=os.environ.copy(), name="dashboard-restart.log")
    return wait(lambda: http_ok("http://127.0.0.1:4173/api/health") and http_ok("http://127.0.0.1:9119/api/health"), 45)

def restart_voice():
    if proc_contains(str(VOICE_PY)):
        return True
    if not VOICE_PYTHON.exists() or not VOICE_PY.exists():
        return False
    hidden_popen([VOICE_PYTHON, VOICE_PY], cwd=VOICE_DIR, env=os.environ.copy(), name="voice-restart.log")
    return wait(lambda: proc_contains(str(VOICE_PY)), 25)

def restart_electron():
    if proc_path(ELECTRON_EXE):
        return True
    if not ELECTRON_EXE.exists():
        return False
    ps(f"Start-Process -FilePath '{str(ELECTRON_EXE).replace(chr(39), chr(39)*2)}'")
    return wait(lambda: proc_path(ELECTRON_EXE), 20)

def ensure_backup_task():
    if task_exists(BACKUP_TASK):
        return True
    if not BACKUP_SCRIPT.exists():
        return False
    safe = str(BACKUP_SCRIPT).replace("'", "''")
    cmd = (
        f"schtasks /Create /TN '{BACKUP_TASK}' "
        f"/TR 'powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File \"{safe}\"' "
        "/SC WEEKLY /D SUN /ST 03:00 /F"
    )
    code, _, _ = ps(cmd)
    return code == 0 and task_exists(BACKUP_TASK)

def copy_lkg(src: Path):
    if not src.exists() or not src.is_file():
        return
    try:
        rel = src.relative_to(ROOT)
    except Exception:
        return
    out = LKG / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.exists():
        shutil.copy2(src, out)

def seed_lkg():
    for p in CRITICAL_FILES:
        copy_lkg(p)

def restore_lkg(path: Path):
    try:
        rel = path.relative_to(ROOT)
    except Exception:
        return False
    src = LKG / rel
    if not src.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, path)
    history("restore_last_known_good", path=str(path))
    return True

def snapshot(paths, label):
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    d = SNAPS / f"{stamp}-{label}"
    d.mkdir(parents=True, exist_ok=True)
    manifest = []
    for p in paths:
        if p.exists() and p.is_file():
            try:
                rel = p.relative_to(ROOT)
            except Exception:
                continue
            out = d / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, out)
            manifest.append({"src": str(p), "copy": str(out)})
    write_json(d / "manifest.json", manifest)
    return d

def rollback(snap):
    try:
        items = json.loads((snap / "manifest.json").read_text(encoding="utf-8"))
        for i in items:
            src, cp = Path(i["src"]), Path(i["copy"])
            if cp.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(cp, src)
        history("rollback", snapshot=str(snap))
    except Exception as e:
        log(f"Rollback error: {e}")

def simple_repair(name, pol):
    history("simple_repair_started", service=name)
    ok = False
    if name == "hermes_gateway":
        ok = restart_hermes()
    elif name == "antigravity":
        ok = restart_antigravity()
    elif name in ("hud_backend", "hermes_dashboard"):
        ok = restart_dashboard()
    elif name == "voice_runtime":
        ok = restart_voice()
    elif name == "electron_app":
        ok = restart_electron() if pol.get("ensure_electron_ui", False) else True
    elif name == "antigravity_task":
        ok = ensure_antigravity_task() if pol.get("repair_antigravity_task", True) else False
    elif name == "weekly_backup_task":
        ok = ensure_backup_task() if pol.get("repair_weekly_backup_task", True) else False
    elif name == "hermes_config":
        ok = restore_lkg(HERMES_CONFIG) and hermes_config_ok()
    elif name == "memory_plugin":
        ok = restore_lkg(MEMORY_PLUGIN) and memory_plugin_ok()
    elif name == "voice_files":
        ok = restore_lkg(VOICE_PY) and voice_files_ok()
    elif name == "dashboard_files":
        restored = False
        for p in (LIFECYCLE, CONSOLE, TELEMETRY, HUD_HTML, ELECTRON_MAIN):
            if not file_basic_ok(p):
                restored = restore_lkg(p) or restored
        ok = dashboard_files_ok()
    elif name == "gemini_live":
        # Quota/billing failures are external and should not trigger repair loops.
        vlog = latest_voice_log().lower()
        if any(m in vlog for m in EXTERNAL_QUOTA_MARKERS):
            ok = False
        else:
            ok = restart_voice()
    elif name == "disk_space":
        # Only prune Guardian's own old logs. Never delete user data/backups/models.
        cutoff = time.time() - 30 * 86400
        for p in LOGS.glob("*.log"):
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
            except Exception:
                pass
        ok = free_disk_gb() >= float(pol.get("minimum_free_disk_gb", 5))
    history("simple_repair_finished", service=name, ok=ok)
    return ok

def service_snapshot_paths(name):
    if name == "voice_runtime" or name in ("gemini_live", "voice_dependencies"):
        return [VOICE_PY]
    if name in ("hud_backend", "hermes_dashboard", "dashboard_files"):
        return [LIFECYCLE, CONSOLE, TELEMETRY, HUD_HTML, ELECTRON_MAIN]
    if name in ("hermes_gateway", "hermes_config"):
        return [HERMES_CONFIG]
    if name == "memory_plugin":
        return [MEMORY_PLUGIN]
    if name in ("antigravity", "antigravity_task"):
        return [ANTIGRAVITY_KEEPALIVE]
    return []

def deep_repair(name, pol):
    if name in ("hermes_gateway", "obsidian_vault", "microphone", "disk_space"):
        return False
    if not pol.get("autonomous_deep_repair", True):
        return False
    if not tcp(8642) and not restart_hermes():
        return False

    snap = snapshot(service_snapshot_paths(name), name)
    env = parse_env(VOICE_ENV)
    api_key = env.get("HERMES_API_KEY", "atlas-voice-local-2026")
    model = env.get("HERMES_MODEL", "atlas")
    url = env.get("HERMES_API_URL", "http://127.0.0.1:8642/v1/chat/completions")

    states = subsystem_states({"deps_ok": True, "audio_ok": True})
    context = {
        "failing": name,
        "states": states,
        "voice_log_tail": latest_voice_log()[-10000:],
        "guardian_log_tail": tail(LOGS / "guardian.log", 8000),
        "snapshot": str(snap),
    }
    system = f"""
You are Atlas Whole-System Autonomous Repair Agent.

You repair the Atlas local AI system, not arbitrary Windows software.

Failing component: {name}

Allowed root:
D:\\Atlas
You may also repair the existing Hermes Python environment only when necessary for Atlas.

PROTECTED PATHS:
{json.dumps(pol.get("protected_paths", []), indent=2)}

FORBIDDEN:
{json.dumps(pol.get("forbidden_actions", []), indent=2)}

Rules:
- Diagnose using Hermes tools.
- Make the smallest reversible repair.
- Never edit .env secrets.
- Never delete Obsidian, Backups, models, or user data.
- Never weaken security.
- Never reboot or shut down Windows.
- Never install unknown software.
- A snapshot already exists at {snap}.
- Actually execute safe repairs, not just explain them.
- Verify the repaired component.
- Before writing code, follow D:\\Atlas\\tools\\ponytail\\AGENTS.md. If the same logic already exists, change that one place instead of writing it again. Do not delete backups, snapshots, or last-known-good copies.
- If the failure is external quota, billing, no internet, hardware absence, or drive failure, do not fake a repair.
- End with exactly REPAIR_RESULT: SUCCESS or REPAIR_RESULT: FAILED.
""".strip()

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ],
        "stream": False,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-Hermes-Session-Id": "atlas-whole-system-guardian",
            "X-Hermes-Session-Key": "atlas-whole-system-guardian",
        },
        method="POST",
    )
    history("deep_repair_started", service=name, snapshot=str(snap))
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
        answer = str(data["choices"][0]["message"]["content"])
        (LOGS / f"deep-repair-{name}.log").write_text(answer, encoding="utf-8")
    except Exception as e:
        log(f"Deep repair request failed for {name}: {e}")
        rollback(snap)
        return False

    time.sleep(5)
    fresh = subsystem_states({"deps_ok": True, "audio_ok": True})
    verified = fresh.get(name, {}).get("healthy", False)
    claimed = "REPAIR_RESULT: SUCCESS" in answer

    if claimed and verified:
        history("deep_repair_finished", service=name, ok=True)
        # Refresh LKG only after verified repairs.
        for p in service_snapshot_paths(name):
            if p.exists():
                try:
                    rel = p.relative_to(ROOT)
                    out = LKG / rel
                    out.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, out)
                except Exception:
                    pass
        return True

    rollback(snap)
    history("deep_repair_finished", service=name, ok=False, rolled_back=True)
    return False

def lock():
    ensure_dirs()
    if PIDFILE.exists():
        try:
            pid = int(PIDFILE.read_text().strip())
            _, out, _ = ps(f"if(Get-Process -Id {pid} -ErrorAction SilentlyContinue){{'alive'}}")
            if out.strip() == "alive":
                return False
        except Exception:
            pass
    PIDFILE.write_text(str(os.getpid()), encoding="utf-8")
    return True

def main():
    ensure_dirs()
    if not POLICY.exists():
        write_json(POLICY, DEFAULT_POLICY)
    if not lock():
        return

    seed_lkg()
    log("Atlas Whole-System Guardian started.")
    time.sleep(20)

    failures = {}
    attempts = {}
    last_deep = {}
    last_slow = 0.0
    slow = {"deps_ok": True, "deps_detail": "", "audio_ok": True, "audio_detail": ""}

    while True:
        pol = policy()
        if not pol.get("enabled", True):
            time.sleep(max(5, int(pol.get("check_interval_seconds", CHECK_DEFAULT))))
            continue

        if time.time() - last_slow >= SLOW_PROBE_EVERY:
            deps_ok, deps_detail = slow_voice_dependency_probe()
            audio_ok, audio_detail = slow_audio_device_probe()
            slow = {
                "deps_ok": deps_ok,
                "deps_detail": deps_detail,
                "audio_ok": audio_ok,
                "audio_detail": audio_detail,
            }
            last_slow = time.time()

        states = subsystem_states(slow)
        check_seconds = max(5, int(pol.get("check_interval_seconds", CHECK_DEFAULT)))

        for name, st in states.items():
            healthy = bool(st.get("healthy"))
            kind = st.get("kind", "unknown")

            # UI is allowed to be intentionally closed.
            if name == "electron_app" and not pol.get("ensure_electron_ui", False):
                continue

            # Protected data/hardware/external failures are detected but not blindly modified.
            if name == "obsidian_vault":
                if not healthy:
                    log("Obsidian vault unavailable. Protected data fault; no automatic recreation.")
                continue
            if name == "microphone":
                if not healthy:
                    log("Microphone probe failed. Hardware/device fault; no destructive repair.")
                continue
            if name == "gemini_live" and st.get("external_quota"):
                log("Gemini Live quota/billing fault detected. External dependency; repair loop suppressed.")
                continue

            if healthy:
                failures[name] = 0
                attempts[name] = 0
                continue

            failures[name] = failures.get(name, 0) + 1
            log(f"FAULT {name} kind={kind} count={failures[name]}")

            max_attempts = int(pol.get("simple_restart_attempts", 2))
            if attempts.get(name, 0) < max_attempts:
                attempts[name] = attempts.get(name, 0) + 1
                if simple_repair(name, pol):
                    failures[name] = 0
                    attempts[name] = 0
                    continue

            cooldown = int(pol.get("deep_repair_cooldown_seconds", 600))
            if time.time() - last_deep.get(name, 0) >= cooldown:
                last_deep[name] = time.time()
                if deep_repair(name, pol):
                    failures[name] = 0
                    attempts[name] = 0

        # Write live status for CLI/HUD.
        fresh = subsystem_states(slow)
        health_count = sum(1 for x in fresh.values() if x.get("healthy"))
        status = {
            "ts": iso(),
            "guardian": "armed",
            "mode": "whole_system_autorepair",
            "healthy": health_count,
            "total": len(fresh),
            "services": fresh,
            "failures": failures,
            "simple_attempts": attempts,
        }
        write_json(STATUS, status)
        try:
            write_json(HUD_STATUS, status)
        except Exception:
            pass

        time.sleep(check_seconds)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as e:
        try:
            log(f"GUARDIAN FATAL {e!r}")
        finally:
            raise
