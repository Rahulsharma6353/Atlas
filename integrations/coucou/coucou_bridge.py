"""Show local Atlas task activity in Coucou; never execute or approve a task."""
import argparse
import ctypes
from ctypes import wintypes
from functools import lru_cache
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ATLAS = Path(r"D:\Atlas")
CORE = ATLAS / "atlas-core"
DATA = CORE / "data"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))
import api_security
RELAY = Path(os.environ.get("LOCALAPPDATA", "")) / "Coucou" / "bin" / "coucou-hook.exe"
STATUS = DATA / "coucou-status.json"
ACTIVITY = DATA / "activity.jsonl"


def event(name, session, **fields):
    return {"hook_event_name": name, "session_id": session, "coucou_agent": "atlas",
            "cwd": str(ATLAS), **fields}


class TaskEvents:
    """Map changed snapshots to events, without replaying an old finished task."""
    def __init__(self, prefix="task"):
        self.prefix = prefix
        self.key = None
        self.session = ""

    def update(self, task):
        state = task.get("state", "idle")
        ident = str(task.get("id", ""))
        steps = task.get("steps") or []
        running = next((s for s in steps if s.get("state") in ("running", "awaiting_approval")), {})
        key = (ident, state, running.get("action"), running.get("target"))
        if key == self.key:
            return []
        self.key = key
        active = state in ("queued", "running", "awaiting_approval", "loading", "generating")
        messages = []
        session = self.prefix + "-" + ident
        if active and session != self.session:
            if self.session:
                messages.append(event("SessionEnd", self.session))
            self.session = session
            messages.extend([event("SessionStart", session),
                             event("UserPromptSubmit", session, prompt=str(task.get("request") or task.get("prompt") or "Atlas task")[:200])])
        if active:
            if state == "awaiting_approval":
                messages.append(event("Notification", session, message="Review this task in Atlas before continuing?"))
            elif state not in ("queued",):
                messages.append(event("PreToolUse", session, tool_name=str(running.get("action") or ("Create image" if self.prefix == "image" else "Atlas task")), tool_input={}))
        elif self.session == session:
            if state == "failed":
                messages.append(event("StopFailure", session))
            else:
                messages.append(event("Stop", session, message="Task stopped" if state in ("stopped", "cancelled") else "Task complete"))
            self.session = ""
        if self.prefix == "image":
            for message in messages:
                message["coucou_agent"] = "atlas-image"
        return messages


def read_api(path):
    request = urllib.request.Request(
        "http://127.0.0.1:9120" + path,
        headers={"X-Atlas-Token": api_security.get_token(), "Host": "127.0.0.1:9120"},
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=1.5) as response:
        return json.load(response)


def entries():
    try:
        return [json.loads(line) for line in ACTIVITY.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        return []


def forward(payload):
    if not RELAY.is_file():
        return False
    try:
        result = subprocess.run([str(RELAY), "--agent", "atlas"], input=json.dumps(payload).encode(),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=2.5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@lru_cache(maxsize=1)
def user_sid():
    return subprocess.check_output(["whoami.exe", "/user", "/fo", "csv", "/nh"],
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=2).decode().strip().split(',')[-1].strip('"')


def companion_running():
    # The relay exits successfully even while Coucou is closed; check the pipe too.
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        return bool(kernel.WaitNamedPipeW("\\\\.\\pipe\\coucou-" + user_sid(), 1))
    except (OSError, subprocess.TimeoutExpired):
        return False


def pipe_owner_executable():
    """Resolve the compatible pipe server, without assuming its brand or path."""
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,
                                ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    kernel.CreateFileW.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    kernel.GetNamedPipeServerProcessId.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.ULONG)]
    kernel.GetNamedPipeServerProcessId.restype=wintypes.BOOL
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,
                                              ctypes.POINTER(wintypes.DWORD)]
    kernel.QueryFullProcessImageNameW.restype=wintypes.BOOL
    # Zero access is enough to inspect the server PID. Close the connection
    # immediately; no event, request or permission response is sent.
    handle=kernel.CreateFileW('\\\\.\\pipe\\coucou-'+user_sid(),0,3,None,3,0,None)
    if handle==ctypes.c_void_p(-1).value:
        error=ctypes.get_last_error()
        if error in (2,3):return None
        raise RuntimeError(f'Atlas pipe ownership could not be verified (Windows error {error})')
    process=None
    try:
        pid=wintypes.ULONG()
        if not kernel.GetNamedPipeServerProcessId(handle,ctypes.byref(pid)):
            raise RuntimeError('Atlas pipe ownership could not be verified')
        process=kernel.OpenProcess(0x1000,False,pid.value)
        if not process:raise RuntimeError('Atlas pipe owner executable could not be inspected')
        buffer=ctypes.create_unicode_buffer(32768);length=wintypes.DWORD(len(buffer))
        if not kernel.QueryFullProcessImageNameW(process,0,buffer,ctypes.byref(length)):
            raise RuntimeError('Atlas pipe owner executable could not be inspected')
        return Path(buffer.value)
    finally:
        if process:kernel.CloseHandle(process)
        kernel.CloseHandle(handle)


def write_status(online, connected):
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    temp = STATUS.with_suffix(".tmp")
    temp.write_text(json.dumps({"pid": os.getpid(), "at": time.time(), "atlas_online": online,
                                "companion_connected": connected, "role": "activity only"}), encoding="utf-8")
    temp.replace(STATUS)


def launch_bar(executable):
    disabled = Path(executable).resolve().parent / 'disabled.flag'
    if disabled.is_file():
        return
    # Called only on the initial explicit launch. Polling never respawns Quit.
    owner=pipe_owner_executable()
    if owner is not None:
        if os.path.normcase(str(owner.resolve()))!=os.path.normcase(str(executable.resolve())):
            raise RuntimeError(f'Atlas pipe conflict: owned by {owner}; requested {executable}')
        return
    if executable.is_file():
        subprocess.Popen([str(executable)], cwd=str(executable.parent),
                         stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def run(argv=None):
    global ATLAS, DATA, RELAY, STATUS, ACTIVITY
    parser=argparse.ArgumentParser()
    parser.add_argument("--root",type=Path,default=ATLAS)
    parser.add_argument("--bar",type=Path)
    parser.add_argument("--launch",action="store_true")
    args=parser.parse_args(argv)
    ATLAS=args.root.resolve();DATA=ATLAS/"atlas-core/data"
    STATUS=DATA/"coucou-status.json";ACTIVITY=DATA/"activity.jsonl"
    executable=args.bar or ATLAS/"app/bar/Atlas.exe"
    RELAY=executable.parent/"coucou-hook.exe"
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    mutex = kernel.CreateMutexW(None, False, "Local\\AtlasCoucouActivityBridge")
    if not mutex:
        return
    if ctypes.get_last_error() == 183:
        # A fresh explicit request may reopen a bar the user previously Quit.
        # The resident activity loop itself never does this.
        if args.launch:
            launch_bar(executable)
        kernel.CloseHandle(mutex)
        return
    if args.launch:
        launch_bar(executable)
    task_events, image_events = TaskEvents(), TaskEvents("image")
    seen = {entry.get("at") for entry in entries()}
    connected = False
    try:
        while True:
            try:
                alive = companion_running()
                if alive and not connected:
                    task_events, image_events = TaskEvents(), TaskEvents("image")
                    forward(event("SessionStart", "atlas-ready"))
                connected = alive
                task = read_api("/api/tasks/current")
                image = read_api("/api/images/status")
                online = True
                if connected:
                    for payload in task_events.update(task) + image_events.update(image):
                        forward(payload)
                recent = entries()
                for entry in recent:
                    ident = entry.get("at")
                    if ident in seen:
                        continue
                    seen.add(ident)
                    # Task and image progress are represented by their snapshots.
                    if not connected or task.get("state") in ("queued", "running", "awaiting_approval") or entry.get("kind") == "completed" or entry.get("request") == task.get("request"):
                        continue
                    session = "reply-" + str(ident)
                    forward(event("UserPromptSubmit", session, prompt=str(entry.get("request", "Atlas reply"))[:200]))
                    forward(event("StopFailure" if entry.get("kind") == "error" else "Stop", session, message="Reply ready in Atlas"))
                if len(seen) > 600:
                    seen = {entry.get("at") for entry in recent}
            except (OSError, ValueError):
                online = False
            try:
                write_status(online, connected)
            except OSError:
                pass
            time.sleep(1.5 if connected else 5)
    finally:
        kernel.CloseHandle(mutex)


if __name__ == "__main__":
    run()
