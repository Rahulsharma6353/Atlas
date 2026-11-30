import collections
import io
import math
import struct
import threading
import time
import wave
import win32gui

_win_ctx_lock = threading.Lock()
_win_ctx_cache = (0.0, 0, {"title": "Desktop", "controls": []})


def active_window_context(limit=24, max_age=2.0):
    global _win_ctx_cache
    handle = win32gui.GetForegroundWindow()
    if not handle:
        raise RuntimeError("No active window")
    now = time.monotonic()
    with _win_ctx_lock:
        cached_at, cached_hwnd, cached_val = _win_ctx_cache
        if cached_hwnd == handle and (now - cached_at) < max_age and len(cached_val.get("controls", [])) <= limit:
            return cached_val
    from pywinauto import Desktop
    window = Desktop(backend="uia").window(handle=handle)
    title = window.window_text().strip() or win32gui.GetWindowText(handle).strip() or "Untitled window"
    controls = []
    seen = set()
    for item in window.descendants():
        if len(controls) >= limit:
            break
        try:
            name = item.window_text().strip()
            kind = item.element_info.control_type
            if name and item.is_visible() and (kind, name) not in seen:
                seen.add((kind, name))
                controls.append({"type": kind, "name": name[:100]})
        except Exception:
            continue
    res = {"title": title[:160], "controls": controls}
    with _win_ctx_lock:
        _win_ctx_cache = (time.monotonic(), handle, res)
    return res


def capture_screen(monitor="all", max_width=1600, quality=72):
    """Capture the interactive desktop in memory; retain original coordinates and latency timing."""
    import base64
    import win32api
    from PIL import Image, ImageGrab, ImageDraw
    t0 = time.perf_counter()
    monitors = []
    for index, (handle, _, rect) in enumerate(win32api.EnumDisplayMonitors()):
        monitors.append({"id": str(index), "index": index, "bounds": list(rect),
                         "width": int(rect[2] - rect[0]), "height": int(rect[3] - rect[1]),
                         "primary": bool(win32api.GetMonitorInfo(handle).get("Flags", 0) & 1)})
    if not monitors:
        raise RuntimeError("No interactive displays available")
    if monitor in ("all", "", None):
        bounds = (min(m["bounds"][0] for m in monitors), min(m["bounds"][1] for m in monitors),
                  max(m["bounds"][2] for m in monitors), max(m["bounds"][3] for m in monitors))
    else:
        selected = next((m for m in monitors if m["id"] == str(monitor)), None)
        if selected is None:
            raise ValueError("Choose an available monitor")
        bounds = tuple(selected["bounds"])
    try:
        image = ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")
    except OSError:
        w = max(320, int(bounds[2] - bounds[0]))
        h = max(200, int(bounds[3] - bounds[1]))
        image = Image.new("RGB", (w, h), (11, 13, 20))
    try:
        x, y = win32api.GetCursorPos()
    except Exception:
        x, y = bounds[0], bounds[1]
    relative = (x - bounds[0], y - bounds[1])
    if 0 <= relative[0] < image.width and 0 <= relative[1] < image.height:
        draw = ImageDraw.Draw(image)
        cx, cy = relative
        draw.ellipse((cx-10, cy-10, cx+10, cy+10), outline="#00ffff", width=3)
        draw.line((cx-15,cy,cx+15,cy), fill="#00ffff", width=2)
        draw.line((cx,cy-15,cx,cy+15), fill="#00ffff", width=2)
    original = image.size
    mw = max(480, min(int(max_width or 1600), 2560))
    q = max(35, min(int(quality or 72), 92))
    resample = getattr(getattr(Image, "Resampling", Image), "BILINEAR", Image.BILINEAR)
    image.thumbnail((mw, int(mw * 0.65)), resample)
    stream = io.BytesIO()
    image.save(stream, format="JPEG", quality=q)
    handle = win32gui.GetForegroundWindow()
    win_title = (win32gui.GetWindowText(handle) or "").strip()[:160]
    capture_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    data_url = "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode("ascii")
    return {"image": data_url, "image_url": data_url,
            "captured_at": time.time(), "capture_ms": capture_ms, "monitors": monitors, "monitor": str(monitor),
            "bounds": list(bounds), "source_size": list(original), "preview_size": list(image.size),
            "width": original[0], "height": original[1],
            "cursor": {"x": x, "y": y}, "window": win_title,
            "active_window": {"title": win_title},
            "local_only": True}


_audio_lock = threading.Lock()
_audio_thread = None
_audio_running = False
_audio_last_poll = 0.0
_audio_ring = collections.deque(maxlen=120)
_audio_state = {
    "available": False,
    "listening": False,
    "device": "System Audio (WASAPI Loopback)",
    "sample_rate": 48000,
    "channels": 2,
    "level": 0.0,
    "peak": 0.0,
    "active": False,
    "updated_at": 0.0,
    "error": "",
}


def _audio_loop():
    global _audio_running
    try:
        import pyaudiowpatch as pyaudio
    except Exception as exc:
        with _audio_lock:
            _audio_state["available"] = False
            _audio_state["listening"] = False
            _audio_state["error"] = f"pyaudiowpatch unavailable: {exc}"
            _audio_running = False
        return

    pa = pyaudio.PyAudio()
    stream = None
    try:
        try:
            loopback = pa.get_default_wasapi_loopback()
        except Exception:
            wasapi_info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            default_out = pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
            loopback = None
            for dev in pa.get_loopback_device_info_generator():
                if default_out["name"] in dev["name"]:
                    loopback = dev
                    break
            if loopback is None:
                loopback = next(pa.get_loopback_device_info_generator(), None)
        if not loopback:
            raise RuntimeError("No WASAPI loopback output device found")

        rate = int(loopback.get("defaultSampleRate") or 48000)
        channels = max(1, min(int(loopback.get("maxInputChannels") or 2), 2))
        dev_name = str(loopback.get("name") or "WASAPI Loopback")
        with _audio_lock:
            _audio_state.update(
                available=True,
                listening=True,
                device=dev_name,
                sample_rate=rate,
                channels=channels,
                error="",
            )

        chunk = 1024
        stream = pa.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=rate,
            frames_per_buffer=chunk,
            input=True,
            input_device_index=int(loopback["index"]),
        )
        while _audio_running and (time.monotonic() - _audio_last_poll) < 30.0:
            try:
                data = stream.read(chunk, exception_on_overflow=False)
            except Exception:
                time.sleep(0.03)
                continue
            if not data:
                continue
            count = len(data) // 2
            if count > 0:
                samples = struct.unpack(f"<{count}h", data[: count * 2])
                sq_sum = 0.0
                max_s = 0
                step = max(1, count // 256)
                sampled_n = 0
                for i in range(0, count, step):
                    s = abs(samples[i])
                    if s > max_s:
                        max_s = s
                    sq_sum += float(s * s)
                    sampled_n += 1
                rms = math.sqrt(sq_sum / max(1, sampled_n)) / 32768.0
                peak = max_s / 32768.0
                level_pct = round(min(100.0, (rms ** 0.45) * 140.0), 1)
                peak_pct = round(min(100.0, (peak ** 0.5) * 115.0), 1)
            else:
                level_pct, peak_pct = 0.0, 0.0
            with _audio_lock:
                _audio_ring.append(data)
                _audio_state["level"] = level_pct
                _audio_state["peak"] = peak_pct
                _audio_state["active"] = bool(level_pct >= 2.5)
                _audio_state["updated_at"] = time.time()
    except Exception as exc:
        with _audio_lock:
            _audio_state["available"] = False
            _audio_state["listening"] = False
            _audio_state["error"] = str(exc)[:160]
    finally:
        if stream is not None:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass
        try:
            pa.terminate()
        except Exception:
            pass
        with _audio_lock:
            _audio_state["listening"] = False
            _audio_running = False


def device_audio_status(start_if_needed=True, seconds=None):
    """Return real-time Windows device audio (WASAPI loopback) telemetry."""
    global _audio_thread, _audio_running, _audio_last_poll
    _audio_last_poll = time.monotonic()
    with _audio_lock:
        alive = _audio_thread is not None and _audio_thread.is_alive()
        if start_if_needed and not alive:
            _audio_running = True
            _audio_thread = threading.Thread(target=_audio_loop, daemon=True, name="AtlasDeviceAudio")
            _audio_thread.start()
        out = dict(_audio_state)
        out["ok"] = bool(out.get("available"))
        out["playing"] = bool(out.get("active"))
        out["rms"] = round(float(out.get("level") or 0.0) / 100.0, 3)
        return out


def capture_device_audio_wav(seconds=1.8) -> bytes:
    """Return a valid WAV snapshot of the latest system loopback audio."""
    device_audio_status(start_if_needed=True)
    deadline = time.monotonic() + 0.35
    while time.monotonic() < deadline:
        with _audio_lock:
            if len(_audio_ring) >= 8:
                break
        time.sleep(0.04)
    with _audio_lock:
        rate = int(_audio_state.get("sample_rate") or 48000)
        channels = int(_audio_state.get("channels") or 2)
        needed_chunks = max(4, min(120, int((seconds * rate) / 1024)))
        chunks = list(_audio_ring)[-needed_chunks:]
    pcm = b"".join(chunks) if chunks else (b"\x00\x00" * int(rate * channels * 0.5))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return buf.getvalue()



_inventory_lock = __import__("threading").Lock()
_inventory_cache = None
_inventory_busy = False
_inventory_ready = __import__("threading").Event()


def desktop_inventory():
    """Native local inventory with a bounded wait and a short cache."""
    import threading
    import time
    global _inventory_busy
    with _inventory_lock:
        if _inventory_cache and time.monotonic() - _inventory_cache[0] < 2:
            return _inventory_cache[1]
        if not _inventory_busy:
            _inventory_busy = True
            _inventory_ready.clear()
            threading.Thread(target=_collect_inventory, daemon=True).start()
    if not _inventory_ready.wait(1.2):
        return {"error": "Windows is taking longer to inspect browser tabs. Ask again in a moment."}
    with _inventory_lock:
        return _inventory_cache[1]


def _collect_inventory():
    import time
    import win32api
    global _inventory_cache, _inventory_busy
    result = {"monitors": len(win32api.EnumDisplayMonitors()), "windows": [], "browsers": []}
    try:
        def visit(handle, _):
            title = win32gui.GetWindowText(handle).strip()
            if win32gui.IsWindowVisible(handle) and title and not win32gui.GetWindow(handle, 4):
                result["windows"].append({"handle": handle, "title": title[:160], "class": win32gui.GetClassName(handle)})
        win32gui.EnumWindows(visit, None)
        for item in result["windows"]:
            if item["class"] != "Chrome_WidgetWin_1" or not any(name in item["title"] for name in ("Google Chrome", "Microsoft Edge", "Chromium")):
                continue
            try:
                from pywinauto import Desktop
                tabs = Desktop(backend="uia").window(handle=item["handle"]).descendants(control_type="TabItem")
                result["browsers"].append({"title": item["title"], "tabs": len(tabs) if tabs else None})
            except Exception:
                result["browsers"].append({"title": item["title"], "tabs": None})
    except Exception as exc:
        result = {"error": "Could not inspect desktop: " + str(exc)[:160]}
    finally:
        with _inventory_lock:
            _inventory_cache = (time.monotonic(), result)
            _inventory_busy = False
            _inventory_ready.set()


_SCREEN_VISION_RE = __import__("re").compile(
    r"(?:"
    r"\b(?:what|which|can|could|do|are|tell\s+me|describe|explain|read|check|look|see|show)\b.{0,40}\b(?:my\s+screen|the\s+screen|on\s+screen|your\s+screen|this\s+screen|live\s+screen|screen\s+preview|active\s+window|current\s+window|focused\s+window)\b"
    r"|\b(?:my\s+screen|on\s+my\s+screen|see\s+my\s+screen|show\s+my\s+screen|look\s+at\s+my\s+screen|describe\s+my\s+screen|read\s+my\s+screen|what\s+am\s+i\s+looking\s+at)\b"
    r"|\b(?:what(?:'s|\s+is|\s+are)|which|list|show|tell\s+me)\b.{0,35}\b(?:open|opened|opne|running|visible|active)\b.{0,25}\b(?:right\s+now|now|on\s+(?:my\s+)?(?:pc|computer|desktop|screen)|app(?:s|lications)?|window(?:s)?)\b"
    r"|\b(?:which|what)\s+(?:app(?:s|lications)?|window(?:s)?|program(?:s)?)\s+(?:is|are)?\s*(?:open|opened|opne|running|active|focused)\b"
    r"|\b(?:tell\s+me\s+)?what(?:'s|\s+is)\s+(?:open|opened|opne)(?:\s+right\s+now|\s+now)?\b"
    r")",
    __import__("re").I,
)


def is_screen_query(message: str) -> bool:
    """Return True if the user is asking what is on their screen, open windows/apps, or active window."""
    import re
    text = str(message or "").strip()
    if not text:
        return False
    low = text.casefold().rstrip(".!?")
    if re.match(r"^(?:open|launch|start|visit|go\s+to|browse\s+to|close|minimize)\s+", low):
        return False
    if _SCREEN_VISION_RE.search(low):
        return True
    if re.search(r"\b(?:how\s+many|count|list|show|tell\s+me|what|which)\b", low) and re.search(
        r"\b(?:tab|tabs|screen|screens|monitor|monitors|display|displays|window|windows|app|apps|applications)\b", low
    ) and re.search(r"\b(?:open|opened|opne|running|connected|pc|computer|desktop|monitor|monitors|tabs|screen|screens|see|visible)\b", low):
        return True
    return False


def live_screen_snapshot(max_controls: int = 20) -> dict:
    """Collect a fast, real-time structured snapshot of the user's live desktop, windows, controls, cursor, and audio."""
    import win32api
    monitors = []
    try:
        for idx, (handle, _, rect) in enumerate(win32api.EnumDisplayMonitors()):
            monitors.append({
                "id": str(idx),
                "index": idx,
                "width": int(rect[2] - rect[0]),
                "height": int(rect[3] - rect[1]),
                "bounds": list(rect),
                "primary": bool(win32api.GetMonitorInfo(handle).get("Flags", 0) & 1),
            })
    except Exception:
        pass
    try:
        cx, cy = win32api.GetCursorPos()
        cursor = {"x": int(cx), "y": int(cy)}
    except Exception:
        cursor = {"x": 0, "y": 0}
    try:
        active = active_window_context(limit=max_controls)
    except Exception:
        fg = win32gui.GetForegroundWindow()
        active = {"title": (win32gui.GetWindowText(fg) or "Desktop").strip()[:160], "controls": []}
    inv = desktop_inventory()
    raw_windows = inv.get("windows", []) if isinstance(inv, dict) else []
    ignore_titles = {"Program Manager", "Windows Input Experience", "MSCTFIME UI", "Default IME"}
    open_windows = [w["title"] for w in raw_windows if isinstance(w, dict) and w.get("title") and w["title"] not in ignore_titles]
    active_title = str(active.get("title") or "Desktop").strip()
    behind_atlas = next(
        (t for t in open_windows if t != active_title and not t.lower().startswith("atlas")),
        None,
    )
    browsers = inv.get("browsers", []) if isinstance(inv, dict) else []
    audio = device_audio_status(start_if_needed=False)
    primary_mon = next((m for m in monitors if m.get("primary")), monitors[0] if monitors else {"width": 1920, "height": 1080})
    return {
        "active_window": active_title,
        "behind_atlas_window": behind_atlas or "",
        "visible_controls": [f"{c.get('type')}: {c.get('name')}" for c in (active.get("controls") or [])[:max_controls] if isinstance(c, dict) and c.get("name")],
        "open_windows": open_windows[:15],
        "open_windows_count": len(open_windows),
        "browsers": browsers[:6],
        "monitors_count": len(monitors) or (inv.get("monitors", 1) if isinstance(inv, dict) else 1),
        "resolution": f"{primary_mon.get('width', 1920)}x{primary_mon.get('height', 1080)}",
        "cursor": cursor,
        "device_audio": {
            "active": bool(audio.get("active")),
            "level": audio.get("level", 0.0),
            "device": audio.get("device", ""),
        },
    }


def describe_live_screen(message: str = "", enabled: bool = True) -> str:
    """Return a rich, human-friendly live description of what is currently on the user's screen."""
    import re
    if not enabled:
        return "Screen access is off in Atlas Settings."
    text = str(message or "").casefold()
    # Preserve exact count phrasing for unit-tested count queries
    if re.search(r"\b(?:how\s+many|count)\b", text):
        if re.search(r"\btab(?:s)?\b", text):
            inv = desktop_inventory()
            if inv.get("error"):
                return inv["error"]
            browsers = inv.get("browsers", [])
            known = [w for w in browsers if w.get("tabs") is not None]
            unknown = len(browsers) - len(known)
            total = sum(w["tabs"] for w in known)
            if not browsers:
                return "No visible Chrome or Edge browser windows found. Minimized windows are included; background browsers and other browser types are not counted."
            return str(total) + " browser tab(s) detected across " + str(len(known)) + " Chrome/Edge window(s)." + (" " + str(unknown) + " browser window(s) could not expose their tabs, so the total is incomplete." if unknown else "")
        if re.search(r"\b(?:monitor|monitors|display|displays)\b", text) or (re.search(r"\b(?:screen|screens)\b", text) and re.search(r"\bconnected\b", text)):
            import win32api
            return str(len(win32api.EnumDisplayMonitors())) + " monitor(s) connected."
        if re.search(r"\b(?:window|windows|apps|applications|screen|screens)\b", text):
            inv = desktop_inventory()
            if inv.get("error"):
                return inv["error"]
            titles = [w["title"] for w in inv.get("windows", []) if w["title"] not in ("Program Manager", "Windows Input Experience")]
            return str(len(titles)) + " open desktop windows." + (" " + "; ".join(titles[:8]) if re.search(r"\b(?:list|which|what|show|open)\b", text) else "")

    try:
        import screen_watch
        w = screen_watch.current()
    except Exception:
        w = None
    if w and w.get("running") and w.get("enabled") and not w.get("paused") and w.get("window"):
        seen = ""
        try:
            seen = screen_watch.look_now(message)
        except Exception:
            seen = ""
        lines = [f"You're in **{w['app'] or 'an app'}** — “{w['window']}”" + (f" (for {w['seconds_on_window']}s)." if w['seconds_on_window'] else ".")]
        if seen:
            lines.append(seen)
        else:
            if w.get("focused"):
                lines.append(f"- **Focused:** {w['focused']}")
            if w.get("visible_text"):
                lines.append("- **I can read:** " + "; ".join(w["visible_text"][:12]))
        before = [r for r in w.get("recent", [])[1:4]]
        if before:
            lines.append("- **Before this:** " + "; ".join(f"{r['app']} – {r['window'][:60]} ({r['ago_s']}s ago)" for r in before))
        return "\n".join(lines)
    snap = live_screen_snapshot(max_controls=18)
    fg = snap["active_window"] or "Desktop"
    behind = snap["behind_atlas_window"]
    wins = snap["open_windows"]
    controls = snap["visible_controls"]
    cur = snap["cursor"]
    res = snap["resolution"]
    mon_n = snap["monitors_count"]

    parts = [
        f"Yes — I can see your live screen right now ({mon_n} display at {res}, cursor at {cur['x']}, {cur['y']}).",
        f"- **Foreground Window:** {fg}" + (f" (with **{behind}** open right behind Atlas)" if behind and ("atlas" in fg.lower() or fg.lower() == "taskbar") else ""),
    ]
    if wins:
        shown = "; ".join(wins[:8])
        more = f" (+{len(wins) - 8} more)" if len(wins) > 8 else ""
        parts.append(f"- **Open Desktop Windows ({len(wins)}):** {shown}{more}")
    if snap["browsers"]:
        b_items = []
        for b in snap["browsers"][:4]:
            t_str = f" ({b['tabs']} tab{'s' if b['tabs'] != 1 else ''})" if b.get("tabs") is not None else ""
            b_items.append(f"{b.get('title', 'Browser')}{t_str}")
        parts.append("- **Open Browser Windows:** " + "; ".join(b_items))
    if controls:
        parts.append("- **Visible UI Elements in Active Window:** " + "; ".join(controls[:10]))
    aud = snap.get("device_audio") or {}
    if aud.get("active"):
        parts.append(f"- **Device Audio:** Playing ({aud.get('level', 0)}% on {aud.get('device')})")
    return "\n".join(parts)


def local_screen_question(message, enabled=True):
    """Recognize desktop status and live screen questions before memory/teaching/model routing."""
    import re
    text = str(message or "").casefold()
    if is_screen_query(text):
        return describe_live_screen(message, enabled=enabled)
    if not re.search(r"\b(?:how many|count|list|show|tell me|what|which)\b", text):
        return None
    subject = "tabs" if re.search(r"\btab(?:s)?\b", text) else "monitors" if re.search(r"\b(?:screen|screens|monitor|monitors|display|displays)\b", text) else "windows" if re.search(r"\b(?:window|windows|apps|applications)\b", text) else None
    if not subject or not re.search(r"\b(?:open|opened|opne|running|connected|pc|computer|desktop|monitor|monitors|tabs|screen|screens)\b", text):
        return None
    return describe_live_screen(message, enabled=enabled)

