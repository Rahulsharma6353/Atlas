"""Atlas Computer-Use & Autonomous PC Operator Engine.

Provides:
1. Native Windows 10/11 WinRT OCR (Windows.Media.Ocr) with word & line bounding boxes (100% local).
2. Set-of-Marks (SoM) hybrid UIA + OCR visual grounding & numbered badge overlay.
3. 3-Tier Safety Gate (Green auto-run, Yellow approval-gated, Red hard-blocked) + (0,0) corner FailSafe.
4. Closed-Loop Observe -> Think -> Act -> Verify autonomous desktop operator.
5. Full-Desktop 'Watch Me Once' Macro & Skill Recorder across any Windows application.
"""
from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import pc_control
import screen_context

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"

# Safety classification patterns
_RED_PATTERNS = re.compile(
    r"(?:\bformat\s+[a-z]:|\b(?:diskpart|bcdedit|cipher\s+/w|remove-item\s+c:\\windows|"
    r"disable-scheduledtask.*defender|set-mppreference.*disable|mimikatz|sam\s+hive)\b)",
    re.I,
)
_YELLOW_UI_LABELS = re.compile(
    r"\b(?:pay\s+now|buy\s+now|place\s+order|complete\s+purchase|submit\s+payment|checkout|"
    r"send\s+money|wire\s+transfer|delete\s+account|permanently\s+delete|erase\s+all|"
    r"uninstall|factory\s+reset|publish\s+now|send\s+email|confirm\s+transfer)\b",
    re.I,
)

_WINRT_OCR_PS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Foundation, ContentType = WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:ATLAS_OCR_PATH)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) {
    $lang = New-Object Windows.Globalization.Language('en-US')
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
}
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$lines = @()
foreach ($line in $result.Lines) {
    $words = @()
    $minX = 999999; $minY = 999999; $maxX = 0; $maxY = 0
    foreach ($w in $line.Words) {
        $r = $w.BoundingRect
        if ($r.X -lt $minX) { $minX = $r.X }
        if ($r.Y -lt $minY) { $minY = $r.Y }
        if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
        if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
        $words += @{ text = $w.Text; x = [int]$r.X; y = [int]$r.Y; w = [int]$r.Width; h = [int]$r.Height }
    }
    $lines += @{
        text = $line.Text
        x = [int]$minX; y = [int]$minY
        w = [int]($maxX - $minX); h = [int]($maxY - $minY)
        cx = [int](($minX + $maxX) / 2); cy = [int](($minY + $maxY) / 2)
        words = $words
    }
}
$stream.Dispose()
@{ text = $result.Text; lines = $lines } | ConvertTo-Json -Depth 5 -Compress
"""

_OBS_LOCK = threading.RLock()
_LAST_OBS: dict = {"at": 0.0, "marks": {}, "mark_list": [], "ocr_text": "", "bounds": [0, 0, 1920, 1080], "som_image_url": ""}


# =====================================================================
# 1. NATIVE WINDOWS OCR (100% LOCAL, BOUNDING-BOX ACCURATE)
# =====================================================================

def _enum_monitors() -> list[dict]:
    try:
        import win32api
        mons = []
        for index, (handle, _, rect) in enumerate(win32api.EnumDisplayMonitors()):
            mons.append({
                "id": str(index),
                "index": index,
                "bounds": [int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])],
                "primary": bool(win32api.GetMonitorInfo(handle).get("Flags", 0) & 1),
            })
        if mons:
            return mons
    except Exception:
        pass
    user32 = ctypes.windll.user32
    return [{"id": "0", "index": 0, "bounds": [0, 0, int(user32.GetSystemMetrics(0) or 1920), int(user32.GetSystemMetrics(1) or 1080)], "primary": True}]


def _monitor_bounds(monitor: str | int = "0") -> list[int]:
    mons = _enum_monitors()
    mon_str = str(monitor or "0").strip().lower()
    if mon_str in ("all", "virtual", ""):
        return [
            min(m["bounds"][0] for m in mons),
            min(m["bounds"][1] for m in mons),
            max(m["bounds"][2] for m in mons),
            max(m["bounds"][3] for m in mons),
        ]
    if mon_str.lstrip("-").isdigit():
        idx = int(mon_str)
        if 0 <= idx < len(mons):
            return list(mons[idx]["bounds"])
    primary = next((m for m in mons if m.get("primary")), mons[0])
    return list(primary["bounds"])


def run_windows_ocr(image: Image.Image | None = None, monitor: str | int = "0", origin: tuple[int, int] = (0, 0)) -> dict:
    """Run built-in Windows 10/11 WinRT OCR on an image or live monitor and map coordinates to global screen pixels."""
    started = time.perf_counter()
    if image is None:
        from PIL import ImageGrab
        bounds = _monitor_bounds(monitor)
        origin = (bounds[0], bounds[1])
        image = ImageGrab.grab(bbox=tuple(bounds), all_screens=True)

    tmp_dir = DATA / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_file = tmp_dir / f"ocr-{uuid.uuid4().hex[:10]}.png"
    try:
        image.save(tmp_file, format="PNG")
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINRT_OCR_PS],
            env={**os.environ, "ATLAS_OCR_PATH": str(tmp_file)},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode != 0 or not res.stdout.strip():
            return {"ok": False, "text": "", "lines": [], "elapsed_ms": round((time.perf_counter() - started) * 1000), "error": (res.stderr or "OCR failed")[:240]}
        parsed = json.loads(res.stdout.strip())
        ox, oy = int(origin[0]), int(origin[1])
        lines = []
        for ln in parsed.get("lines") or []:
            lx = int(ln.get("x", 0)) + ox
            ly = int(ln.get("y", 0)) + oy
            lw = int(ln.get("w", 0))
            lh = int(ln.get("h", 0))
            words = [
                {
                    "text": str(w.get("text") or ""),
                    "x": int(w.get("x", 0)) + ox,
                    "y": int(w.get("y", 0)) + oy,
                    "w": int(w.get("w", 0)),
                    "h": int(w.get("h", 0)),
                    "cx": int(w.get("x", 0)) + ox + int(w.get("w", 0)) // 2,
                    "cy": int(w.get("y", 0)) + oy + int(w.get("h", 0)) // 2,
                }
                for w in (ln.get("words") or [])
            ]
            lines.append({
                "text": str(ln.get("text") or "").strip(),
                "x": lx, "y": ly, "w": lw, "h": lh,
                "cx": lx + lw // 2, "cy": ly + lh // 2,
                "bounds": [lx, ly, lx + lw, ly + lh],
                "words": words,
            })
        full_text = "\n".join(item["text"] for item in lines if item["text"])
        return {
            "ok": True,
            "text": full_text,
            "lines": lines,
            "line_count": len(lines),
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
        }
    except Exception as exc:
        return {"ok": False, "text": "", "lines": [], "elapsed_ms": round((time.perf_counter() - started) * 1000), "error": str(exc)[:240]}
    finally:
        tmp_file.unlink(missing_ok=True)


# =====================================================================
# 2. UI AUTOMATION BOUNDING BOXES + SET-OF-MARKS (SoM) OVERLAY
# =====================================================================

def collect_uia_interactive_controls(max_items: int = 55, budget_s: float = 0.85) -> list[dict]:
    """Read interactive controls from the foreground window with exact screen bounding boxes and a strict time budget."""
    items = []
    deadline = time.perf_counter() + max(0.2, float(budget_s))
    try:
        import sys
        if not hasattr(sys, "coinit_flags"):
            sys.coinit_flags = 2
        from pywinauto import Desktop
        win = Desktop(backend="uia").active()
        win_rect = win.rectangle()
        interactive_types = {
            "Button", "Hyperlink", "Edit", "ComboBox", "CheckBox",
            "RadioButton", "TabItem", "MenuItem", "ListItem", "SplitButton",
        }
        for idx_node, child in enumerate(win.descendants()):
            if len(items) >= max_items or idx_node > 350 or time.perf_counter() >= deadline:
                break
            try:
                info = child.element_info
                ctype = str(info.control_type or "")
                if ctype not in interactive_types:
                    continue
                if not info.enabled:
                    continue
                rect = info.rectangle
                w = int(rect.right - rect.left)
                h = int(rect.bottom - rect.top)
                if w < 8 or h < 8 or w > 1800 or h > 1000:
                    continue
                if rect.right < win_rect.left or rect.bottom < win_rect.top:
                    continue
                name = " ".join(str(info.name or "").split())[:90]
                is_pwd = False
                try:
                    is_pwd = bool(getattr(child, "is_password", lambda: False)()) or "password" in name.lower()
                except Exception:
                    is_pwd = "password" in name.lower()
                if not name and ctype not in ("Edit", "ComboBox"):
                    continue
                cx = int((rect.left + rect.right) // 2)
                cy = int((rect.top + rect.bottom) // 2)
                items.append({
                    "source": "uia",
                    "kind": ctype.lower(),
                    "label": "[Password field]" if is_pwd else (name or f"[{ctype}]"),
                    "x": cx,
                    "y": cy,
                    "bounds": [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)],
                    "is_password": is_pwd,
                })
            except Exception:
                continue
    except Exception:
        pass
    return items


def _render_som_jpeg(raw_img: Image.Image, bounds: list[int], marks: list[dict], max_width: int = 1360, quality: int = 74) -> str:
    """Draw numbered Set-of-Marks [1..N] badges onto the screenshot and return a base64 JPEG data URL."""
    ox, oy = int(bounds[0]), int(bounds[1])
    orig_w, orig_h = raw_img.size
    scale = 1.0
    canvas = raw_img.convert("RGB")
    if max_width and orig_w > max_width:
        scale = max_width / float(orig_w)
        canvas = canvas.resize((max_width, max(1, int(orig_h * scale))), Image.Resampling.LANCZOS)

    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 13)
    except Exception:
        font = ImageFont.load_default()

    for m in marks:
        b = m["bounds"]
        x1 = int((b[0] - ox) * scale)
        y1 = int((b[1] - oy) * scale)
        x2 = int((b[2] - ox) * scale)
        y2 = int((b[3] - oy) * scale)
        color = (245, 165, 36) if m["kind"] in ("edit", "combobox") else ((52, 211, 153) if m["source"] == "ocr" else (59, 158, 255))
        draw.rectangle([x1, y1, x2, y2], outline=color, width=2)
        tag = str(m["id"])
        tw = max(16, 7 * len(tag) + 6)
        th = 16
        bx = max(0, min(canvas.size[0] - tw, x1))
        by = max(0, y1 - th if y1 >= th else y1)
        draw.rectangle([bx, by, bx + tw, by + th], fill=(12, 14, 22), outline=color, width=1)
        draw.text((bx + 3, by + 1), tag, fill=(255, 255, 255), font=font)

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=max(30, min(92, int(quality))), optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def observe_screen_som(monitor: str | int = "0", include_ocr: bool = True, max_width: int = 1360, max_marks: int = 80) -> dict:
    """Capture screen, merge UIA interactive controls + local Windows OCR, assign [1..N] marks, and render SoM image."""
    from PIL import ImageGrab
    started = time.perf_counter()
    bounds = _monitor_bounds(monitor)
    try:
        raw_img = ImageGrab.grab(bbox=tuple(bounds), all_screens=True)
    except OSError:
        raw_img = Image.new("RGB", (max(320, bounds[2] - bounds[0]), max(200, bounds[3] - bounds[1])), (12, 14, 22))

    uia_items = collect_uia_interactive_controls(max_items=55)
    ocr_data = run_windows_ocr(image=raw_img, origin=(bounds[0], bounds[1])) if include_ocr else {"ok": False, "text": "", "lines": []}

    merged: list[dict] = []
    for u in uia_items:
        merged.append(u)

    for ln in ocr_data.get("lines") or []:
        if len(merged) >= max_marks:
            break
        txt = ln["text"].strip()
        if len(txt) < 2:
            continue
        cx, cy = ln["cx"], ln["cy"]
        # Skip if already covered closely by a UIA control
        if any(abs(cx - ex["x"]) < 28 and abs(cy - ex["y"]) < 20 for ex in merged):
            continue
        merged.append({
            "source": "ocr",
            "kind": "text",
            "label": txt[:90],
            "x": cx,
            "y": cy,
            "bounds": ln["bounds"],
            "is_password": False,
        })

    marks = []
    mark_map = {}
    for idx, item in enumerate(merged[:max_marks], 1):
        entry = {"id": idx, **item}
        marks.append(entry)
        mark_map[idx] = entry

    som_url = _render_som_jpeg(raw_img, bounds, marks, max_width=max_width)
    active_title = pc_control.get_active_window_title()
    open_wins = pc_control.list_open_windows()[:20]

    snapshot = {
        "ok": True,
        "at": time.time(),
        "elapsed_ms": round((time.perf_counter() - started) * 1000),
        "bounds": bounds,
        "width": bounds[2] - bounds[0],
        "height": bounds[3] - bounds[1],
        "active_window": active_title,
        "open_windows": [{"title": w["title"], "active": w["active"], "minimized": w["minimized"]} for w in open_wins],
        "marks": marks,
        "mark_count": len(marks),
        "ocr_text": ocr_data.get("text", ""),
        "som_image_url": som_url,
    }
    with _OBS_LOCK:
        _LAST_OBS.update(snapshot, mark_map=mark_map)
    return snapshot


def get_cached_mark(mark_id: int) -> dict | None:
    with _OBS_LOCK:
        mmap = _LAST_OBS.get("mark_map") or {}
        return mmap.get(int(mark_id))


def find_target_on_screen(query: str, refresh: bool = True) -> dict | None:
    """Find a button, field, or visible text on screen matching `query` via UIA + Windows OCR."""
    q = str(query or "").strip().lower()
    if not q:
        return None
    obs = observe_screen_som(monitor="0", include_ocr=True) if refresh or (time.time() - _LAST_OBS.get("at", 0) > 4.0) else _LAST_OBS
    marks = obs.get("marks") or []
    exact = next((m for m in marks if m["label"].lower() == q), None)
    if exact:
        return exact
    starts = next((m for m in marks if m["label"].lower().startswith(q)), None)
    if starts:
        return starts
    contains = next((m for m in marks if q in m["label"].lower()), None)
    return contains


# =====================================================================
# 3. 3-TIER SAFETY CLASSIFIER (GREEN / YELLOW / RED)
# =====================================================================

def classify_pc_action(action: str, target_label: str = "", value: str = "", is_password: bool = False) -> tuple[str, str]:
    """Return ('green' | 'yellow' | 'red', reason)."""
    act = str(action or "").lower()
    combined = f"{target_label} {value}".strip()
    if is_password and act in ("type", "type_mark", "paste"):
        return "red", "Typing into password fields is blocked for credential safety."
    if _RED_PATTERNS.search(combined):
        return "red", "Destructive system/disk action is blocked."
    if act in ("click", "click_mark", "double_click", "type_mark", "click_text") and _YELLOW_UI_LABELS.search(target_label or ""):
        return "yellow", f"High-impact UI target '{target_label}' requires user approval."
    if act == "hotkey" and str(value or target_label).strip().lower() in ("alt+f4", "ctrl+shift+del"):
        return "yellow", f"Shortcut '{value or target_label}' can close apps or clear data."
    return "green", "Safe desktop navigation/interaction."


# =====================================================================
# 4. SINGLE-STEP ACTION EXECUTOR
# =====================================================================

def execute_pc_step(step: dict, approved: bool = False) -> dict:
    """Execute one structured Computer-Use step with FailSafe & 3-Tier Safety enforcement."""
    if pc_control.is_failsafe_triggered():
        return {"ok": False, "aborted": True, "safety": "red", "message": "Stopped by physical corner failsafe (cursor at top-left 0,0)."}

    action = str(step.get("action") or "").strip().lower()
    mark_id = step.get("mark") or step.get("mark_id")
    target = str(step.get("target") or "").strip()
    value = str(step.get("value") or step.get("text") or "")
    button = str(step.get("button") or "left").lower()

    resolved_mark = None
    if mark_id is not None:
        try:
            resolved_mark = get_cached_mark(int(mark_id))
        except (TypeError, ValueError):
            resolved_mark = None
        if not resolved_mark:
            return {"ok": False, "safety": "green", "message": f"Mark #{mark_id} not found in latest observation."}
        target = resolved_mark["label"]

    safety, reason = classify_pc_action(
        action,
        target_label=target,
        value=value,
        is_password=bool(resolved_mark and resolved_mark.get("is_password")),
    )
    if safety == "red":
        return {"ok": False, "blocked": True, "safety": "red", "message": reason}
    if safety == "yellow" and not approved:
        return {"ok": False, "needs_approval": True, "safety": "yellow", "reason": reason, "step": step, "target_label": target}

    if action == "click_mark" and resolved_mark:
        msg, ok = pc_control.click_at(resolved_mark["x"], resolved_mark["y"], button=button, double=bool(step.get("double", False)))
        return {"ok": ok, "safety": safety, "message": f"{msg} [{resolved_mark['label']}]"}

    if action == "type_mark" and resolved_mark:
        pc_control.click_at(resolved_mark["x"], resolved_mark["y"], button="left")
        time.sleep(0.08)
        msg, ok = pc_control.type_text(value)
        if ok and step.get("press_enter"):
            pc_control.press_hotkey("Enter")
        return {"ok": ok, "safety": safety, "message": f"Clicked '{resolved_mark['label']}' and {msg.lower()}"}

    if action == "click_text":
        found = find_target_on_screen(target, refresh=True)
        if not found:
            return {"ok": False, "safety": safety, "message": f"Could not find '{target}' on screen via UIA or OCR."}
        s2, r2 = classify_pc_action("click_mark", found["label"], "", bool(found.get("is_password")))
        if s2 == "red":
            return {"ok": False, "blocked": True, "safety": "red", "message": r2}
        if s2 == "yellow" and not approved:
            return {"ok": False, "needs_approval": True, "safety": "yellow", "reason": r2, "step": step, "target_label": found["label"]}
        msg, ok = pc_control.click_at(found["x"], found["y"], button=button, double=bool(step.get("double", False)))
        return {"ok": ok, "safety": s2, "message": f"{msg} (matched '{found['label']}')"}

    if action in ("click", "double_click", "right_click", "middle_click"):
        x, y = int(step.get("x", 0)), int(step.get("y", 0))
        btn = "right" if action == "right_click" else ("middle" if action == "middle_click" else button)
        dbl = action == "double_click" or bool(step.get("double", False))
        msg, ok = pc_control.click_at(x, y, button=btn, double=dbl)
        return {"ok": ok, "safety": safety, "message": msg}

    if action == "hover":
        msg, ok = pc_control.hover_at(int(step.get("x", 0)), int(step.get("y", 0)))
        return {"ok": ok, "safety": safety, "message": msg}

    if action == "drag":
        msg, ok = pc_control.drag_and_drop(
            int(step.get("x1", 0)), int(step.get("y1", 0)),
            int(step.get("x2", 0)), int(step.get("y2", 0)),
            button=button,
        )
        return {"ok": ok, "safety": safety, "message": msg}

    if action == "scroll":
        cx, cy = pc_control.cursor_position()
        x = int(step.get("x", cx))
        y = int(step.get("y", cy))
        delta = int(step.get("delta", -360))
        msg, ok = pc_control.scroll_at(x, y, delta=delta)
        return {"ok": ok, "safety": safety, "message": msg}

    if action in ("type", "paste"):
        msg, ok = pc_control.paste_text(value) if action == "paste" else pc_control.type_text(value)
        if ok and step.get("press_enter"):
            pc_control.press_hotkey("Enter")
        return {"ok": ok, "safety": safety, "message": msg}

    if action == "hotkey":
        msg, ok = pc_control.press_hotkey(value or target)
        return {"ok": ok, "safety": safety, "message": msg}

    if action == "open_app":
        msg, ok = pc_control.launch_installed_app(target or value)
        return {"ok": ok, "safety": safety, "message": msg}

    if action == "open_url":
        import webbrowser
        url = target or value
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url
        webbrowser.open(url)
        return {"ok": True, "safety": safety, "message": f"Opened URL {url}."}

    if action == "focus_window":
        msg, ok = pc_control.focus_window(target or value)
        return {"ok": ok, "safety": safety, "message": msg}

    if action in ("window", "snap_window"):
        msg, ok = pc_control.control_window(value or step.get("mode") or "maximize", title_query=target)
        return {"ok": ok, "safety": safety, "message": msg}

    if action == "fill_dialog":
        msg, ok = pc_control.fill_file_dialog(value or target)
        return {"ok": ok, "safety": safety, "message": msg}

    if action == "media":
        msg, ok = pc_control.system_media_action(target or value)
        return {"ok": ok, "safety": safety, "message": msg}

    if action == "wait":
        secs = max(0.2, min(5.0, float(step.get("seconds") or 1.0)))
        time.sleep(secs)
        return {"ok": True, "safety": "green", "message": f"Waited {secs:.1f}s."}

    return {"ok": False, "safety": "green", "message": f"Unsupported computer-use action '{action}'."}


# =====================================================================
# 5. CLOSED-LOOP OBSERVE -> THINK -> ACT -> VERIFY AUTONOMOUS OPERATOR
# =====================================================================

_OPERATOR_SYSTEM_PROMPT = (
    "You are Atlas PC Operator, an autonomous closed-loop Windows computer-use agent. "
    "At each step you receive the user's goal, past actions, active window, open windows, "
    "numbered interactive Set-of-Marks [id] controls/text with exact screen coordinates, and OCR text. "
    "Decide ONLY the single best next step to move closer to completing the goal, or finish if the goal is satisfied. "
    "Prefer click_mark / type_mark over raw (x,y) whenever a matching mark [id] exists. "
    "Never guess or type passwords. "
    "Return ONLY valid JSON with fields: "
    '{"thought":"brief reason","action":"click_mark|type_mark|click_text|click|double_click|right_click|drag|scroll|type|hotkey|open_app|open_url|focus_window|snap_window|media|wait|done",'
    '"mark":null,"target":"","value":"","press_enter":false,"x":0,"y":0,"delta":-360,"summary":"final summary when action is done"}'
)


class ComputerUseOperator:
    def __init__(self):
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._approval_event = threading.Event()
        self._approved_flag = False
        self._thread: threading.Thread | None = None
        self._state: dict = {
            "id": "",
            "state": "idle",
            "goal": "",
            "bot_id": "atlas",
            "step_count": 0,
            "max_steps": 12,
            "steps": [],
            "pending_approval": None,
            "summary": "",
            "active_window": "",
            "updated_at": 0.0,
        }

    def snapshot(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._state))

    def stop(self) -> dict:
        self._cancel.set()
        self._approved_flag = False
        self._approval_event.set()
        with self._lock:
            if self._state["state"] in ("running", "awaiting_approval"):
                self._state["state"] = "stopped"
                self._state["summary"] = "Stopped by user."
                self._state["pending_approval"] = None
                self._state["updated_at"] = time.time()
            return json.loads(json.dumps(self._state))

    def approve(self, approve: bool = True) -> dict:
        with self._lock:
            if self._state["state"] != "awaiting_approval":
                return json.loads(json.dumps(self._state))
            self._approved_flag = bool(approve)
            self._approval_event.set()
        time.sleep(0.1)
        return self.snapshot()

    def start_goal(self, goal: str, *, max_steps: int = 12, bot_id: str = "atlas", llm_completer=None) -> dict:
        clean_goal = str(goal or "").strip()[:1000]
        if not clean_goal:
            raise ValueError("Provide a computer-use goal")
        with self._lock:
            if self._state["state"] in ("running", "awaiting_approval") and self._thread and self._thread.is_alive():
                raise RuntimeError("Computer-Use Operator is already running a goal. Stop or finish it first.")
            self._cancel.clear()
            self._approval_event.clear()
            self._approved_flag = False
            self._state = {
                "id": "cu-" + uuid.uuid4().hex[:10],
                "state": "running",
                "goal": clean_goal,
                "bot_id": bot_id,
                "step_count": 0,
                "max_steps": max(1, min(25, int(max_steps or 12))),
                "steps": [],
                "pending_approval": None,
                "summary": "",
                "active_window": pc_control.get_active_window_title(),
                "updated_at": time.time(),
            }
            self._thread = threading.Thread(
                target=self._loop,
                args=(clean_goal, self._state["max_steps"], llm_completer),
                daemon=True,
                name="atlas-computer-use",
            )
            self._thread.start()
            return json.loads(json.dumps(self._state))

    def _plan_local_deterministic(self, goal: str, step_idx: int, obs: dict) -> dict | None:
        """Fallback planner when running in local_only mode without a connected cloud LLM."""
        clauses = [c.strip() for c in re.split(r"\s+(?:and\s+then|then)\s+|\s*;\s*", goal, flags=re.I) if c.strip()]
        if step_idx >= len(clauses):
            return {"thought": "All deterministic clauses completed.", "action": "done", "summary": f"Completed {len(clauses)} desktop step(s)."}
        clause = clauses[step_idx]
        low = clause.lower()
        m_open = re.fullmatch(r"(?:open|launch|start)\s+(.+)", clause, re.I)
        if m_open:
            return {"thought": f"Launching {m_open.group(1)}", "action": "open_app", "target": m_open.group(1).strip()}
        m_click_mark = re.fullmatch(r"click\s+(?:mark\s+|#)(\d+)", low)
        if m_click_mark:
            return {"thought": f"Clicking mark #{m_click_mark.group(1)}", "action": "click_mark", "mark": int(m_click_mark.group(1))}
        m_click = re.fullmatch(r"(double\s+click|right\s+click|click)(?:\s+on)?\s+['\"]?(.+?)['\"]?", clause, re.I)
        if m_click:
            verb = m_click.group(1).lower()
            return {
                "thought": f"Locating '{m_click.group(2)}' on screen",
                "action": "click_text",
                "target": m_click.group(2).strip(),
                "button": "right" if "right" in verb else "left",
                "double": "double" in verb,
            }
        m_type = re.fullmatch(r"(?:type|write|paste)\s+['\"]?(.+?)['\"]?(?:\s+and\s+press\s+enter)?", clause, re.I)
        if m_type:
            return {
                "thought": "Typing text into focused element",
                "action": "type",
                "value": m_type.group(1),
                "press_enter": low.endswith("and press enter"),
            }
        m_key = re.fullmatch(r"press\s+(.+)", clause, re.I)
        if m_key:
            return {"thought": f"Pressing {m_key.group(1)}", "action": "hotkey", "value": m_key.group(1).strip()}
        m_snap = re.fullmatch(r"(?:snap\s+window\s+(left|right)|(maximize|minimize|restore|close)\s+window)", low)
        if m_snap:
            mode = f"snap_{m_snap.group(1)}" if m_snap.group(1) else m_snap.group(2)
            return {"thought": f"Window control: {mode}", "action": "snap_window", "value": mode}
        if step_idx == 0:
            return {"thought": "No cloud LLM connected for open-ended reasoning; reporting screen state.", "action": "done",
                    "summary": f"Observed '{obs.get('active_window')}' with {obs.get('mark_count', 0)} interactive/OCR marks. Connect a model or use explicit clauses (e.g. 'open notepad then type hello')."}
        return {"thought": "Finished.", "action": "done", "summary": "Completed."}

    def _loop(self, goal: str, max_steps: int, llm_completer):
        try:
            for step_idx in range(max_steps):
                if self._cancel.is_set():
                    return
                if pc_control.is_failsafe_triggered():
                    with self._lock:
                        self._state["state"] = "stopped"
                        self._state["summary"] = "Aborted by physical corner failsafe (cursor at 0,0)."
                        self._state["updated_at"] = time.time()
                    return

                obs = observe_screen_som(monitor="0", include_ocr=True, max_width=1280)
                with self._lock:
                    self._state["active_window"] = obs.get("active_window", "")
                    self._state["updated_at"] = time.time()
                    history_steps = list(self._state["steps"])

                plan = None
                if callable(llm_completer):
                    compact_marks = [
                        {"id": m["id"], "kind": m["kind"], "label": m["label"], "x": m["x"], "y": m["y"]}
                        for m in (obs.get("marks") or [])[:65]
                    ]
                    llm_state = {
                        "goal": goal,
                        "step_number": step_idx + 1,
                        "max_steps": max_steps,
                        "active_window": obs.get("active_window"),
                        "open_windows": obs.get("open_windows", [])[:12],
                        "marks": compact_marks,
                        "ocr_excerpt": (obs.get("ocr_text") or "")[:2500],
                        "previous_steps": history_steps[-8:],
                    }
                    try:
                        raw = llm_completer(_OPERATOR_SYSTEM_PROMPT, llm_state, obs)
                        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(raw or "").strip(), flags=re.I)
                        plan = json.loads(cleaned)
                    except Exception:
                        plan = None

                if not isinstance(plan, dict):
                    plan = self._plan_local_deterministic(goal, step_idx, obs)

                act_name = str(plan.get("action") or "done").strip().lower()
                thought = str(plan.get("thought") or "")[:240]
                if act_name == "done":
                    with self._lock:
                        self._state["state"] = "completed"
                        self._state["summary"] = str(plan.get("summary") or thought or "Goal completed.")[:500]
                        self._state["updated_at"] = time.time()
                    return

                outcome = execute_pc_step(plan, approved=False)
                if outcome.get("needs_approval"):
                    with self._lock:
                        self._state["state"] = "awaiting_approval"
                        self._state["pending_approval"] = {
                            "reason": outcome.get("reason"),
                            "action": act_name,
                            "target": outcome.get("target_label") or plan.get("target") or "",
                            "thought": thought,
                        }
                        self._state["updated_at"] = time.time()
                    self._approval_event.clear()
                    self._approval_event.wait(timeout=120)
                    if self._cancel.is_set() or not self._approved_flag:
                        with self._lock:
                            self._state["state"] = "stopped"
                            self._state["pending_approval"] = None
                            self._state["summary"] = "Action declined or timed out awaiting approval."
                            self._state["updated_at"] = time.time()
                        return
                    with self._lock:
                        self._state["state"] = "running"
                        self._state["pending_approval"] = None
                    outcome = execute_pc_step(plan, approved=True)

                step_record = {
                    "step": step_idx + 1,
                    "thought": thought,
                    "action": act_name,
                    "target": str(plan.get("target") or plan.get("mark") or plan.get("value") or "")[:120],
                    "ok": bool(outcome.get("ok")),
                    "message": str(outcome.get("message") or "")[:240],
                    "at": round(time.time(), 2),
                }
                with self._lock:
                    self._state["steps"].append(step_record)
                    self._state["step_count"] = len(self._state["steps"])
                    self._state["updated_at"] = time.time()

                if outcome.get("aborted") or outcome.get("blocked"):
                    with self._lock:
                        self._state["state"] = "stopped"
                        self._state["summary"] = step_record["message"]
                        self._state["updated_at"] = time.time()
                    return

                time.sleep(0.45)  # Allow UI to settle before next observation

            with self._lock:
                self._state["state"] = "completed"
                self._state["summary"] = f"Reached maximum step limit ({max_steps} steps)."
                self._state["updated_at"] = time.time()
        except Exception as exc:
            with self._lock:
                self._state["state"] = "failed"
                self._state["summary"] = f"Operator error: {exc}"[:300]
                self._state["updated_at"] = time.time()


OPERATOR = ComputerUseOperator()


# =====================================================================
# 6. "WATCH ME ONCE" FULL-DESKTOP MACRO & SKILL RECORDER
# =====================================================================

class DesktopRecorder:
    def __init__(self):
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = {"state": "idle", "steps": [], "started_at": 0.0}

    def snapshot(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._state))

    def start(self) -> dict:
        with self._lock:
            if self._state["state"] == "recording" and self._thread and self._thread.is_alive():
                return json.loads(json.dumps(self._state))
            self._stop.clear()
            self._state = {"state": "recording", "steps": [], "started_at": time.time()}
            self._thread = threading.Thread(target=self._watch_clicks, daemon=True, name="atlas-desktop-recorder")
            self._thread.start()
            return json.loads(json.dumps(self._state))

    def stop(self) -> dict:
        self._stop.set()
        with self._lock:
            if self._state["state"] == "recording":
                self._state["state"] = "draft" if self._state["steps"] else "idle"
            return json.loads(json.dumps(self._state))

    def discard(self) -> dict:
        self._stop.set()
        with self._lock:
            self._state = {"state": "idle", "steps": [], "started_at": 0.0}
            return json.loads(json.dumps(self._state))

    def _inspect_element_at(self, x: int, y: int) -> tuple[str, str, bool]:
        """Return (control_name, control_type, is_password) at (x, y) using UIA if available."""
        try:
            import sys
            if not hasattr(sys, "coinit_flags"):
                sys.coinit_flags = 2
            from pywinauto import Desktop
            elem = Desktop(backend="uia").from_point(x, y)
            info = elem.element_info
            name = " ".join(str(info.name or "").split())[:80]
            ctype = str(info.control_type or "")
            is_pwd = "password" in name.lower()
            return name, ctype, is_pwd
        except Exception:
            return "", "", False

    def _watch_clicks(self):
        user32 = ctypes.windll.user32
        was_down = False
        last_win = ""
        while not self._stop.is_set():
            try:
                down = (user32.GetAsyncKeyState(0x01) & 0x8000) != 0
                if down and not was_down:
                    x, y = pc_control.cursor_position()
                    win_title = pc_control.get_active_window_title()
                    name, ctype, is_pwd = self._inspect_element_at(x, y)
                    if not is_pwd and "Stop recording" not in name:
                        with self._lock:
                            if len(self._state["steps"]) < 30:
                                if win_title and win_title != last_win and win_title != "No active window.":
                                    self._state["steps"].append({"action": "focus_window", "target": win_title[:100]})
                                    last_win = win_title
                                if name and ctype in ("Button", "Hyperlink", "MenuItem", "TabItem", "CheckBox"):
                                    self._state["steps"].append({"action": "click_text", "target": name, "window": win_title[:100]})
                                else:
                                    self._state["steps"].append({"action": "click", "x": x, "y": y, "target": name or f"({x}, {y})", "window": win_title[:100]})
                was_down = down
            except Exception:
                pass
            time.sleep(0.04)


RECORDER = DesktopRecorder()


def _macros_file(data_dir: Path) -> Path:
    return Path(data_dir) / "computer-use-macros.json"


def list_macros(data_dir: Path) -> list[dict]:
    p = _macros_file(data_dir)
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
        return items if isinstance(items, list) else []
    except Exception:
        return []


def save_recorded_macro(data_dir: Path, name: str, steps: list[dict] | None = None) -> dict:
    clean_name = " ".join(str(name or "").split())[:80]
    if not clean_name:
        raise ValueError("Provide a name for the recorded desktop skill")
    rec_steps = steps if steps is not None else RECORDER.snapshot().get("steps", [])
    if not rec_steps:
        raise ValueError("Record at least one desktop step before saving")
    macro = {
        "id": re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-")[:48] or ("macro-" + uuid.uuid4().hex[:6]),
        "name": clean_name,
        "steps": rec_steps[:30],
        "created_at": int(time.time()),
    }
    existing = [m for m in list_macros(data_dir) if m.get("id") != macro["id"]]
    existing.insert(0, macro)
    p = _macros_file(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(existing[:50], indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    RECORDER.discard()
    return macro


def update_macro(data_dir: Path, macro_id: str, payload: dict) -> dict:
    """Watch & Learn: edit name, description, parameters, or step sequence of a recorded desktop workflow."""
    existing = list_macros(data_dir)
    target = next((m for m in existing if m.get("id") == macro_id), None)
    if not target:
        raise ValueError(f"Workflow '{macro_id}' not found")
    if "name" in payload and str(payload["name"]).strip():
        target["name"] = " ".join(str(payload["name"]).split())[:80]
    if "description" in payload:
        target["description"] = str(payload.get("description") or "").strip()[:400]
    if "steps" in payload and isinstance(payload["steps"], list):
        cleaned_steps = []
        for st in payload["steps"][:40]:
            if isinstance(st, dict) and st.get("action"):
                cleaned_steps.append(st)
        if not cleaned_steps:
            raise ValueError("Workflow must keep at least one valid step")
        target["steps"] = cleaned_steps
    target["updated_at"] = int(time.time())
    p = _macros_file(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    return target


def delete_macro(data_dir: Path, macro_id: str) -> list[dict]:
    existing = [m for m in list_macros(data_dir) if m.get("id") != macro_id]
    p = _macros_file(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    return existing


def replay_macro(data_dir: Path, name_or_id: str, *, approved: bool = False) -> dict:
    """Replay a Watch & Learn workflow and return a verified ExecutionResult (never ok: True when a step fails)."""
    from execution_contract import ExecutionResult
    from permission_engine import PermissionEngine

    q = str(name_or_id or "").strip().lower()
    macros = list_macros(data_dir)
    match = next((m for m in macros if m["id"] == q or m["name"].lower() == q or q in m["name"].lower()), None)
    if not match:
        raise ValueError(f"Desktop workflow '{name_or_id}' not found")

    pe = PermissionEngine.instance(data_dir)
    gate = pe.evaluate_action(actor="atlas", category="macro", action="replay_workflow", target=match["name"], approved=approved)
    steps = list(match.get("steps") or [])
    total = len(steps)
    if not gate["allowed"]:
        res = ExecutionResult(
            status="blocked",
            verified=False,
            steps_completed=0,
            steps_total=total,
            error=gate["reason"],
            retryable=False,
            output=gate["reason"],
        ).to_dict()
        res["macro"] = match["name"]
        res["results"] = []
        return res

    results = []
    completed = 0
    failed_err = None
    started = time.perf_counter()
    for idx, st in enumerate(steps):
        out = execute_pc_step(st, approved=approved)
        msg = str(out.get("message") or "")
        results.append(msg)
        if not out.get("ok"):
            failed_err = msg or f"Step {idx + 1} ({st.get('action', 'step')}) failed"
            break
        completed += 1
        time.sleep(0.25)

    elapsed = round((time.perf_counter() - started) * 1000)
    all_ok = (failed_err is None and completed == total and total > 0)
    exec_res = ExecutionResult(
        status="completed" if all_ok else ("partial" if completed > 0 else "failed"),
        verified=all_ok,
        steps_completed=completed,
        steps_total=total,
        error=failed_err if not all_ok else None,
        retryable=not all_ok,
        output="; ".join(r for r in results if r) or (match["name"] + (" completed." if all_ok else " failed.")),
        evidence={"workflow_id": match["id"], "workflow_name": match["name"], "step_messages": results},
        elapsed_ms=elapsed,
    ).to_dict()
    exec_res["macro"] = match["name"]
    exec_res["results"] = results
    return exec_res


# =====================================================================
# 7. NATURAL-LANGUAGE CHAT & VOICE HANDLER FOR ATLAS & ALL BOTS
# =====================================================================

def handle_chat_command(data_dir: Path, message: str, settings: dict | None = None, llm_completer=None) -> tuple[str, str] | None:
    """Handle natural-language Computer-Use, OCR, Set-of-Marks, Media, Window & PC Operator commands."""
    cfg = settings or {}
    cmd = str(message or "").strip()
    if not cmd:
        return None
    clean = re.sub(r"^(?:(?:hey|hi|ok|okay)\s+)?atlas[\s,:-]*", "", cmd, flags=re.I).strip(" .!?")
    low = clean.lower()

    # 1. Stop / Approve operator
    if re.fullmatch(r"(?:stop|abort|cancel)\s+(?:pc\s+operator|computer\s+use|desktop\s+operator)", low):
        st = OPERATOR.stop()
        return f"PC Operator stopped ({st.get('step_count', 0)} step(s) executed).", "computer_use"

    if re.fullmatch(r"approve\s+(?:pc\s+action|computer\s+use|operator)", low):
        st = OPERATOR.approve(True)
        return f"Approved pending PC action. Operator state: {st.get('state')}.", "computer_use"

    if re.fullmatch(r"(?:pc\s+operator|computer\s+use)\s+status", low):
        st = OPERATOR.snapshot()
        return (
            f"**PC Operator Status:** `{st['state']}` · Goal: {st['goal'] or 'None'} · "
            f"Steps: {st['step_count']}/{st['max_steps']} · Window: {st['active_window'] or 'N/A'}"
        ), "computer_use"

    # 2. Local Windows OCR screen reading
    if re.fullmatch(r"(?:ocr(?:\s+my)?\s+screen|read\s+(?:all\s+)?text\s+on\s+(?:my\s+)?screen|extract\s+text\s+from\s+(?:my\s+)?screen|scan\s+screen\s+text)", low):
        if not cfg.get("screen_access_enabled", True):
            raise RuntimeError("Screen access is off in Atlas Settings")
        ocr = run_windows_ocr(monitor="0")
        if not ocr.get("ok") or not ocr.get("text"):
            return "No readable text detected on the primary display via Windows OCR.", "screen"
        return f"### 🔍 Windows OCR Screen Text ({ocr['line_count']} lines, {ocr['elapsed_ms']} ms)\n\n{ocr['text'][:3500]}", "screen"

    # 3. Set-of-Marks (SoM) inspection
    if re.fullmatch(r"(?:show\s+screen\s+marks|scan\s+screen\s+(?:marks|controls|elements)|inspect\s+screen\s+controls|set\s+of\s+marks)", low):
        if not cfg.get("screen_access_enabled", True):
            raise RuntimeError("Screen access is off in Atlas Settings")
        obs = observe_screen_som(monitor="0", include_ocr=True)
        preview = "\n".join(f"- **[#{m['id']}]** ({m['kind']}) `{m['label']}` at `({m['x']}, {m['y']})`" for m in obs["marks"][:30])
        return (
            f"### 🎯 Screen Set-of-Marks (`{obs['active_window']}` — {obs['mark_count']} targets in {obs['elapsed_ms']} ms)\n"
            f"{preview}\n\nSay `click mark <number>` or `click on <label>` to interact."
        ), "screen"

    # 4. System Volume & Media transport (English + Hinglish)
    media_match = re.fullmatch(
        r"(volume\s+up|volume\s+down|mute|unmute|mute\s+audio|play\s+pause|pause\s+media|resume\s+media|next\s+track|previous\s+track|"
        r"volume\s+badhao|awaaz\s+badhao|volume\s+kam\s+karo|awaaz\s+kam\s+karo)",
        low,
    )
    if media_match:
        if not cfg.get("system_control_enabled", True):
            raise RuntimeError("System control is off in Atlas Settings")
        phrase = media_match.group(1)
        mapped = {
            "volume badhao": "volume_up", "awaaz badhao": "volume_up",
            "volume kam karo": "volume_down", "awaaz kam karo": "volume_down",
            "mute audio": "mute", "pause media": "play_pause", "resume media": "play_pause",
        }.get(phrase, phrase.replace(" ", "_"))
        msg, _ = pc_control.system_media_action(mapped)
        return msg, "pc"

    # 5. Window Management (list / focus / snap / maximize / close)
    if re.fullmatch(r"(?:list\s+open\s+windows|show\s+open\s+windows)", low):
        if not cfg.get("screen_access_enabled", True):
            raise RuntimeError("Screen access is off in Atlas Settings")
        wins = pc_control.list_open_windows()
        if not wins:
            return "No visible desktop windows found.", "pc"
        lines = [f"- {'**(Active)** ' if w['active'] else ''}{w['title']}" for w in wins[:20]]
        return "Open desktop windows:\n" + "\n".join(lines), "pc"

    win_ctrl = re.fullmatch(r"(?:(maximize|minimize|restore|close)\s+(?:active\s+)?window|snap\s+(?:active\s+)?window\s+(left|right))", low)
    if win_ctrl:
        if not cfg.get("system_control_enabled", True):
            raise RuntimeError("System control is off in Atlas Settings")
        act = win_ctrl.group(1) or f"snap_{win_ctrl.group(2)}"
        msg, _ = pc_control.control_window(act)
        return msg, "pc"

    focus_m = re.fullmatch(r"(?:switch\s+to|focus(?:\s+window)?)\s+(.+)", clean, re.I)
    if focus_m:
        if not cfg.get("system_control_enabled", True):
            raise RuntimeError("System control is off in Atlas Settings")
        msg, _ = pc_control.focus_window(focus_m.group(1).strip())
        return msg, "pc"

    # 6. Direct Mark Click / Text Click / Drag / Hotkey
    mark_click = re.fullmatch(r"(double\s+click|right\s+click|click)\s+(?:mark\s+|#)(\d+)", low)
    if mark_click:
        if not cfg.get("system_control_enabled", True) or not cfg.get("screen_access_enabled", True):
            raise RuntimeError("Enable Screen access and System control in Settings first")
        verb = mark_click.group(1)
        out = execute_pc_step({
            "action": "click_mark",
            "mark": int(mark_click.group(2)),
            "button": "right" if "right" in verb else "left",
            "double": "double" in verb,
        })
        return out["message"], "computer_use"

    text_click = re.fullmatch(r"(double\s+click|right\s+click|click)\s+on\s+['\"]?(.+?)['\"]?", clean, re.I)
    if text_click and not re.search(r"\band\s+", clean, re.I):
        if not cfg.get("system_control_enabled", True) or not cfg.get("screen_access_enabled", True):
            raise RuntimeError("Enable Screen access and System control in Settings first")
        verb = text_click.group(1).lower()
        out = execute_pc_step({
            "action": "click_text",
            "target": text_click.group(2).strip(),
            "button": "right" if "right" in verb else "left",
            "double": "double" in verb,
        })
        if out.get("needs_approval"):
            return f"⚠️ Approval required: {out['reason']}", "computer_use"
        return out["message"], "computer_use"

    # 7. Desktop Macro Recorder ("watch how I do this" / "start desktop recording")
    if re.fullmatch(r"(?:start\s+desktop\s+recording|watch\s+(?:how\s+i\s+do\s+this|me\s+on\s+desktop)|record\s+desktop\s+(?:skill|workflow|macro))", low):
        if not cfg.get("system_control_enabled", True) or not cfg.get("screen_access_enabled", True):
            raise RuntimeError("Enable Screen access and System control in Settings first")
        RECORDER.start()
        return "Desktop recording started across all Windows apps. Perform your clicks, then say 'stop desktop recording'.", "computer_use"

    if re.fullmatch(r"(?:stop|finish)\s+desktop\s+recording", low):
        st = RECORDER.stop()
        return f"Desktop recording stopped ({len(st.get('steps', []))} step(s) captured). Say 'save desktop recording as <name>' to save it.", "computer_use"

    save_rec = re.fullmatch(r"save\s+desktop\s+(?:recording|macro|skill)\s+as\s+(.+)", clean, re.I)
    if save_rec:
        macro = save_recorded_macro(data_dir, save_rec.group(1).strip())
        return f"Saved desktop workflow '{macro['name']}' ({len(macro['steps'])} steps). Run it anytime with 'run desktop macro {macro['name']}'.", "computer_use"

    run_rec = re.fullmatch(r"(?:run|replay)\s+desktop\s+(?:macro|workflow|skill)\s+(.+)", clean, re.I)
    if run_rec:
        if not cfg.get("system_control_enabled", True) or not cfg.get("screen_access_enabled", True):
            raise RuntimeError("Enable Screen access and System control in Settings first")
        res = replay_macro(data_dir, run_rec.group(1).strip())
        return f"Replayed desktop workflow '{res['macro']}':\n" + "\n".join(f"- {r}" for r in res["results"]), "computer_use"

    if re.fullmatch(r"list\s+desktop\s+(?:macros|workflows)", low):
        macros = list_macros(data_dir)
        if not macros:
            return "No saved desktop workflows yet. Say 'start desktop recording' to teach one.", "computer_use"
        return "Saved desktop workflows:\n" + "\n".join(f"- **{m['name']}** ({len(m.get('steps', []))} steps)" for m in macros), "computer_use"

    # 8. Autonomous Closed-Loop PC Operator Trigger
    op_match = re.fullmatch(r"(?:computer\s+use|pc\s+operator|do\s+on\s+(?:my\s+)?(?:pc|computer)|use\s+(?:my\s+)?(?:pc|computer)\s+to|autonomous\s+pc)\s*[:\-]?\s*(.+)", clean, re.I)
    if op_match:
        if not cfg.get("system_control_enabled", True) or not cfg.get("screen_access_enabled", True):
            raise RuntimeError("Enable Screen access and System control in Settings first")
        goal = op_match.group(1).strip()
        st = OPERATOR.start_goal(goal, max_steps=12, llm_completer=llm_completer)
        return (
            f"Started **Atlas PC Operator** (`{st['id']}`) on goal: *{goal}*.\n"
            "Running closed-loop `Observe → Think → Act → Verify` (move mouse to top-left `(0,0)` or say `stop pc operator` anytime to abort)."
        ), "computer_use"

    return None
