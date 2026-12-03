"""Atlas Eyes: continuous, low-lag awareness of what is on the user's screen.

A background thread keeps an always-fresh picture of the desktop so Atlas never has
to stop and inspect the screen when you ask something:

* every 0.4 s  - active app, window title and how long you have been there (Win32, ~1 ms)
* on change    - visible text and the focused control of the active window, read from
                 Windows UI Automation with a hard time budget (no screenshot)
* every 1 s    - a 32x18 grey thumbnail is compared with the last one to notice visual
                 change; the thumbnail is never stored or sent anywhere

Modes (Settings > Screen & Audio > Atlas Eyes):
* local  (default) - nothing leaves the PC. When you explicitly ask Atlas to look at the
                     screen and the main model cannot see images, ONE frame is sent to
                     Gemini for that answer (look_now).
* gemini           - additionally, when the screen changes, a small frame is described by
                     Gemini every few seconds so Atlas follows the visuals continuously.
"""
import base64
import io
import json
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"

POLL_S = 0.4              # window/title check
TEXT_REFRESH_S = 2.5      # re-read visible text of the same window at most this often
TEXT_BUDGET_S = 0.9       # max time one UI Automation read may take
TEXT_MAX_ITEMS = 140
VISUAL_EVERY_S = 1.0
VISUAL_THRESHOLD = 6.0    # mean grey difference (0-255) that counts as a visual change
GEMINI_EVERY_S = 6.0      # gemini mode: at most one description per this many seconds
GEMINI_MODELS = ("gemini-flash-latest", "gemini-2.5-flash")
MAX_TIMELINE = 40

_lock = threading.RLock()
_state = {
    "running": False, "enabled": True, "mode": "local", "paused_reason": "",
    "hwnd": 0, "app": "", "title": "", "since": 0.0,
    "focused": "", "text": [], "text_at": 0.0,
    "visual_changed_at": 0.0, "visual_changes": 0,
    "vision": "", "vision_at": 0.0, "vision_model": "",
    "last_error": "", "backoff_until": 0.0, "loop_ms": 0.0,
}
_timeline = deque(maxlen=MAX_TIMELINE)
_thread = None
_settings_reader = None
_key_loader = None
_last_thumb = None
_look_lock = threading.Lock()
_last_look = [0.0, "", ""]   # time, question, answer: one question never pays for two looks


# ------------------------------------------------------------------ public API
def start(data_dir=None, settings_reader=None, key_loader=None):
    """Start the watcher once. settings_reader() -> dict with screen_* settings."""
    global _thread, _settings_reader, _key_loader, DATA
    if data_dir:
        DATA = Path(data_dir)
    _settings_reader = settings_reader
    _key_loader = key_loader
    with _lock:
        if _thread and _thread.is_alive():
            return
        _thread = threading.Thread(target=_loop, name="atlas-eyes", daemon=True)
        _state["running"] = True
        _thread.start()


def current(include_text=True, max_chars=2500):
    """Instant snapshot for prompts and the dashboard (never blocks on Windows)."""
    now = time.time()
    with _lock:
        s = dict(_state)
        timeline = list(_timeline)
    text = []
    used = 0
    for line in s["text"] if include_text else []:
        if used + len(line) > max_chars:
            break
        text.append(line)
        used += len(line) + 1
    return {
        "running": s["running"], "enabled": s["enabled"], "mode": s["mode"], "paused": s["paused_reason"],
        "app": s["app"], "window": s["title"],
        "seconds_on_window": int(now - s["since"]) if s["since"] else 0,
        "focused": s["focused"],
        "visible_text": text,
        "text_age_s": round(now - s["text_at"], 1) if s["text_at"] else None,
        "last_visual_change_s": round(now - s["visual_changed_at"], 1) if s["visual_changed_at"] else None,
        "vision": s["vision"], "vision_age_s": round(now - s["vision_at"], 1) if s["vision_at"] else None,
        "recent": [{"ago_s": int(now - e["t"]), "app": e["app"], "window": e["title"], **({"saw": e["saw"]} if e.get("saw") else {})}
                   for e in reversed(timeline)][:12],
        "last_error": s["last_error"], "loop_ms": s["loop_ms"],
    }


def prompt_view():
    """Compact version for the model prompt."""
    c = current(max_chars=1800)
    if not c["running"] or not c["enabled"] or c["paused"]:
        return {"status": c["paused"] or "screen watcher is off"}
    view = {"app": c["app"], "window": c["window"], "on_window_for_s": c["seconds_on_window"],
            "focused": c["focused"], "visible_text": c["visible_text"][:60],
            "recent_activity": [f"{r['ago_s']}s ago: {r['app']} - {r['window']}" + (f" ({r['saw']})" if r.get("saw") else "")
                                for r in c["recent"][:8]]}
    if c["vision"] and (c["vision_age_s"] or 999) < 120:
        view["what_the_screen_shows"] = c["vision"]
        view["what_the_screen_shows_age_s"] = c["vision_age_s"]
    return view


def look_now(question="", timeout=25):
    """Describe the current screen locally in local_only privacy mode, or with Gemini when cloud vision is allowed."""
    cfg = _settings_reader() if callable(_settings_reader) else {}
    if str((cfg or {}).get("privacy_mode") or "").lower() == "local_only" or not (cfg or {}).get("cloud_screen_sharing_enabled", False):
        try:
            import computer_use
            ocr = computer_use.run_windows_ocr(monitor="0")
            if ocr.get("ok") and ocr.get("text"):
                return "Local Windows OCR screen text:\n" + str(ocr["text"])[:1800]
        except Exception:
            pass
        return ""
    key = _google_key()
    if not key:
        return ""
    with _look_lock:
        if _last_look[2] and _last_look[1] == question and time.time() - _last_look[0] < 8:
            return _last_look[2]
        frame = _grab_jpeg(max_side=1280, quality=70)
        if not frame:
            return ""
        prompt = ("You are Atlas, looking at the user's live screen. "
                  + (f"The user asked: {question!r}. Answer that using what is visible. " if question else "")
                  + "Describe what is on screen factually in at most 5 short sentences, quoting the key visible text. "
                    "Do not guess at anything you cannot see.")
        text = _gemini(key, prompt, frame, timeout=timeout)
        if text:
            with _lock:
                _state["vision"], _state["vision_at"] = text, time.time()
            _last_look[:] = [time.time(), question, text]
        return text


def set_options(enabled=None, mode=None):
    """Validated setter used by the API; persisted by the caller in settings.json."""
    with _lock:
        if enabled is not None:
            _state["enabled"] = bool(enabled)
        if mode is not None:
            if mode not in ("local", "gemini"):
                raise ValueError("mode must be 'local' or 'gemini'")
            _state["mode"] = mode
    return current(include_text=False)


# ------------------------------------------------------------------ loop
def _loop():
    _co_init()
    last_visual = 0.0
    last_text = 0.0
    pending_text_at = 0.0
    while True:
        t0 = time.perf_counter()
        try:
            _apply_settings()
            with _lock:
                active = _state["enabled"] and not _state["paused_reason"]
            if not active:
                time.sleep(1.0)
                continue
            changed = _poll_window()
            now = time.time()
            if changed:
                pending_text_at = now + 0.5          # let the new window settle
            if (pending_text_at and now >= pending_text_at) or now - last_text >= TEXT_REFRESH_S:
                _read_text()
                last_text, pending_text_at = time.time(), 0.0
            if now - last_visual >= VISUAL_EVERY_S:
                last_visual = now
                if _visual_changed():
                    _maybe_describe()
        except Exception as exc:  # never let the watcher die
            with _lock:
                _state["last_error"] = str(exc)[:200]
            time.sleep(1.0)
        with _lock:
            _state["loop_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        time.sleep(POLL_S)


def _apply_settings():
    try:
        s = _settings_reader() if _settings_reader else {}
    except Exception:
        s = {}
    with _lock:
        _state["enabled"] = bool(s.get("screen_watch_enabled", True))
        mode = s.get("screen_watch_mode", "local")
        _state["mode"] = mode if mode in ("local", "gemini") else "local"
        _state["paused_reason"] = "" if s.get("screen_access_enabled", True) else "Screen access is off in Settings"


def _co_init():
    try:
        import comtypes
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except Exception:
        pass


def _poll_window():
    import win32gui
    import win32process
    hwnd = win32gui.GetForegroundWindow()
    title = (win32gui.GetWindowText(hwnd) or "").strip() if hwnd else ""
    with _lock:
        same = hwnd == _state["hwnd"] and title == _state["title"]
    if same:
        return False
    app = ""
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        import psutil
        app = psutil.Process(pid).name().rsplit(".", 1)[0]
    except Exception:
        app = ""
    now = time.time()
    with _lock:
        new_window = hwnd != _state["hwnd"]
        _state.update(hwnd=hwnd, title=title[:200] or "Desktop", app=_pretty_app(app, title))
        if new_window:
            _state["since"] = now
            _state["focused"], _state["text"] = "", []
        if title and not (_timeline and _timeline[-1]["title"] == title[:200]):
            _timeline.append({"t": now, "app": _state["app"], "title": title[:200]})
    return True


def _pretty_app(proc, title):
    names = {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "code": "VS Code", "explorer": "File Explorer",
             "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint", "obsidian": "Obsidian", "slack": "Slack",
             "Atlas Dashboard": "Atlas", "Adobe Premiere Pro": "Premiere Pro", "AfterFX": "After Effects", "Photoshop": "Photoshop"}
    return names.get(proc, proc or (title.rsplit(" - ", 1)[-1] if " - " in title else "Desktop"))


def _read_text():
    """Visible text + focused control of the active window, bounded in time."""
    with _lock:
        hwnd = _state["hwnd"]
    if not hwnd:
        return
    lines, seen = [], set()
    focused = ""
    deadline = time.perf_counter() + TEXT_BUDGET_S
    try:
        from pywinauto.uia_element_info import UIAElementInfo
        from pywinauto.uia_defines import IUIA
        try:
            iuia = IUIA()
            raw = iuia.get_focused_element() if hasattr(iuia, "get_focused_element") else iuia.iuia.GetFocusedElement()
            f = UIAElementInfo(raw)
            fname = (f.name or "").strip()
            focused = f"{f.control_type}: {fname[:120]}" if fname else (f.control_type or "")
            try:
                from pywinauto.controls.uiawrapper import UIAWrapper
                val = UIAWrapper(f).iface_value.CurrentValue
                if val and isinstance(val, str):
                    focused += f" = {val[:200]!r}"
            except Exception:
                pass
        except Exception:
            pass
        queue = deque([UIAElementInfo(hwnd)])
        visited = 0
        while queue and time.perf_counter() < deadline and len(lines) < TEXT_MAX_ITEMS and visited < 900:
            node = queue.popleft()
            visited += 1
            try:
                name = (node.name or "").strip()
                kind = node.control_type or ""
                if name and kind not in ("Window", "Pane") and len(name) > 1 and name not in seen:
                    seen.add(name)
                    lines.append(name[:160] if kind in ("Text", "Document", "Edit", "ListItem", "DataItem", "Hyperlink", "TreeItem")
                                 else f"[{kind}] {name[:100]}")
                queue.extend(node.children())
            except Exception:
                continue
    except Exception as exc:
        with _lock:
            _state["last_error"] = "UI Automation: " + str(exc)[:160]
        return
    with _lock:
        if _state["hwnd"] == hwnd:
            _state["text"], _state["focused"], _state["text_at"] = _scrub(lines), focused, time.time()


def _scrub(lines):
    import re
    out = []
    for line in lines:
        if re.search(r"(?i)password|passcode|\bcvv\b|card number", line):
            continue
        out.append(re.sub(r"\b\d{4,8}\b(?=.*\b(?:code|otp)\b)", "••••", line))
    return out


def _visual_changed():
    global _last_thumb
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab(all_screens=True).convert("L").resize((32, 18))
    except Exception:
        return False
    prev, _last_thumb = _last_thumb, img
    if prev is None:
        return True
    from PIL import ImageChops, ImageStat
    diff = ImageStat.Stat(ImageChops.difference(prev, img)).mean[0]
    if diff >= VISUAL_THRESHOLD:
        with _lock:
            _state["visual_changed_at"] = time.time()
            _state["visual_changes"] += 1
        return True
    return False


def _maybe_describe():
    with _lock:
        mode, last, backoff = _state["mode"], _state["vision_at"], _state["backoff_until"]
    now = time.time()
    if mode != "gemini" or now - last < GEMINI_EVERY_S or now < backoff:
        return
    key = _google_key()
    if not key:
        with _lock:
            _state["last_error"] = "Gemini mode needs a Google API key (AI accounts)"
        return
    frame = _grab_jpeg(max_side=960, quality=55)
    if not frame:
        return
    text = _gemini(key, "In one or two short sentences, say what the user is doing on this screen and quote the most "
                        "important visible text. Be factual; do not guess.", frame, timeout=15)
    if text:
        with _lock:
            _state["vision"], _state["vision_at"] = text, time.time()
            if _timeline:
                _timeline[-1]["saw"] = text[:200]


def _grab_jpeg(max_side=1280, quality=70):
    try:
        from PIL import Image, ImageGrab
        img = ImageGrab.grab(all_screens=True).convert("RGB")
        resample = getattr(getattr(Image, "Resampling", Image), "BILINEAR", Image.BILINEAR)
        img.thumbnail((max_side, max_side), resample)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return buf.getvalue()
    except Exception:
        return b""


def _google_key():
    try:
        if _key_loader:
            return _key_loader() or ""
        from secret_store import load
        return load(DATA / "google-key.dpapi") or ""
    except Exception:
        return ""


def _gemini(key, prompt, jpeg, timeout=20):
    body = json.dumps({"contents": [{"role": "user", "parts": [
        {"text": prompt}, {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}]}],
        "generationConfig": {"maxOutputTokens": 400, "temperature": 0.2}}).encode()
    for model in GEMINI_MODELS:
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            data=body, method="POST", headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            parts = data["candidates"][0]["content"]["parts"]
            text = " ".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            with _lock:
                _state["vision_model"], _state["last_error"] = model, ""
            return text
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue                                  # try the next model name
            with _lock:
                _state["last_error"] = f"Gemini HTTP {exc.code}"
                if exc.code == 429:
                    _state["backoff_until"] = time.time() + 60
            return ""
        except Exception as exc:
            with _lock:
                _state["last_error"] = "Gemini: " + str(exc)[:120]
            return ""
    with _lock:
        _state["last_error"] = "No Gemini vision model available for this key"
    return ""
