"""Atlas installed-app console backend.

Serves the HUD on 127.0.0.1:4173 and exposes only local status/control
operations for Atlas runtime services. Hermes execution remains in Hermes.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import psutil

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get("HERMES_HOME", r"D:\Atlas\home"))
VOICE_DIR = Path(r"D:\Atlas\voice-live")
VOICE_CONTROL = VOICE_DIR / "atlas_voice_control.json"
VOICE_STATUS = VOICE_DIR / "atlas_voice_status.json"
VOICE_SCRIPT = VOICE_DIR / "atlas_voice.py"
LIFECYCLE_STATUS = ROOT / "lifecycle-status.json"
HUD_STATE = ROOT / "hud-state.json"
HUD_LOG_DIR = Path(r"D:\Atlas\logs\hud")
WORKSPACE_COMMAND = ROOT / "workspace-command.json"
WORKSPACE_RUNTIME = ROOT / "workspace-runtime.json"
CONFIG_YAML = HOME / "config.yaml"
OBSIDIAN_VAULT = Path(r"D:\Atlas\Obsidian\Vault")
STARTED = time.time()
EVENTS: list[dict] = []
LAST_SERVICE_FINGERPRINT = None

try:
    from native_readonly import native_snapshot
except Exception:
    def native_snapshot():
        return {"ok": False, "error": "native_readonly unavailable"}

from telemetry import sampler


def read_json(path: Path, default=None):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data
    except Exception:
        return {} if default is None else default


def atomic_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def default_control():
    return {
        "voice_enabled": True,
        "wake_enabled": True,
        "wake_word": "Atlas",
        "followup_seconds": 12,
        "output_volume": 82,
        "privacy_mode": False,
    }


def read_control():
    data = default_control()
    loaded = read_json(VOICE_CONTROL, {})
    if isinstance(loaded, dict):
        data.update(loaded)
    return data


def write_control(patch):
    data = read_control()
    data.update(patch)
    atomic_json(VOICE_CONTROL, data)
    return data


def default_hud_state():
    return {"locked": False, "mode": "sync"}


def read_hud_state():
    data = default_hud_state()
    loaded = read_json(HUD_STATE, {})
    if isinstance(loaded, dict):
        data.update(loaded)
    return data


def write_hud_state(patch):
    data = read_hud_state()
    data.update(patch)
    atomic_json(HUD_STATE, data)
    return data


def default_workspace_runtime():
    return {
        "state": "closed",
        "mode": "browser",
        "title": "Adaptive Workspace",
        "url": "",
        "current_url": "",
        "can_go_back": False,
        "can_go_forward": False,
        "updated_at": 0,
    }


def workspace_snapshot():
    data = default_workspace_runtime()
    loaded = read_json(WORKSPACE_RUNTIME, {})
    if isinstance(loaded, dict):
        data.update(loaded)
    return data


def write_workspace_command(payload):
    current = read_json(WORKSPACE_COMMAND, {})
    try:
        seq = int(current.get("seq", 0)) + 1
    except Exception:
        seq = int(time.time() * 1000)
    data = {"seq": seq, "ts": time.time(), **payload}
    atomic_json(WORKSPACE_COMMAND, data)
    return data


def valid_web_url(value):
    try:
        parsed = urlsplit(str(value or "").strip())
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
    except Exception:
        return False


def add_event(kind, message, level="io", **extra):
    event = {
        "id": f"{time.time_ns()}",
        "ts": time.time(),
        "kind": kind,
        "message": str(message)[:500],
        "level": level,
        **extra,
    }
    EVENTS.append(event)
    del EVENTS[:-80]
    return event


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.18):
            return True
    except OSError:
        return False


def pid_for_port(port):
    try:
        for conn in psutil.net_connections(kind="inet"):
            if (
                conn.status == psutil.CONN_LISTEN
                and conn.laddr
                and conn.laddr.port == port
            ):
                return conn.pid
    except Exception:
        pass
    return None


def process_running_script(script: Path):
    target = str(script).replace("\\", "/").lower()
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmd = " ".join(proc.info.get("cmdline") or [])
            if target in cmd.replace("\\", "/").lower():
                return proc.info.get("pid")
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return None


def electron_pid():
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            if (proc.info.get("name") or "").lower() == "atlas dashboard.exe":
                return proc.info.get("pid")
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return None


def probe(url, headers=None, timeout=0.8):
    started = time.perf_counter()
    try:
        request = Request(url, headers=headers or {})
        with urlopen(request, timeout=timeout) as response:
            code = int(getattr(response, "status", 200))
        elapsed = (time.perf_counter() - started) * 1000
        return code < 500, round(elapsed, 1), code
    except Exception:
        return False, None, None


def parse_model_config():
    result = {
        "provider": "unknown",
        "model": "unknown",
        "path": str(CONFIG_YAML),
    }
    try:
        text = CONFIG_YAML.read_text(encoding="utf-8", errors="ignore")
        model_block = re.search(r"(?ms)^model:\s*\n((?:^[ \t]+.*\n?)*)", text)
        if model_block:
            block = model_block.group(1)
            m = re.search(r"(?m)^\s*default:\s*([^#\r\n]+)", block)
            p = re.search(r"(?m)^\s*provider:\s*([^#\r\n]+)", block)
            if m:
                result["model"] = m.group(1).strip().strip("'\"")
            if p:
                result["provider"] = p.group(1).strip().strip("'\"")
    except Exception:
        pass
    return result


def voice_runtime_status():
    control = read_control()
    status = read_json(VOICE_STATUS, {})
    lifecycle = read_json(LIFECYCLE_STATUS, {})
    pid = process_running_script(VOICE_SCRIPT)

    # Treat stale status as stale but keep useful last-known values.
    updated = float(status.get("updated_at") or 0)
    stale = bool(updated and time.time() - updated > 20)

    runtime = {
        "voice_enabled": bool(control.get("voice_enabled", True)),
        "wake_enabled": bool(control.get("wake_enabled", True)),
        "wake_word": str(control.get("wake_word", "Atlas")),
        "followup_seconds": float(control.get("followup_seconds", 12)),
        "output_volume": int(control.get("output_volume", 82)),
        "privacy_mode": bool(control.get("privacy_mode", False)),
        "voice_state": status.get("voice_state", "offline" if not pid else "starting"),
        "wake_state": status.get("wake_state", "standby"),
        "microphone": status.get("microphone", "unknown"),
        "gemini": status.get("gemini", "unknown"),
        "system_audio": status.get("system_audio", "unknown"),
        "screen": status.get("screen", "unknown"),
        "memory": status.get("memory", "ready" if OBSIDIAN_VAULT.exists() else "offline"),
        "last_user": status.get("last_user", ""),
        "last_atlas": status.get("last_atlas", "Standing by. Say Atlas to wake me."),
        "last_memory": status.get("last_memory", ""),
        "last_error": status.get("last_error", ""),
        "events": status.get("events", [])[-30:] if isinstance(status.get("events"), list) else [],
        "status_stale": stale,
        "pid": pid,
        "lifecycle_voice_pid": lifecycle.get("voice_pid"),
    }
    runtime.update(read_hud_state())
    return runtime


def service_status():
    model = parse_model_config()
    voice = voice_runtime_status()

    hermes_ok, hermes_ms, _ = probe(
        "http://127.0.0.1:8642/health",
        headers={"Authorization": "Bearer atlas-voice-local-2026"},
    )
    if not hermes_ok:
        hermes_ok, hermes_ms, _ = probe(
            "http://127.0.0.1:8642/v1/models",
            headers={"Authorization": "Bearer atlas-voice-local-2026"},
        )

    ag_ok, ag_ms, _ = probe("http://127.0.0.1:11435/v1/models")
    native_ok = listening(9119)
    console_ok = listening(4173)
    obsidian_ok = OBSIDIAN_VAULT.exists()
    voice_ok = bool(voice.get("pid"))

    services = {
        "hermes": {
            "ok": hermes_ok,
            "latency_ms": hermes_ms,
            "port": 8642,
            "pid": pid_for_port(8642),
            "model": model.get("model"),
            "provider": model.get("provider"),
        },
        "antigravity": {
            "ok": ag_ok,
            "latency_ms": ag_ms,
            "port": 11435,
            "pid": pid_for_port(11435),
        },
        "obsidian": {
            "ok": obsidian_ok,
            "path": str(OBSIDIAN_VAULT),
        },
        "voice": {
            "ok": voice_ok,
            "state": voice.get("voice_state"),
            "pid": voice.get("pid"),
        },
        "wake": {
            "ok": voice_ok and bool(voice.get("wake_enabled")),
            "state": voice.get("wake_state"),
            "word": voice.get("wake_word"),
        },
        "microphone": {
            "ok": voice.get("microphone") in {"ready", "hearing", "listening"},
            "state": voice.get("microphone"),
        },
        "gemini": {
            "ok": voice.get("gemini") == "connected",
            "state": voice.get("gemini"),
        },
        "system_audio": {
            "ok": voice.get("system_audio") in {"ready", "hearing"},
            "state": "paused" if voice.get("privacy_mode") else voice.get("system_audio"),
        },
        "screen": {
            "ok": voice.get("screen") in {"ready", "watching", "capturing"},
            "state": "paused" if voice.get("privacy_mode") else voice.get("screen"),
        },
        "memory": {
            "ok": obsidian_ok and voice.get("memory") not in {"error", "offline"},
            "state": voice.get("memory"),
        },
        "console": {
            "ok": console_ok,
            "port": 4173,
            "pid": os.getpid(),
        },
        "native": {
            "ok": native_ok,
            "port": 9119,
            "pid": pid_for_port(9119),
        },
        "electron": {
            "ok": bool(electron_pid()),
            "pid": electron_pid(),
        },
    }
    return services, voice


def state_snapshot():
    global LAST_SERVICE_FINGERPRINT
    machine, samples = sampler.read()
    services, runtime = service_status()

    service_bits = tuple((name, bool(data.get("ok"))) for name, data in services.items())
    if LAST_SERVICE_FINGERPRINT is not None and service_bits != LAST_SERVICE_FINGERPRINT:
        add_event("services", "Subsystem state changed", "io")
    LAST_SERVICE_FINGERPRINT = service_bits

    online = sum(1 for data in services.values() if data.get("ok"))
    total = len(services)
    net_rx = machine.get("network_rx_bps") or 0
    net_tx = machine.get("network_tx_bps") or 0
    network_mbps = (net_rx + net_tx) * 8 / 1_000_000

    return {
        "ok": True,
        "sampled_at": time.time(),
        "uptime_seconds": round(time.time() - STARTED),
        "metrics": {
            "cpu": machine.get("cpu_percent"),
            "ram": machine.get("memory_percent"),
            "disk": machine.get("disk_percent"),
            "network_mbps": network_mbps,
            "network_rx_bps": net_rx,
            "network_tx_bps": net_tx,
            "disk_read_bps": machine.get("disk_read_bps"),
            "disk_write_bps": machine.get("disk_write_bps"),
            "uptime_s": round(time.time() - STARTED),
        },
        "samples": samples,
        "services": services,
        "runtime": runtime,
        "voice_running": bool(runtime.get("pid")),
        "service_health": {
            "online": online,
            "total": total,
            "percent": round((online / total * 100) if total else 0, 1),
        },
        "workspace": workspace_snapshot(),
        "events": EVENTS[-30:],
        "paths": {
            "root": str(ROOT),
            "voice": str(VOICE_SCRIPT),
            "voice_control": str(VOICE_CONTROL),
            "voice_status": str(VOICE_STATUS),
            "obsidian": str(OBSIDIAN_VAULT),
            "hermes_home": str(HOME),
        },
    }


def hermes_sessions(db_path=None):
    db_path = Path(db_path or HOME / "state.db")
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            """SELECT id,title,model,source,started_at,last_activity_at,
            message_count,tool_call_count,input_tokens,output_tokens FROM sessions
            WHERE COALESCE(hidden,0)=0 AND COALESCE(archived,0)=0
            ORDER BY COALESCE(last_activity_at,started_at) DESC LIMIT 40"""
        ).fetchall()
        count = db.execute(
            "SELECT COUNT(*) FROM sessions WHERE COALESCE(hidden,0)=0 AND COALESCE(archived,0)=0"
        ).fetchone()[0]
    return {"session_count": count, "sessions": [dict(row) for row in rows]}


class Handler(BaseHTTPRequestHandler):
    server_version = "AtlasConsole/2.0"

    def reply(self, code, data, kind="application/json; charset=utf-8"):
        if isinstance(data, (dict, list)):
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        elif isinstance(data, str):
            body = data.encode("utf-8")
        else:
            body = data
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "connect-src 'self'; frame-src http://127.0.0.1:9119; "
            "object-src 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        hosts = {
            f"127.0.0.1:{self.server.server_port}",
            f"localhost:{self.server.server_port}",
        }
        origin = self.headers.get("Origin")
        return (
            self.headers.get("Host") in hosts
            and (not origin or origin in {"http://" + h for h in hosts})
            and self.headers.get("Sec-Fetch-Site") != "cross-site"
        )

    def read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        if not self.allowed():
            return self.reply(403, {"error": "Local same-origin access only"})
        path = urlsplit(self.path).path

        if path == "/api/health":
            return self.reply(200, {
                "ok": True,
                "service": "atlas-console",
                "pid": os.getpid(),
                "read_only": False,
            })
        if path == "/api/state":
            try:
                return self.reply(200, state_snapshot())
            except Exception as exc:
                return self.reply(503, {"ok": False, "error": str(exc)})
        if path == "/api/workspace":
            return self.reply(200, {"ok": True, **workspace_snapshot()})
        if path == "/api/native":
            return self.reply(200, native_snapshot())
        if path == "/api/live":
            try:
                data = hermes_sessions()
                data.update(state_snapshot())
                return self.reply(200, data)
            except (sqlite3.Error, OSError) as exc:
                return self.reply(503, {"ok": False, "error": str(exc)})

        assets = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/index.html": ("index.html", "text/html; charset=utf-8"),
            "/console.mjs": ("console.mjs", "text/javascript; charset=utf-8"),
            "/console.css": ("console.css", "text/css; charset=utf-8"),
        }
        if path not in assets:
            return self.reply(404, {"error": "Not found"})
        name, kind = assets[path]
        try:
            return self.reply(200, (ROOT / name).read_bytes(), kind)
        except OSError:
            return self.reply(503, {"error": "Dashboard asset unavailable"})

    def do_POST(self):
        if not self.allowed():
            return self.reply(403, {"error": "Local same-origin access only"})

        path = urlsplit(self.path).path
        body = self.read_json_body()

        if path == "/api/workspace":
            action = str(body.get("action") or "").strip().lower()
            allowed_actions = {"open", "close", "back", "forward", "reload", "stop", "home"}
            if action not in allowed_actions:
                return self.reply(400, {"ok": False, "error": "Invalid workspace action"})

            payload = {"action": action}
            if action == "open":
                url = str(body.get("url") or "").strip()
                if not valid_web_url(url):
                    return self.reply(400, {"ok": False, "error": "Only http/https URLs are allowed"})
                mode = str(body.get("mode") or "browser").strip().lower()
                if mode not in {"browser", "search", "media", "map", "docs"}:
                    mode = "browser"
                payload.update({
                    "url": url[:4096],
                    "mode": mode,
                    "title": str(body.get("title") or "Adaptive Workspace")[:180],
                })
            command = write_workspace_command(payload)
            add_event("workspace", f"Workspace {action}", "ok", mode=payload.get("mode"), title=payload.get("title"))
            return self.reply(200, {"ok": True, "command": command})

        if path == "/api/voice/toggle":
            control = read_control()
            enabled = not bool(control.get("voice_enabled", True))
            control = write_control({"voice_enabled": enabled})
            add_event("voice", "Voice runtime enabled" if enabled else "Voice runtime disabled", "ok" if enabled else "wn")
            return self.reply(200, {"ok": True, "running": enabled, "control": control})

        if path == "/api/wake/toggle":
            control = read_control()
            enabled = not bool(control.get("wake_enabled", True))
            control = write_control({"wake_enabled": enabled})
            add_event("wake", f"Wake word {'enabled' if enabled else 'disabled'}", "ok" if enabled else "wn")
            return self.reply(200, {"ok": True, "wake_enabled": enabled, "control": control})

        if path == "/api/voice/volume":
            try:
                value = max(0, min(100, int(body.get("value", 82))))
            except Exception:
                value = 82
            control = write_control({"output_volume": value})
            return self.reply(200, {"ok": True, "output_volume": value, "control": control})

        if path.startswith("/api/mode/"):
            mode = path.rsplit("/", 1)[-1]
            if mode not in {"sync", "flux", "depth", "trust"}:
                return self.reply(400, {"ok": False, "error": "Invalid mode"})
            state = write_hud_state({"mode": mode})
            return self.reply(200, {"ok": True, **state})

        if path.startswith("/api/action/"):
            action = path.rsplit("/", 1)[-1]

            if action == "link" or action == "scan":
                snap = state_snapshot()
                add_event(action, "Live subsystem scan complete", "ok")
                return self.reply(200, {"ok": True, "state": snap})

            if action == "shield":
                control = read_control()
                privacy = not bool(control.get("privacy_mode", False))
                write_control({"privacy_mode": privacy})
                add_event("shield", "Privacy mode enabled" if privacy else "Privacy mode disabled", "wn" if privacy else "ok")
                return self.reply(200, {"ok": True, "privacy_mode": privacy})

            if action == "lock":
                hud = read_hud_state()
                locked = not bool(hud.get("locked", False))
                write_hud_state({"locked": locked})
                add_event("lock", "Console locked" if locked else "Console unlocked", "wn" if locked else "ok")
                return self.reply(200, {"ok": True, "locked": locked})

            if action == "archive":
                HUD_LOG_DIR.mkdir(parents=True, exist_ok=True)
                name = "atlas-hud-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".json"
                target = HUD_LOG_DIR / name
                atomic_json(target, state_snapshot())
                add_event("archive", f"HUD snapshot saved: {name}", "ok")
                return self.reply(200, {"ok": True, "path": str(target)})

            if action == "purge":
                EVENTS.clear()
                add_event("purge", "Temporary HUD event log cleared", "ok")
                return self.reply(200, {"ok": True})

            return self.reply(404, {"ok": False, "error": "Unknown action"})

        return self.reply(404, {"ok": False, "error": "Not found"})

    def log_message(self, *args):
        pass


def make_server(port=4173):
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    add_event("startup", "Atlas console backend started", "ok")
    with make_server() as server:
        print(f"Atlas console http://127.0.0.1:{server.server_port}/ PID {os.getpid()}", flush=True)
        server.serve_forever()
