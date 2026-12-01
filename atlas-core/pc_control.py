"""PC control and desktop helper for Atlas: safe app launching, window management, and clipboard utilities."""
import ctypes
import os
import re
import shutil
import subprocess
from pathlib import Path

# Safe predefined applications allowed for system launch
ALLOWED_APPS = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "downloads": ["explorer.exe", str(Path.home() / "Downloads")],
    "documents": ["explorer.exe", str(Path.home() / "Documents")],
    "cmd": ["cmd.exe"],
    "terminal": ["wt.exe"],
    "paint": ["mspaint.exe"],
    "mspaint": ["mspaint.exe"],
    "taskmgr": ["taskmgr.exe"],
    "task manager": ["taskmgr.exe"],
    "obsidian": ["Obsidian.exe"],
    "code": ["code.cmd"],
    "vscode": ["code.cmd"],
    "chrome": ["chrome.exe"],
    "browser": ["chrome.exe"]
}


def _find_app_path(executable_name):
    """Locate executable via PATH or standard Windows installation locations without deep drive scans."""
    found = shutil.which(executable_name)
    if found:
        return found

    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    prog = Path(os.environ.get("ProgramFiles", "C:\\Program Files"))
    prog86 = Path(os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)"))
    sys32 = Path("C:\\Windows\\System32")

    known_locations = [
        sys32 / executable_name,
        Path("C:\\Windows") / executable_name,
        local_app / "Programs" / "Obsidian" / executable_name,
        local_app / "Programs" / "Microsoft VS Code" / "bin" / executable_name,
        local_app / "Programs" / "Microsoft VS Code" / executable_name,
        prog / "Google" / "Chrome" / "Application" / executable_name,
        prog86 / "Google" / "Chrome" / "Application" / executable_name,
    ]
    for p in known_locations:
        if p.is_file():
            return str(p)

    for root in (local_app / "Programs", prog, prog86):
        if root.exists():
            for pattern in (f"*/{executable_name}", f"*/*/{executable_name}"):
                for p in root.glob(pattern):
                    if p.is_file():
                        return str(p)
    return None


def launch_app(app_name):
    """Launch a safe whitelisted application."""
    key = app_name.strip().lower()
    if key not in ALLOWED_APPS:
        available = ", ".join(sorted(ALLOWED_APPS.keys()))
        return f"Unknown app '{app_name}'. Supported apps: {available}", False

    command_args = list(ALLOWED_APPS[key])
    exe = command_args[0]
    resolved = _find_app_path(exe)
    if resolved:
        command_args[0] = resolved

    try:
        subprocess.Popen(
            command_args,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if exe.endswith(".exe") else 0
        )
        return f"Launched {key}.", True
    except Exception as e:
        return f"Failed to launch {key}: {e}", False


def minimize_all_windows():
    """Safely minimize all windows to show the desktop."""
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", "(New-Object -ComObject Shell.Application).MinimizeAll()"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "Minimized all windows.", True
    except Exception as e:
        return f"Failed to minimize windows: {e}", False


def get_active_window_title():
    """Return the title of the currently focused foreground window."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "No active window."
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return "Unnamed window"
        buff = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buff, length + 1)
        return buff.value or "Unnamed window"
    except Exception as e:
        return f"Could not determine active window: {e}"


def focus_window(title_substring):
    """Focus a window matching the title substring."""
    query = title_substring.strip().lower()
    script = """
    $wshell = New-Object -ComObject WScript.Shell;
    $q = [regex]::Escape($env:ATLAS_WIN_QUERY);
    $target = Get-Process | Where-Object { $_.MainWindowTitle -match $q -and $_.MainWindowHandle -ne 0 } | Select-Object -First 1;
    if ($target) {
        $wshell.AppActivate($target.Id)
        Write-Output "OK"
    } else {
        Write-Output "NOT_FOUND"
    }
    """
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "ATLAS_WIN_QUERY": query},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if "OK" in res.stdout:
            return f"Focused window matching '{title_substring}'.", True
        return f"No active window found matching '{title_substring}'.", False
    except Exception as e:
        return f"Failed to focus window: {e}", False


def get_clipboard_text():
    """Read plain text from Windows clipboard (UTF-8 safe)."""
    try:
        cmd = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Get-Clipboard -Raw"
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        text = res.stdout.strip()
        return text if text else "(Clipboard is empty)"
    except Exception as e:
        return f"Failed to read clipboard: {e}"


def set_clipboard_text(text):
    """Copy plain text into Windows clipboard (UTF-8 safe)."""
    try:
        cmd = "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; $input | Set-Clipboard"
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        proc.communicate(input=str(text or ""), timeout=5)
        return "Copied to clipboard.", True
    except Exception as e:
        return f"Failed to set clipboard: {e}", False


def click_at(x: int, y: int, button: str = "left", double: bool = False):
    """Move cursor to (x, y) screen coordinates and perform a mouse click."""
    try:
        ix, iy = int(x), int(y)
        user32 = ctypes.windll.user32
        user32.SetCursorPos(ix, iy)
        btn = str(button or "left").lower()
        if btn == "right":
            down_flag, up_flag = 0x0008, 0x0010
        elif btn == "middle":
            down_flag, up_flag = 0x0020, 0x0040
        else:
            down_flag, up_flag = 0x0002, 0x0004
        clicks = 2 if double else 1
        for _ in range(clicks):
            user32.mouse_event(down_flag, 0, 0, 0, 0)
            user32.mouse_event(up_flag, 0, 0, 0, 0)
        return f"{'Double-clicked' if double else 'Clicked'} {btn} at ({ix}, {iy}).", True
    except Exception as e:
        return f"Failed to click at ({x}, {y}): {e}", False


def hover_at(x: int, y: int):
    """Move cursor smoothly to (x, y) without clicking."""
    try:
        ix, iy = int(x), int(y)
        ctypes.windll.user32.SetCursorPos(ix, iy)
        return f"Moved cursor to ({ix}, {iy}).", True
    except Exception as e:
        return f"Failed to move cursor to ({x}, {y}): {e}", False


def drag_and_drop(x1: int, y1: int, x2: int, y2: int, button: str = "left", duration: float = 0.30):
    """Perform a smooth interpolated mouse drag from (x1, y1) to (x2, y2)."""
    import time
    try:
        sx, sy, ex, ey = int(x1), int(y1), int(x2), int(y2)
        user32 = ctypes.windll.user32
        btn = str(button or "left").lower()
        down_flag, up_flag = (0x0008, 0x0010) if btn == "right" else (0x0002, 0x0004)
        user32.SetCursorPos(sx, sy)
        time.sleep(0.03)
        user32.mouse_event(down_flag, 0, 0, 0, 0)
        steps = 16
        step_sleep = max(0.005, min(0.05, float(duration) / steps))
        for i in range(1, steps + 1):
            cx = int(round(sx + (ex - sx) * (i / steps)))
            cy = int(round(sy + (ey - sy) * (i / steps)))
            user32.SetCursorPos(cx, cy)
            time.sleep(step_sleep)
        user32.mouse_event(up_flag, 0, 0, 0, 0)
        return f"Dragged ({btn}) from ({sx}, {sy}) to ({ex}, {ey}).", True
    except Exception as e:
        return f"Failed to drag from ({x1}, {y1}) to ({x2}, {y2}): {e}", False


def cursor_position() -> tuple[int, int]:
    """Return current global screen cursor (x, y)."""
    class _PT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
    pt = _PT()
    try:
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)
    except Exception:
        return 100, 100


def is_failsafe_triggered() -> bool:
    """Physical kill-switch: returns True when user slams cursor into top-left corner (0..2, 0..2)."""
    x, y = cursor_position()
    return 0 <= x <= 2 and 0 <= y <= 2


def scroll_at(x: int, y: int, delta: int = -240):
    """Scroll mouse wheel at (x, y) screen coordinates."""
    try:
        ix, iy, idelta = int(x), int(y), int(delta)
        user32 = ctypes.windll.user32
        user32.SetCursorPos(ix, iy)
        user32.mouse_event(0x0800, 0, 0, idelta, 0)
        return f"Scrolled ({idelta}) at ({ix}, {iy}).", True
    except Exception as e:
        return f"Failed to scroll: {e}", False


_KEY_MAP = {
    "enter": "{ENTER}", "return": "{ENTER}", "tab": "{TAB}",
    "esc": "{ESC}", "escape": "{ESC}", "backspace": "{BACKSPACE}",
    "delete": "{DELETE}", "del": "{DELETE}", "space": "{SPACE}",
    "up": "{UP}", "arrowup": "{UP}", "down": "{DOWN}", "arrowdown": "{DOWN}",
    "left": "{LEFT}", "arrowleft": "{LEFT}", "right": "{RIGHT}", "arrowright": "{RIGHT}",
    "home": "{HOME}", "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}",
    "f1": "{F1}", "f2": "{F2}", "f3": "{F3}", "f4": "{F4}", "f5": "{F5}", "f6": "{F6}",
    "f7": "{F7}", "f8": "{F8}", "f9": "{F9}", "f10": "{F10}", "f11": "{F11}", "f12": "{F12}",
}


def _send_win_combo(key_name: str):
    """Send Win+<Key> via Win32 keybd_event since SendKeys does not map the Windows key."""
    import time
    vk_map = {
        "d": 0x44, "e": 0x45, "r": 0x52, "i": 0x49, "l": 0x4C, "s": 0x53,
        "v": 0x56, "tab": 0x09, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    }
    vk = vk_map.get(key_name.lower())
    if vk is None:
        return False
    user32 = ctypes.windll.user32
    VK_LWIN = 0x5B
    KEYEVENTF_KEYUP = 0x0002
    user32.keybd_event(VK_LWIN, 0, 0, 0)
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
    return True


def _translate_hotkey(raw: str) -> str:
    low = raw.strip()
    if "+" in low and not low.startswith("{"):
        parts = [p.strip() for p in low.split("+") if p.strip()]
        mods = ""
        key_part = ""
        for p in parts:
            pl = p.lower()
            if pl in ("ctrl", "control"):
                mods += "^"
            elif pl == "alt":
                mods += "%"
            elif pl == "shift":
                mods += "+"
            else:
                key_part = _KEY_MAP.get(pl, p.lower() if len(p) == 1 else f"{{{p.upper()}}}")
        if mods and key_part:
            return mods + key_part
    return _KEY_MAP.get(low.lower(), low)


def paste_text(text: str):
    """Fast, exact Unicode/multiline text entry via clipboard + Ctrl+V (restores prior clipboard)."""
    import time
    raw = str(text or "")[:10000]
    if not raw:
        return "No text specified.", False
    prev = get_clipboard_text()
    _, ok = set_clipboard_text(raw)
    if not ok:
        return "Clipboard unavailable for paste.", False
    try:
        from pywinauto.keyboard import send_keys
        time.sleep(0.04)
        send_keys("^v", pause=0.02)
        time.sleep(0.08)
        if prev and prev != "(Clipboard is empty)" and not prev.startswith("Failed to read clipboard"):
            set_clipboard_text(prev)
        return f"Pasted {len(raw)} character(s).", True
    except Exception as e:
        return f"Failed to paste text: {e}", False


def type_text(text: str):
    """Type literal text safely; automatically uses fast clipboard paste for multiline or non-ASCII text."""
    raw = str(text or "")[:4000]
    if not raw:
        return "No text specified.", False
    if "\n" in raw or len(raw) > 140 or any(ord(c) > 126 for c in raw):
        return paste_text(raw)
    escaped = re.sub(r"([+^%~(){}])", r"{\1}", raw)
    try:
        from pywinauto.keyboard import send_keys
        send_keys(escaped, with_spaces=True, pause=0.01)
        return f"Typed {len(raw)} character(s).", True
    except Exception as e:
        return f"Failed to type text: {e}", False


def press_hotkey(keys: str):
    """Send a safe keystroke or shortcut (supports 'win+d', 'ctrl+s', 'alt+tab', 'Enter', or SendKeys syntax)."""
    clean = str(keys or "").strip()[:60]
    if not clean:
        return "No key specified.", False
    parts = [p.strip().lower() for p in clean.split("+") if p.strip()]
    if len(parts) == 2 and parts[0] in ("win", "windows", "super", "meta"):
        if _send_win_combo(parts[1]):
            return f"Sent key '{clean}'.", True
    seq = _translate_hotkey(clean)
    try:
        from pywinauto.keyboard import send_keys
        send_keys(seq, with_spaces=True, pause=0.02)
        return f"Sent key '{clean}'.", True
    except Exception as e:
        return f"Failed to send key '{clean}': {e}", False


def system_media_action(action: str):
    """Execute instant Win32 system volume and media transport keys."""
    act = str(action or "").strip().lower().replace("-", "_").replace(" ", "_")
    vk_table = {
        "volume_up": (0xAF, 3, "Volume increased."),
        "vol_up": (0xAF, 3, "Volume increased."),
        "louder": (0xAF, 3, "Volume increased."),
        "volume_down": (0xAE, 3, "Volume decreased."),
        "vol_down": (0xAE, 3, "Volume decreased."),
        "quieter": (0xAE, 3, "Volume decreased."),
        "mute": (0xAD, 1, "System audio mute toggled."),
        "unmute": (0xAD, 1, "System audio mute toggled."),
        "volume_mute": (0xAD, 1, "System audio mute toggled."),
        "play_pause": (0xB3, 1, "Media play/pause toggled."),
        "media_play_pause": (0xB3, 1, "Media play/pause toggled."),
        "next_track": (0xB0, 1, "Skipped to next track."),
        "media_next": (0xB0, 1, "Skipped to next track."),
        "prev_track": (0xB1, 1, "Returned to previous track."),
        "previous_track": (0xB1, 1, "Returned to previous track."),
        "media_prev": (0xB1, 1, "Returned to previous track."),
        "media_stop": (0xB2, 1, "Media playback stopped."),
    }
    entry = vk_table.get(act)
    if not entry:
        return f"Unsupported media/volume action '{action}'.", False
    vk, count, label = entry
    try:
        user32 = ctypes.windll.user32
        for _ in range(count):
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, 0x0002, 0)
        return label, True
    except Exception as e:
        return f"Failed system media action '{action}': {e}", False


def list_open_windows() -> list[dict]:
    """Fast Win32 EnumWindows enumeration of all visible top-level desktop windows (<2 ms)."""
    windows = []
    try:
        user32 = ctypes.windll.user32
        fg_hwnd = user32.GetForegroundWindow()

        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title or title in ("Program Manager", "Windows Input Experience", "Settings") and length < 8:
                pass
            if not title or title == "Program Manager":
                return True
            rect = _RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w <= 10 and h <= 10 and not user32.IsIconic(hwnd):
                return True
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            windows.append({
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title[:200],
                "bounds": [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)],
                "minimized": bool(user32.IsIconic(hwnd)),
                "active": int(hwnd) == int(fg_hwnd),
            })
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return windows


def control_window(action: str, title_query: str = ""):
    """Maximize, minimize, restore, close, or snap a window (active window if title_query is empty)."""
    import time
    act = str(action or "").strip().lower()
    user32 = ctypes.windll.user32
    hwnd = 0
    matched_title = ""
    if title_query.strip():
        q = title_query.strip().lower()
        for w in list_open_windows():
            if q in w["title"].lower():
                hwnd = w["hwnd"]
                matched_title = w["title"]
                break
        if not hwnd:
            return f"No open window matching '{title_query}'.", False
    else:
        hwnd = user32.GetForegroundWindow()
        matched_title = get_active_window_title()
    if not hwnd:
        return "No target window found.", False

    try:
        if act == "maximize":
            user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
            return f"Maximized '{matched_title}'.", True
        if act == "minimize":
            user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
            return f"Minimized '{matched_title}'.", True
        if act == "restore":
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return f"Restored '{matched_title}'.", True
        if act == "close":
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            return f"Sent close signal to '{matched_title}'.", True
        if act in ("snap_left", "left"):
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.05)
            _send_win_combo("left")
            return f"Snapped '{matched_title}' left.", True
        if act in ("snap_right", "right"):
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.05)
            _send_win_combo("right")
            return f"Snapped '{matched_title}' right.", True
        return f"Unsupported window action '{action}'.", False
    except Exception as e:
        return f"Window action '{action}' failed: {e}", False


_START_APPS_CACHE = {"at": 0.0, "apps": []}


def discover_installed_apps(force: bool = False) -> list[dict]:
    """Discover installed Windows Start-Menu applications via Get-StartApps (cached for 5 minutes)."""
    import json
    import time
    now = time.monotonic()
    if not force and _START_APPS_CACHE["apps"] and now - _START_APPS_CACHE["at"] < 300:
        return list(_START_APPS_CACHE["apps"])
    try:
        cmd = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = json.loads(res.stdout.strip() or "[]")
        if isinstance(raw, dict):
            raw = [raw]
        apps = [
            {"name": str(it.get("Name") or "").strip(), "app_id": str(it.get("AppID") or "").strip()}
            for it in (raw if isinstance(raw, list) else [])
            if isinstance(it, dict) and str(it.get("Name") or "").strip() and str(it.get("AppID") or "").strip()
        ]
        apps.sort(key=lambda x: x["name"].lower())
        _START_APPS_CACHE["apps"] = apps
        _START_APPS_CACHE["at"] = now
        return list(apps)
    except Exception:
        return list(_START_APPS_CACHE["apps"])


def launch_installed_app(app_name: str):
    """Launch either a predefined ALLOWED_APPS entry or any installed Windows Start-Menu application."""
    q = str(app_name or "").strip()
    if not q:
        return "Specify an application name.", False
    low = q.lower()
    if low in ALLOWED_APPS:
        return launch_app(low)
    apps = discover_installed_apps()
    exact = next((a for a in apps if a["name"].lower() == low), None)
    starts = next((a for a in apps if a["name"].lower().startswith(low)), None)
    contains = next((a for a in apps if low in a["name"].lower()), None)
    match = exact or starts or contains
    if match:
        try:
            subprocess.Popen(
                ["explorer.exe", f"shell:AppsFolder\\{match['app_id']}"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return f"Launched {match['name']}.", True
        except Exception as e:
            return f"Failed to launch {match['name']}: {e}", False
    if low.endswith(".exe"):
        resolved = _find_app_path(q)
        if resolved:
            try:
                subprocess.Popen([resolved], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return f"Launched {q}.", True
            except Exception as e:
                return f"Failed to launch {q}: {e}", False
    return f"Could not find installed application matching '{q}'.", False


def fill_file_dialog(file_path: str):
    """Automatically fill a file path into an open Windows Open/Save file picker dialog and submit."""
    import time
    p = str(file_path or "").strip().strip('"')
    if not p:
        return "Provide a file path.", False
    prev = get_clipboard_text()
    _, ok = set_clipboard_text(p)
    if not ok:
        return "Could not access clipboard for file dialog.", False
    try:
        from pywinauto.keyboard import send_keys
        send_keys("%n", pause=0.04)  # Alt+N focuses 'File name:' box in standard Windows file dialogs
        time.sleep(0.06)
        send_keys("^v{ENTER}", pause=0.04)
        time.sleep(0.08)
        if prev and prev != "(Clipboard is empty)" and not prev.startswith("Failed to read clipboard"):
            set_clipboard_text(prev)
        return f"Filled file dialog with '{p}'.", True
    except Exception as e:
        return f"Failed to fill file dialog: {e}", False


_EXTERNAL_BROWSER_EXES = frozenset({"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe"})


def site_from_browser_title(title: str) -> str:
    """Infer the active site key from a desktop browser window title."""
    raw = str(title or "").strip()
    if not raw:
        return ""
    # Strip trailing browser brand suffix
    cleaned = re.sub(
        r"\s*[-–—]\s*(?:Google\s+Chrome|Microsoft[\u200b\s]+Edge|Brave|Mozilla\s+Firefox)(?:\s*\(.*\))?\s*$",
        "",
        raw,
        flags=re.I,
    ).strip()
    low = cleaned.lower()
    if low in ("new tab", "about:blank", "start page", "untitled", ""):
        return "new_tab"
    checks = (
        ("youtube", ("youtube",)),
        ("gmail", ("gmail", "google mail")),
        ("calendar", ("google calendar",)),
        ("drive", ("google drive",)),
        ("docs", ("google docs",)),
        ("slides", ("google slides",)),
        ("github", ("github",)),
        ("wikipedia", ("wikipedia",)),
        ("reddit", ("reddit",)),
        ("linkedin", ("linkedin",)),
        ("notion", ("notion",)),
        ("slack", ("slack",)),
        ("discord", ("discord",)),
        ("whatsapp", ("whatsapp",)),
        ("telegram", ("telegram",)),
        ("trello", ("trello",)),
        ("canva", ("canva",)),
        ("figma", ("figma",)),
        ("instagram", ("instagram",)),
        ("amazon", ("amazon.in", "amazon.com", "amazon -", "- amazon")),
        ("x", (" / x", "on x:", "x (formerly twitter)", "twitter")),
        ("google", ("google search", "- google", "google")),
    )
    for sk, tokens in checks:
        if any(tok in low for tok in tokens):
            return sk
    return ""


def get_open_browser_windows() -> list[dict]:
    """Return visible top-level desktop browser windows (Chrome, Edge, Brave, Firefox), foreground first."""
    results: list[dict] = []
    try:
        import psutil
        user32 = ctypes.windll.user32
        fg_hwnd = user32.GetForegroundWindow()
        pid_name_cache: dict[int, str] = {}

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                pid_val = ctypes.c_ulong(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
                pid = int(pid_val.value)
                if not pid:
                    return True
                exe = pid_name_cache.get(pid)
                if exe is None:
                    try:
                        exe = (psutil.Process(pid).name() or "").lower()
                    except Exception:
                        exe = ""
                    pid_name_cache[pid] = exe
                if exe not in _EXTERNAL_BROWSER_EXES:
                    return True
                buff = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buff, length + 1)
                title = (buff.value or "").strip()
                if not title or "devtools" in title.lower():
                    return True
                results.append({
                    "hwnd": int(hwnd),
                    "pid": pid,
                    "exe": exe,
                    "title": title,
                    "site": site_from_browser_title(title),
                    "foreground": int(hwnd) == int(fg_hwnd),
                })
            except Exception:
                pass
            return True

        cb_ref = WNDENUMPROC(_cb)
        user32.EnumWindows(cb_ref, 0)
        results.sort(key=lambda w: (not w["foreground"],))
    except Exception:
        return []
    return results


def _focus_hwnd_reliable(hwnd: int, expected_pid: int) -> bool:
    """Bring a browser HWND to foreground and verify focus belongs to expected_pid."""
    import time
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        pass

    for _ in range(6):
        fg_now = user32.GetForegroundWindow()
        if fg_now:
            pid_val = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(fg_now, ctypes.byref(pid_val))
            if int(fg_now) == int(hwnd) or int(pid_val.value) == int(expected_pid):
                return True
        try:
            from pywinauto import Desktop
            Desktop(backend="uia").window(handle=hwnd).set_focus()
        except Exception:
            pass
        time.sleep(0.04)
    return False


def navigate_open_browser_in_place(
    url: str,
    *,
    site_hint: str = "",
    allow_any_tab: bool = False,
) -> tuple[bool, str]:
    """Navigate an already-open desktop browser tab in-place (Ctrl+L -> paste URL -> Enter) without opening a new tab."""
    import time
    wins = get_open_browser_windows()
    if not wins:
        return False, "No open desktop browser window"

    hint = str(site_hint or "").strip().lower()
    hint = {"yt": "youtube", "wiki": "wikipedia", "twitter": "x", "google drive": "drive", "google mail": "gmail"}.get(hint, hint)

    target_win = None
    # 1. Active tab in an open browser window already matches site_hint
    if hint:
        for w in wins:
            if w["site"] == hint or (len(hint) >= 3 and hint in w["title"].lower()):
                target_win = w
                break

    # 2. Check background tabs in open browser windows via UIA TabItem if active tab didn't match
    if target_win is None and hint:
        try:
            from pywinauto import Desktop
            desk = Desktop(backend="uia")
            for w in wins[:2]:
                try:
                    win_wrap = desk.window(handle=w["hwnd"])
                    for tab in win_wrap.descendants(control_type="TabItem")[:18]:
                        tname = (tab.window_text() or "").lower()
                        if hint in tname or site_from_browser_title(tname) == hint:
                            if not _focus_hwnd_reliable(w["hwnd"], w["pid"]):
                                continue
                            try:
                                tab.select()
                            except Exception:
                                tab.click_input()
                            time.sleep(0.06)
                            target_win = w
                            break
                    if target_win is not None:
                        break
                except Exception:
                    continue
        except Exception:
            pass

    # 3. Reuse foreground browser tab if allow_any_tab=True, or an open 'New Tab'
    if target_win is None:
        if allow_any_tab:
            target_win = wins[0]
        else:
            target_win = next((w for w in wins if w["site"] == "new_tab"), None)

    if target_win is None:
        return False, "No matching open tab"

    if not _focus_hwnd_reliable(target_win["hwnd"], target_win["pid"]):
        return False, "Could not focus browser window safely"

    prev_clip = get_clipboard_text()
    _, ok = set_clipboard_text(url)
    if not ok:
        return False, "Clipboard unavailable"
    try:
        from pywinauto.keyboard import send_keys
        send_keys("^l", pause=0.03)
        time.sleep(0.06)
        send_keys("^v{ENTER}", pause=0.03)
        time.sleep(0.06)
        if prev_clip and prev_clip != "(Clipboard is empty)" and not prev_clip.startswith("Failed to read clipboard"):
            set_clipboard_text(prev_clip)
        return True, target_win["title"]
    except Exception as e:
        if prev_clip and prev_clip != "(Clipboard is empty)" and not prev_clip.startswith("Failed to read clipboard"):
            set_clipboard_text(prev_clip)
        return False, f"In-place navigation failed: {e}"


def extract_browser_search_context() -> dict | None:
    """Inspect open desktop browser windows for an active YouTube or Google search/page context."""
    wins = get_open_browser_windows()
    if not wins:
        return None
    for w in wins:
        raw_title = str(w.get("title") or "").strip()
        cleaned = re.sub(
            r"\s*[-–—]\s*(?:Google\s+Chrome|Microsoft[\u200b\s]+Edge|Brave|Mozilla\s+Firefox)(?:\s*\(.*\))?\s*$",
            "",
            raw_title,
            flags=re.I,
        ).strip()
        cleaned = re.sub(r"^\(\d+\)\s*", "", cleaned).strip()
        m_yt = re.match(r"^(.+?)\s*[-–—]\s*YouTube$", cleaned, re.I)
        if m_yt:
            q = m_yt.group(1).strip()
            if q and q.lower() != "youtube":
                return {"hwnd": w["hwnd"], "pid": w["pid"], "site": "youtube", "query": q, "title": raw_title}
        m_gg = re.match(r"^(.+?)\s*[-–—]\s*Google\s+Search$", cleaned, re.I)
        if m_gg:
            q = m_gg.group(1).strip()
            if q:
                return {"hwnd": w["hwnd"], "pid": w["pid"], "site": "google", "query": q, "title": raw_title}
    top = wins[0]
    return {"hwnd": top["hwnd"], "pid": top["pid"], "site": top.get("site") or "", "query": "", "title": top.get("title") or ""}


def click_nth_browser_result_uia(hwnd: int, pid: int, index: int = 1) -> tuple[bool, str]:
    """Click the Nth visible content hyperlink inside an open desktop browser window via UIA."""
    import time
    if not _focus_hwnd_reliable(hwnd, pid):
        return False, "Could not focus the browser window"
    try:
        from pywinauto import Desktop
        win = Desktop(backend="uia").window(handle=hwnd)
        win_rect = win.rectangle()
        content_top = win_rect.top + 150
        skip_labels = {
            "skip to main content", "accessibility help", "accessibility feedback",
            "sign in", "gmail", "images", "videos", "news", "maps", "shopping", "more",
            "tools", "all", "home", "shorts", "subscriptions", "you", "history",
        }
        candidates: list[tuple[int, int, str, object]] = []
        for link in win.descendants(control_type="Hyperlink")[:140]:
            try:
                if not link.is_visible():
                    continue
                r = link.rectangle()
                w = r.right - r.left
                h = r.bottom - r.top
                if r.top < content_top or w < 45 or h < 14:
                    continue
                lbl = (link.window_text() or "").strip()
                if len(lbl) < 4 or lbl.casefold() in skip_labels:
                    continue
                candidates.append((r.top, r.left, lbl, link))
            except Exception:
                continue
        if not candidates:
            return False, "No clickable result links were exposed by the browser window"
        candidates.sort(key=lambda item: (item[0] // 18, item[1]))
        chosen_idx = max(0, min(len(candidates) - 1, int(index) - 1))
        _, _, chosen_lbl, chosen_ctrl = candidates[chosen_idx]
        chosen_ctrl.click_input()
        time.sleep(0.08)
        return True, chosen_lbl[:140]
    except Exception as e:
        return False, f"Browser UIA click failed: {e}"


