"""Atlas Reminders and Proactive Daily Briefing."""
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
import uuid


_LOCK = threading.Lock()
_SCHEDULER_THREAD = None
_RUNNING = False

TOAST_SCRIPT = Path(__file__).resolve().parent / "toast.ps1"


def _load_reminders(data_dir: Path) -> list:
    path = data_dir / "reminders.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_reminders(data_dir: Path, reminders: list):
    path = data_dir / "reminders.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(reminders, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def parse_reminder_text(text: str, now: datetime = None):
    """Parses natural language reminder requests.
    Returns (reminder_text, due_datetime) or (None, None).
    """
    if now is None:
        now = datetime.now()

    cleaned = text.strip()
    match_prefix = re.match(r"^(?:please\s+)?(?:set\s+a\s+reminder|remind\s+me)\s+(?:to\s+|for\s+|about\s+|that\s+)?", cleaned, re.I)
    body = cleaned[match_prefix.end():].strip() if match_prefix else cleaned

    day_offset = 0
    m_day = re.match(r"^(today|tomorrow)\s+", body, re.I)
    if m_day:
        if m_day.group(1).lower() == "tomorrow":
            day_offset = 1
        body = body[m_day.end():].strip()

    due = None
    reminder_text = None

    # Pattern: "in <N> minute(s)/hour(s)/second(s)/day(s) to <action>"
    m_in_lead = re.match(r"^in\s+(\d+)\s+(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)\s+(?:to\s+|that\s+)?(.+)$", body, re.I)
    if m_in_lead:
        num = int(m_in_lead.group(1))
        unit = m_in_lead.group(2).lower()
        reminder_text = m_in_lead.group(3).strip()
        if "sec" in unit:
            due = now + timedelta(seconds=num)
        elif "min" in unit:
            due = now + timedelta(minutes=num)
        elif "hr" in unit or "hour" in unit:
            due = now + timedelta(hours=num)
        elif "day" in unit:
            due = now + timedelta(days=num)
        return reminder_text, due

    # Pattern: "<action> in <N> minute(s)/hour(s)/second(s)/day(s)"
    m_in_trail = re.search(r"^(.*?)\s+in\s+(\d+)\s+(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)$", body, re.I)
    if m_in_trail:
        reminder_text = m_in_trail.group(1).strip()
        num = int(m_in_trail.group(2))
        unit = m_in_trail.group(3).lower()
        if "sec" in unit:
            due = now + timedelta(seconds=num)
        elif "min" in unit:
            due = now + timedelta(minutes=num)
        elif "hr" in unit or "hour" in unit:
            due = now + timedelta(hours=num)
        elif "day" in unit:
            due = now + timedelta(days=num)
        return reminder_text, due

    # Pattern: "at <time> [tomorrow|today] to <action>" or "<action> at <time> [tomorrow|today]"
    time_regex = r"(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*(today|tomorrow)?"
    
    # Check trail: "<action> at <time>"
    m_at_trail = re.search(r"^(.*?)\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\s*(today|tomorrow)?$", body, re.I)
    if m_at_trail:
        reminder_text = m_at_trail.group(1).strip()
        hour = int(m_at_trail.group(2))
        minute = int(m_at_trail.group(3) or 0)
        ampm = (m_at_trail.group(4) or "").lower()
        day_word = (m_at_trail.group(5) or "").lower()
        
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
            
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if day_offset:
            due += timedelta(days=day_offset)
        elif day_word == "tomorrow" or (not day_word and due <= now):
            due += timedelta(days=1)
        return reminder_text, due

    # Check lead: "at <time> [tomorrow] to <action>"
    m_at_lead = re.match(r"^(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\s*(today|tomorrow)?\s+(?:to\s+|that\s+)?(.+)$", body, re.I)
    if m_at_lead:
        hour = int(m_at_lead.group(1))
        minute = int(m_at_lead.group(2) or 0)
        ampm = (m_at_lead.group(3) or "").lower()
        day_word = (m_at_lead.group(4) or "").lower()
        reminder_text = m_at_lead.group(5).strip()

        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0

        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if day_offset:
            due += timedelta(days=day_offset)
        elif day_word == "tomorrow" or (not day_word and due <= now):
            due += timedelta(days=1)
        return reminder_text, due

    return None, None


def add_reminder(data_dir: Path, text: str, due_time: datetime) -> dict:
    with _LOCK:
        reminders = _load_reminders(data_dir)
        import uuid
        item = {
            "id": str(uuid.uuid4())[:8],
            "text": text,
            "due_timestamp": due_time.timestamp(),
            "due_iso": due_time.strftime("%Y-%m-%d %I:%M %p"),
            "status": "pending",
            "created_at": time.time()
        }
        reminders.append(item)
        _save_reminders(data_dir, reminders)
        return item


def list_reminders(data_dir: Path, status: str = "pending") -> list:
    with _LOCK:
        reminders = _load_reminders(data_dir)
        if status == "all":
            return reminders
        return [r for r in reminders if r.get("status") == status]


def cancel_reminder(data_dir: Path, query: str) -> bool:
    with _LOCK:
        reminders = _load_reminders(data_dir)
        query_lower = query.lower().strip()
        matched = False
        for r in reminders:
            if r.get("status") == "pending":
                if query_lower == r.get("id") or query_lower in r.get("text", "").lower():
                    r["status"] = "cancelled"
                    matched = True
                    break
        if matched:
            _save_reminders(data_dir, reminders)
        return matched


def get_due_reminders(data_dir: Path, now_ts: float = None) -> list:
    if now_ts is None:
        now_ts = time.time()
    with _LOCK:
        reminders = _load_reminders(data_dir)
        due_items = []
        for r in reminders:
            if r.get("status") == "pending" and r.get("due_timestamp", 0) <= now_ts:
                r["status"] = "completed"
                due_items.append(r)
        if due_items:
            _save_reminders(data_dir, reminders)
        return due_items


def trigger_toast(title: str, message: str):
    """Fires a Windows notification via PowerShell helper."""
    if not TOAST_SCRIPT.exists():
        return
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(TOAST_SCRIPT),
             "-Title", title, "-Message", message],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    except Exception:
        pass


def emit_island_event(data_dir: Path, text: str, event_type: str = "assistant") -> dict:
    """Write an island notification payload so the existing bar displays proactive alerts."""
    data_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": f"rem-{int(time.time() * 1000)}-{uuid.uuid4().hex[:4]}",
        "type": event_type,
        "text": str(text or "").strip()[:500],
    }
    target = data_dir / "island-event.json"
    temp = target.with_suffix(".json.tmp")
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temp.replace(target)
    except OSError:
        pass
    return payload


def trigger_due_reminders(data_dir: Path, on_due=None) -> list[dict]:
    """Process all currently due reminders, firing toast, island bar alert, and optional callback."""
    due = get_due_reminders(data_dir)
    for r in due:
        msg = r.get("text", "Reminder!")
        trigger_toast("Atlas Reminder", msg)
        emit_island_event(data_dir, f"Reminder: {msg}")
        if callable(on_due):
            try:
                on_due(r)
            except Exception:
                pass
    return due


def _scheduler_loop(data_dir: Path, interval: float = 5.0, on_due=None):
    global _RUNNING
    while _RUNNING:
        try:
            trigger_due_reminders(data_dir, on_due=on_due)
        except Exception:
            pass
        time.sleep(interval)


def start_scheduler(data_dir: Path, interval: float = 5.0, on_due=None):
    global _SCHEDULER_THREAD, _RUNNING
    with _LOCK:
        if _SCHEDULER_THREAD is not None and _SCHEDULER_THREAD.is_alive():
            return
        _RUNNING = True
        _SCHEDULER_THREAD = threading.Thread(
            target=_scheduler_loop, args=(data_dir, interval, on_due), daemon=True, name="AtlasReminderScheduler"
        )
        _SCHEDULER_THREAD.start()


def stop_scheduler():
    global _RUNNING, _SCHEDULER_THREAD
    _RUNNING = False
    if _SCHEDULER_THREAD and _SCHEDULER_THREAD.is_alive():
        _SCHEDULER_THREAD.join(timeout=2.0)
    _SCHEDULER_THREAD = None


def check_first_morning_briefing(vault: Path, data_dir: Path, server_module=None) -> str | None:
    """Return a daily briefing once per calendar day if not yet briefed today."""
    try:
        from task_memory import preferences, save_preference
        today = datetime.now().strftime("%Y-%m-%d")
        if preferences(data_dir).get("last_briefing_date") == today:
            return None
        save_preference(data_dir, vault, "last_briefing_date", today, journal=False)
        return generate_daily_briefing(vault, data_dir, server_module)
    except Exception:
        return None


def generate_daily_briefing(vault: Path, data_dir: Path, server_module=None) -> str:
    """Generates an on-demand daily briefing and marks today's briefing as delivered."""
    now = datetime.now()
    try:
        from task_memory import save_preference
        save_preference(data_dir, vault, "last_briefing_date", now.strftime("%Y-%m-%d"), journal=False)
    except Exception:
        pass
    greeting = "Good morning" if now.hour < 12 else ("Good afternoon" if now.hour < 17 else "Good evening")
    lines = [f"{greeting}! Here is your daily briefing for {now.strftime('%A, %B %d, %Y (%I:%M %p)')}:\n"]

    # Reminders
    pending = list_reminders(data_dir, status="pending")
    if pending:
        lines.append("**Pending Reminders:**")
        for r in sorted(pending, key=lambda x: x.get("due_timestamp", 0))[:5]:
            lines.append(f"  - {r.get('due_iso')}: {r.get('text')}")
    else:
        lines.append("**Reminders:** No pending reminders.")

    # Overnight / Continuous Learning
    try:
        import continuous_learner
        st = continuous_learner.get_status()
        if st.get("completed_count", 0) > 0:
            recent = st.get("recent_history") or []
            latest = f" (latest: {recent[-1]['title']})" if recent else ""
            lines.append(f"\n**Knowledge Distilled:** {st['completed_count']} topics learned{latest}")
    except Exception:
        pass

    # System Status
    if server_module and hasattr(server_module, "hud_state"):
        try:
            state = server_module.hud_state()
            health = state.get("service_health", {})
            metrics = state.get("metrics", {})
            lines.append(f"\n**System Health:** {health.get('online', 0)}/{health.get('total', 0)} services online | CPU: {metrics.get('cpu', 0):.0f}% | RAM: {metrics.get('ram', 0):.0f}%")
        except Exception:
            pass

    # Google Workspace (if configured)
    try:
        import google_connect
        g_status = google_connect.status()
        if g_status.get("connected"):
            lines.append("\n**Google Workspace:**")
            try:
                cal = google_connect.calendar_upcoming()
                events = cal.get("events", [])
                if events:
                    lines.append("  • Upcoming events: " + ", ".join(events[:3]))
                else:
                    lines.append("  • No upcoming calendar events.")
            except Exception:
                pass

            try:
                mail = google_connect.gmail_recent()
                subjects = mail.get("subjects", [])
                if subjects:
                    lines.append(f"  • Recent emails ({len(subjects)}):")
                    for s in subjects[:3]:
                        lines.append(f"    - {s[:80]}")
            except Exception:
                pass
    except Exception:
        pass

    return "\n".join(lines)

