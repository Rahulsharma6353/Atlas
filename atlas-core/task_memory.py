"""Durable, bounded task memory for Atlas Core."""
import json
import re
import threading
import hashlib
from datetime import datetime
from pathlib import Path


_LOCK = threading.RLock()


def normalize(text):
    text = re.sub(r"^\s*atlas[\s,:-]*", "", text, flags=re.I)
    text = re.sub(r"^\s*please\s+", "", text, flags=re.I)
    return re.sub(r"\s+", " ", text.strip(" .!?\n\t").lower())


def redact(text):
    text = str(text)[:1200]
    text = re.sub(r"(?i)\b(api[_ -]?key|password|token|secret)\s*(?:is|:|=)\s*\S+", r"\1: [redacted]", text)
    text = re.sub(r"(?i)\b(?:sk-[A-Za-z0-9_-]{12,}|AIza[A-Za-z0-9_-]{20,})\b", "[redacted]", text)
    return text


def _load(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def note_event(vault, request, outcome, kind):
    """Keep a readable Obsidian journal, including failed attempts without treating them as skills."""
    if not vault.exists():
        return
    now = datetime.now()
    path = vault / "Atlas Memory" / "Task History" / (now.strftime("%Y-%m-%d") + ".md")
    status = ("pending" if kind in ("unhandled", "error") else
              "draft" if kind == "draft" else
              "partial" if kind == "partial" else
              "launched" if kind in ("browser", "app") else "completed")
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text("# Atlas task history — " + now.strftime("%Y-%m-%d") + "\n\n", encoding="utf-8")
        with path.open("a", encoding="utf-8") as stream:
            stream.write(f"## {now.strftime('%H:%M:%S')} · {status}\n"
                         f"- Request: {redact(request).replace(chr(10), ' ')}\n"
                         f"- Result: {redact(outcome).replace(chr(10), ' ')}\n\n")


def task_card(vault, request, outcome, kind, action=None, only_if_missing=False, count_attempt=True):
    """One searchable Obsidian note per task, with an explicit pending/completed state."""
    if not vault.exists():
        return
    key = normalize(request)
    if not key:
        return
    name = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16] + ".md"
    path = vault / "Atlas Memory" / "Task Cards" / name
    state = ("pending" if kind in ("unhandled", "error") else
             "draft" if kind == "draft" else
             "partial" if kind == "partial" else
             "launched" if kind in ("browser", "app") else "learned" if action else "completed")
    with _LOCK:
        if only_if_missing and path.exists():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        prior = path.read_text(encoding="utf-8") if path.exists() else ""
        match = re.search(r"(?m)^- Attempts: (\d+)$", prior)
        attempts = int(match.group(1)) + (1 if count_attempt else 0) if match else 1
        prior_action = re.search(r"(?m)^- Learned action: (.+)$", prior)
        learned_action = "" if kind == "partial" else action or (prior_action.group(1) if prior_action else "")
        body = ("# Atlas task\n\n"
                f"- Request: {redact(request).replace(chr(10), ' ')}\n"
                f"- State: {state}\n"
                f"- Attempts: {attempts}\n"
                f"- Last update: {datetime.now().isoformat(timespec='seconds')}\n"
                f"- Last result: {redact(outcome).replace(chr(10), ' ')}\n")
        if learned_action:
            body += f"- Learned action: {redact(learned_action)}\n"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(body, encoding="utf-8")
        temporary.replace(path)


def shortcut_for(data_dir, request):
    """Legacy storage compatibility only; execution uses the owner skill catalog."""
    key = normalize(request)
    return _load(data_dir / "task-shortcuts.json").get(key)


def forget_shortcut(data_dir, request):
    with _LOCK:
        path = data_dir / "task-shortcuts.json"
        shortcuts = _load(path)
        if shortcuts.pop(normalize(request), None) is not None:
            _save(path, shortcuts)


def save_shortcut(data_dir, vault, trigger, action, journal=True):
    key = normalize(trigger)
    if not key or len(key) > 160 or len(action) > 300:
        raise ValueError("Use a short task name and action")
    with _LOCK:
        path = data_dir / "task-shortcuts.json"
        shortcuts = _load(path)
        shortcuts[key] = action
        _save(path, shortcuts)
        task_card(vault, trigger, "Reusable shortcut saved", "learned", action=action, count_attempt=False)
        if journal:
            note_event(vault, trigger, "Learned safe action: " + action, "learned")


def preferences(data_dir):
    return _load(data_dir / "preferences.json")


def save_preference(data_dir, vault, name, value, journal=True):
    with _LOCK:
        path = data_dir / "preferences.json"
        current = _load(path)
        current[name] = value.strip()[:200]
        _save(path, current)
        if journal:
            note_event(vault, name, "Remembered preference: " + value, "learned")


def read_profile(vault):
    if not vault.exists():
        return ""
    # Core user profile note first, then facts Atlas saved to Profile.md.
    parts = []
    cand_paths = [vault / "Profile.md", vault / "User.md", vault / "Atlas Memory" / "Profile.md"]
    try:
        s_file = Path(__file__).resolve().parent / "data" / "settings.json"
        if s_file.is_file():
            ow = (json.loads(s_file.read_text(encoding="utf-8")).get("owner_name") or "").strip().split()
            if ow:
                cand_paths.insert(0, vault / f"{ow[0]}.md")
    except Exception:
        pass
    seen_p = set()
    for path in cand_paths:
        if path in seen_p:
            continue
        seen_p.add(path)
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if text and text.splitlines()[-1].strip() != "Personal facts and preferences:":
            parts.append(text)
        elif text and "\n- " in text:
            parts.append(text)
    return "\n\n".join(parts)


def save_to_profile(vault, fact):
    if not vault.exists():
        return
    path = vault / "Atlas Memory" / "Profile.md"
    fact = redact(fact).replace("\n", " ").strip()
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        current = path.read_text(encoding="utf-8") if path.exists() else "# Atlas Profile\n\nPersonal facts and preferences:\n"
        if f"- {fact}" not in current:
            path.write_text(current.rstrip() + f"\n- {fact}\n", encoding="utf-8")


def forget_from_profile(vault, fact_snippet):
    if not vault.exists():
        return False
    path = vault / "Atlas Memory" / "Profile.md"
    with _LOCK:
        try:
            current = path.read_text(encoding="utf-8")
        except OSError:
            return False
        
        lines = current.splitlines()
        kept = []
        removed = False
        snippet = fact_snippet.lower().strip()
        for line in lines:
            if line.startswith("- ") and snippet in line.lower():
                removed = True
                continue
            kept.append(line)
            
        if removed:
            path.write_text("\n".join(kept) + "\n", encoding="utf-8")
        return removed


def extract_personal_fact(text: str) -> str | None:
    """Detect stated first-person personal facts or preferences without needing 'remember that'."""
    cleaned = re.sub(r"^\s*(?:hey\s+|hi\s+|hello\s+)?(?:atlas[\s,:-]*)?", "", str(text or "").strip(), flags=re.I)
    cleaned = cleaned.strip(" .!?")
    if not cleaned or len(cleaned) > 260 or "?" in str(text or ""):
        return None
    m = re.fullmatch(
        r"(?:my|our)\s+(name|role|job|profession|company|startup|project|app|city|location|country|timezone|stack|language|editor|os|github|email|port|database|backend|frontend|goal|favou?rite\s+[a-z0-9 _-]{2,25})\s+is\s+(.+)",
        cleaned,
        re.I,
    )
    if m:
        key = m.group(1).strip().title()
        val = redact(m.group(2).strip(" .!?"))
        if val and not re.search(r"\b(?:what|where|when|who|why|how)\b", val, re.I):
            return f"{key}: {val}"
    m = re.fullmatch(
        r"i\s+(work\s+(?:at|on|as|in)|live\s+in|am\s+building|am\s+working\s+on|am\s+a|prefer|always\s+use|use)\s+(.+)",
        cleaned,
        re.I,
    )
    if m:
        verb = m.group(1).strip()
        val = redact(m.group(2).strip(" .!?"))
        if val and not re.search(r"\b(?:what|where|when|who|why|how)\b", val, re.I):
            return f"User {verb} {val}"
    return None


def extract_chat_teaching(text: str) -> tuple[str, str, str] | None:
    """Detect natural-language teaching in chat without requiring an LLM.
    Returns ('qa', question, answer) or ('fact', '', fact_text) or None.
    """
    raw = str(text or "").strip()
    if not raw or len(raw) > 4000:
        return None
    qa_match = re.fullmatch(
        r"(?:when\s+i\s+ask\s+[\"']?(.+?)[\"']?\s*,?\s*(?:then\s+)?(?:answer|reply|say|respond(?:\s+with)?)\s+[\"']?(.+?)[\"']?"
        r"|(?:teach|learn)\s+qa\s*:\s*(.+?)\s*(?:->|=>|\|)\s*(.+))",
        raw,
        re.I | re.S,
    )
    if qa_match:
        q = (qa_match.group(1) or qa_match.group(3) or "").strip(" \"'?.!")
        a = (qa_match.group(2) or qa_match.group(4) or "").strip(" \"'")
        if len(q) >= 3 and len(a) >= 2:
            return ("qa", q, a)
    fact_match = re.fullmatch(
        r"(?:learn\s+that|know\s+that|always\s+remember(?:\s+that)?|keep\s+in\s+mind(?:\s+that)?|note\s+that)\s+(.+)",
        raw,
        re.I | re.S,
    )
    if fact_match:
        fact = fact_match.group(1).strip(" .!?")
        if len(fact) >= 4:
            return ("fact", "", fact)
    return None


def save_clip_to_vault(vault: Path, text: str, title: str = "", window: str = "") -> Path:
    """Save clipboard/screen text into Obsidian under Atlas Memory/Clips."""
    now = datetime.now()
    clips_dir = vault / "Atlas Memory" / "Clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    safe_title = "".join(c for c in (title or text[:40]) if c.isalnum() or c in " -_").strip()[:50] or "Clip"
    filename = f"{now.strftime('%Y-%m-%d-%H%M%S')}-{safe_title.replace(' ', '_')}.md"
    path = clips_dir / filename
    body = (
        f"# {safe_title}\n\n"
        f"- Saved: {now.isoformat(timespec='seconds')}\n"
        + (f"- Source Window: {redact(window)}\n" if window else "")
        + f"\n## Content\n\n{text.strip()[:12000]}\n"
    )
    with _LOCK:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(body, encoding="utf-8")
        tmp.replace(path)
    return path


def compile_daily_wrapup(vault: Path, data_dir: Path) -> tuple[str, Path | None]:
    """Compile today's completed tasks, pending reminders, and learned topics into an Obsidian End-of-Day note."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    tasks = recent_tasks(vault, limit=12)
    lines = [f"# End-of-Day Wrap-Up — {today}", ""]
    if tasks:
        lines.append(f"## Completed & Recent Activity ({len(tasks)})")
        for req, res in tasks[:10]:
            lines.append(f"- **{req[:80]}** → {res[:120]}")
    else:
        lines.append("## Completed & Recent Activity\n- No tasks logged yet today.")

    try:
        import reminders
        pending = reminders.list_reminders(data_dir, status="pending")
        lines.append("\n## Open Reminders")
        if pending:
            for r in pending[:8]:
                lines.append(f"- [{r.get('due_iso')}] {r.get('text')}")
        else:
            lines.append("- All clear! No pending reminders.")
    except Exception:
        pass

    try:
        import continuous_learner
        st = continuous_learner.get_status()
        if st.get("completed_count", 0) > 0:
            lines.append(f"\n## Knowledge Distilled ({st['completed_count']} total)")
            for h in (st.get("recent_history") or [])[-5:]:
                lines.append(f"- {h.get('title')} ({h.get('category')})")
    except Exception:
        pass

    summary = "\n".join(lines) + "\n"
    out_path = None
    if vault.exists():
        out_dir = vault / "Atlas Memory" / "Daily Summaries"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{today}.md"
        with _LOCK:
            tmp = out_path.with_suffix(".tmp")
            tmp.write_text(summary, encoding="utf-8")
            tmp.replace(out_path)
    return summary.strip(), out_path



def learned_count(data_dir):
    return len(_load(data_dir / "task-shortcuts.json")) + len(_load(data_dir / "task-procedures.json"))


def save_procedure(data_dir, vault, trigger, steps):
    """Remember only a user-approved sequence of bounded, non-text actions."""
    key = normalize(trigger)
    if not key or len(key) > 160:
        raise ValueError("Use a short task name")
    allowed = {"open", "click", "press", "read", "check", "wait", "back", "desktop_click", "desktop_press", "launch_app", "verify_text", "desktop_verify_text"}
    clean = []
    for step in steps:
        if step.get("action") not in allowed:
            raise ValueError("This task includes typed text, so save a version without private text")
        item = {"action": step["action"], "target": step.get("target", "")}
        if step.get("app"):
            item["app"] = step["app"]
        clean.append(item)
    if not clean:
        raise ValueError("No reusable steps")
    with _LOCK:
        path = data_dir / "task-procedures.json"
        current = _load(path)
        current[key] = clean
        _save(path, current)
        task_card(vault, trigger, "Verified procedure saved", "learned", action="; ".join(
            step["action"] + " " + step["target"] for step in clean), count_attempt=False)
        note_event(vault, trigger, "Saved verified procedure", "learned")


def procedure_for(data_dir, trigger):
    """Legacy storage compatibility only; labels do not establish verification."""
    return _load(data_dir / "task-procedures.json").get(normalize(trigger))


def recent_tasks(vault, limit=5):
    folder = vault / "Atlas Memory" / "Task History"
    rows = []
    for path in sorted(folder.glob("????-??-??.md"), reverse=True)[:7]:
        try:
            body = path.read_text(encoding="utf-8")
        except OSError:
            continue
        rows.extend(reversed(re.findall(r"(?m)^- Request: (.*)\n- Result: (.*)$", body)))
        if len(rows) >= limit:
            break
    return rows[:limit]


def import_history(activity_path, vault):
    """Preserve the existing bounded activity log as searchable past attempts once."""
    if not activity_path.exists() or not vault.exists():
        return 0
    path = vault / "Atlas Memory" / "Task History" / "Imported Activity.md"
    rows = []
    tasks = []
    for line in activity_path.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or not item.get("request"):
            continue
        tasks.append(item)
        old_failure = "no local action" in str(item.get("outcome", "")).lower()
        state = "past failed attempt" if old_failure else "past activity"
        rows.append(f"## {redact(item.get('at', ''))} · {state}\n"
                    f"- Request: {redact(item['request']).replace(chr(10), ' ')}\n"
                    f"- Result: {redact(item.get('outcome', '')).replace(chr(10), ' ')}\n")
    if not rows:
        return 0
    marker = vault / "Atlas Memory" / "Task Cards" / ".activity-imported"
    if not marker.exists():
        for item in reversed(tasks):
            kind = str(item.get("kind", ""))
            if "no local action" in str(item.get("outcome", "")).lower():
                kind = "unhandled"
            if "Choose a result to start playback" in str(item.get("outcome", "")):
                kind = "partial"
            if kind in ("browser", "app", "unhandled", "error", "partial"):
                task_card(vault, item["request"], item.get("outcome", ""), kind, only_if_missing=True)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("Imported latest known state from the bounded activity log.\n", encoding="utf-8")
    if path.exists():
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Imported Atlas activity\n\nPast attempts are context, not learned actions.\n\n"
                    + "\n".join(rows) + "\n", encoding="utf-8")
    return len(rows)


def _lesson_path(vault, request):
    key = normalize(request)
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return vault / "Atlas Memory" / "Task Lessons" / (digest + ".md")


def save_lesson(vault, request, steps, question="", sources=()):
    """Save an LLM proposal as a draft, never as an executable skill."""
    if not vault.exists() or not steps:
        raise ValueError("A task and at least one step are required")
    steps = [redact(str(step).strip())[:350] for step in steps[:5] if str(step).strip()]
    if not steps:
        raise ValueError("The draft has no usable steps")
    path = _lesson_path(vault, request)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = ("# Atlas task lesson\n\n"
            f"- Request: {redact(request).replace(chr(10), ' ')}\n"
            "- Status: draft\n"
            f"- Created: {datetime.now().isoformat(timespec='seconds')}\n"
            "- Scope: guidance only; Atlas has not completed these steps\n\n"
            "## Steps\n" + "\n".join(f"{index}. {step}" for index, step in enumerate(steps, 1)) + "\n\n"
            "## Missing information\n" + (redact(question)[:500] if question else "None identified") + "\n\n"
            "## Source notes\n" + "\n".join("- " + str(source) for source in sources[:8]) + "\n")
    with _LOCK:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(body, encoding="utf-8")
        temporary.replace(path)
    return path


def lesson_for(vault, request):
    path = _lesson_path(vault, request)
    try:
        body = path.read_text(encoding="utf-8")
    except OSError:
        return None
    status = re.search(r"(?m)^- Status: (.+)$", body)
    section = re.search(r"(?s)^## Steps\n(.*?)(?=\n## |\Z)", body, re.M)
    steps = re.findall(r"(?m)^\d+\. (.+)$", section.group(1)) if section else []
    question = re.search(r"(?s)^## Missing information\n(.*?)(?=\n## |\Z)", body, re.M)
    return {"path": str(path), "status": status.group(1) if status else "draft",
            "steps": steps, "question": question.group(1).strip() if question else ""}


def verify_lesson(vault, request):
    path = _lesson_path(vault, request)
    lesson = lesson_for(vault, request)
    if not lesson:
        return False
    with _LOCK:
        body = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r"(?m)^- Status: .+$", "- Status: user verified", body, count=1), encoding="utf-8")
    return True


_SKIP_ANSWERS = (
    "core online.",
    "reasoning is off",
    "the selected model is unavailable",
    "nothing was changed",
    "no local action matched",
    "stopped speaking",
    "screen capture is working",
    "yes — i can see your live screen",
    "i don't have a current view",
    "i still don't have a current view",
    "i cannot see your screen",
    "i can't see your screen",
)

_EPHEMERAL_QUESTION_RE = re.compile(
    r"(?:"
    r"\b(?:my\s+screen|on\s+screen|your\s+screen|see\s+my\s+screen|active\s+window|current\s+window|open\s+right\s+now|which\s+app\s+(?:is\s+)?(?:open|opne)|what(?:'s|\s+is)\s+(?:open|opne)|how\s+many\s+(?:windows|tabs|monitors|screens|apps))\b"
    r"|^(?:now\s+tell\s+me|tell\s+me\s+now|jarvis\s+report|status|brief\s+me|daily\s+briefing|what\s+time\s+is\s+it|what\s+is\s+the\s+time)$"
    r")",
    re.I,
)


def _is_ephemeral_or_refusal(question: str, answer: str) -> bool:
    q_low = str(question or "").strip().casefold()
    a_low = str(answer or "").strip().casefold()
    if any(a_low.startswith(prefix) for prefix in _SKIP_ANSWERS):
        return True
    if any(phrase in a_low for phrase in ("don't have a current view of your screen", "cannot see your screen", "can't see your screen", "no live screen", "screen access is off")):
        return True
    if _EPHEMERAL_QUESTION_RE.search(q_low):
        return True
    try:
        from screen_context import is_screen_query
        if is_screen_query(q_low):
            return True
    except Exception:
        pass
    return False


def load_learned_qa(data_dir: Path) -> dict:
    """Return all locally persisted Q&A pairs."""
    return _load(Path(data_dir) / "learned-qa.json")


def save_learned_qa(data_dir: Path, vault: Path, question: str, answer: str, bot_id: str = "atlas", *, explicit: bool = False) -> bool:
    """Persist useful Q&A pairs locally so Atlas retains knowledge across LLM switches or local-only mode."""
    q_raw = str(question or "").strip()
    a_raw = str(answer or "").strip()
    if len(q_raw) < 4 or len(a_raw) < 4:
        return False
    if not explicit and (len(a_raw) < 8 or _is_ephemeral_or_refusal(q_raw, a_raw)):
        return False
    key = normalize(q_raw)
    if not key or len(key) > 300:
        return False
    now_iso = datetime.now().isoformat(timespec="seconds")
    entry = {
        "question": redact(q_raw)[:500],
        "answer": redact(a_raw)[:4000],
        "bot_id": str(bot_id or "atlas"),
        "updated_at": now_iso,
    }
    with _LOCK:
        qa_path = data_dir / "learned-qa.json"
        store = _load(qa_path)
        store[key] = entry
        if len(store) > 500:
            oldest_keys = sorted(store.keys(), key=lambda k: str((store[k] or {}).get("updated_at", "")))[: len(store) - 500]
            for k in oldest_keys:
                store.pop(k, None)
        _save(qa_path, store)
        if vault and vault.exists():
            qa_dir = vault / "Atlas Memory" / "Learned Q&A"
            qa_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
            md_path = qa_dir / f"{digest}.md"
            body = (
                f"# Learned Q&A\n\n"
                f"- Question: {entry['question'].replace(chr(10), ' ')}\n"
                f"- Agent: {entry['bot_id']}\n"
                f"- Updated: {now_iso}\n\n"
                f"## Answer\n\n{entry['answer']}\n"
            )
            tmp = md_path.with_suffix(".tmp")
            tmp.write_text(body, encoding="utf-8")
            tmp.replace(md_path)
    return True


def relevant_learned_qa(data_dir: Path, query: str, bot_id: str = "atlas", limit: int = 4) -> list[dict]:
    """Return relevant learned Q&A pairs for prompt injection across LLM switches."""
    key = normalize(query)
    if not key:
        return []
    qa_store = _load(Path(data_dir) / "learned-qa.json")
    if not qa_store:
        return []
    stop = {"what", "where", "when", "who", "why", "how", "the", "and", "for", "with", "about", "tell", "can", "you", "please", "atlas"}
    q_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", key) if w not in stop}
    scored = []
    for stored_key, item in qa_store.items():
        if not isinstance(item, dict) or not item.get("answer"):
            continue
        if _is_ephemeral_or_refusal(item.get("question", stored_key), item.get("answer", "")):
            continue
        item_bot = str(item.get("bot_id") or "atlas")
        if bot_id != "atlas" and item_bot != bot_id:
            continue
        if stored_key == key:
            scored.append((10.0, item))
            continue
        if not q_tokens:
            continue
        s_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", stored_key) if w not in stop}
        if not s_tokens:
            continue
        common = len(q_tokens & s_tokens)
        if common == 0:
            continue
        score = common / max(1, min(len(q_tokens), len(s_tokens)))
        if score >= 0.45 or common >= 2:
            scored.append((score, item))
    scored.sort(key=lambda x: -x[0])
    return [
        {"question": it.get("question", ""), "answer": it.get("answer", "")[:1200], "updated_at": it.get("updated_at", "")}
        for _, it in scored[:limit]
    ]


def answer_from_local_memory(data_dir: Path, vault: Path, query: str, bot_id: str = "atlas") -> str | None:
    """Answer a question using only Atlas's local persistent memory (chat teaching, Code Doctor, learned Q&A, Profile, KnowledgeStore, FTS5 Vault, Chat History)."""
    raw_query = str(query or "").strip()
    key = normalize(raw_query)
    if not key:
        return None

    # 0. Natural-language teaching in chat (works even when LLM is disconnected / local_only)
    taught = extract_chat_teaching(raw_query)
    if taught:
        kind, q_text, a_text = taught
        if kind == "qa":
            save_learned_qa(data_dir, vault, q_text, a_text, bot_id=bot_id, explicit=True)
            return f"Learned in local memory ({bot_id}): When you ask '{q_text}', I will answer: {a_text}"
        if kind == "fact":
            if bot_id == "atlas" and vault:
                save_to_profile(vault, a_text)
            try:
                from agent_memory import AgentMemory
                if vault:
                    AgentMemory(vault, data_dir).save_lesson(bot_id, a_text)
            except Exception:
                pass
            return f"Remembered in local memory ({bot_id}): {a_text}"

    # 0a. Live screen / open window / desktop queries always inspect the live desktop directly
    try:
        from screen_context import is_screen_query, describe_live_screen
        if is_screen_query(raw_query):
            return describe_live_screen(raw_query, enabled=True)
    except Exception:
        pass

    # Never dump static [Local Memory] snippets for imperative action/UI commands ("can you click...", "play...", "open...")
    try:
        from request_policy import is_action_request
        if is_action_request(raw_query):
            return None
    except Exception:
        pass

    # 0b. Chat history recall ("what did we talk about", "what was my last question", "recent chat")
    if bot_id == "atlas" and re.search(
        r"\b(?:what\s+did\s+(?:we|i)\s+(?:talk|chat|speak|ask)\s+about|what\s+was\s+my\s+last\s+(?:question|message)|recent\s+chat(?:\s+history)?|our\s+(?:last|previous)\s+(?:chat|conversation))\b",
        key,
    ):
        hist_file = Path(data_dir) / "chat-history.json"
        if hist_file.exists():
            try:
                turns = json.loads(hist_file.read_text(encoding="utf-8"))
                if isinstance(turns, list) and turns:
                    recent = turns[-8:]
                    formatted = [f"- **{r}**: {str(t)[:220]}" for r, t in recent if isinstance(t, str) and t.strip()]
                    if formatted:
                        return "[Persistent Chat Memory]\n" + "\n".join(formatted)
            except Exception:
                pass

    # 1. Code Doctor: Stack trace, compiler/runtime error, or coding recipe
    try:
        import code_doctor
        if code_doctor.looks_like_error_or_code_request(raw_query):
            diag = code_doctor.diagnose_and_fix(raw_query, data_dir=data_dir, vault=vault)
            if diag:
                return diag
    except Exception:
        pass

    # 2. Exact or high-overlap match in learned-qa.json
    qa_store = _load(data_dir / "learned-qa.json")
    if key in qa_store and isinstance(qa_store[key], dict) and qa_store[key].get("answer"):
        item = qa_store[key]
        if not _is_ephemeral_or_refusal(item.get("question", key), item.get("answer", "")):
            if bot_id == "atlas" or item.get("bot_id", "atlas") == bot_id:
                return f"[Local Memory] {item['answer']}"
    stop_words = {
        "what", "where", "when", "who", "why", "how", "the", "and", "for", "with", "about",
        "tell", "can", "could", "would", "will", "you", "please", "atlas", "does", "is", "are",
        "one", "first", "second", "third", "click", "open", "play", "result", "results", "this", "that", "from", "have",
    }
    q_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", key) if w not in stop_words}
    if q_tokens:
        best_score = 0.0
        best_ans = None
        for stored_key, item in qa_store.items():
            if not isinstance(item, dict) or not item.get("answer"):
                continue
            if _is_ephemeral_or_refusal(item.get("question", stored_key), item.get("answer", "")):
                continue
            if bot_id != "atlas" and item.get("bot_id", "atlas") != bot_id:
                continue
            s_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", stored_key) if w not in stop_words}
            if not s_tokens:
                continue
            common = len(q_tokens & s_tokens)
            overlap = common / max(len(q_tokens), len(s_tokens))
            coverage = common / max(1, min(len(q_tokens), len(s_tokens)))
            score = max(overlap, coverage * 0.85)
            if score > best_score and (overlap >= 0.55 or (common >= 2 and coverage >= 0.65)):
                best_score = score
                best_ans = item["answer"]
        if best_ans:
            return f"[Local Memory] {best_ans}"

    # 3. Personal profile questions ("who am i", "what do you know about me", "what is my ...")
    if bot_id == "atlas" and re.search(
        r"\b(?:who am i|about me|my profile|my name|my role|my job|my company|my startup|my project|my app|my stack|my editor|my os|my github|my email|my port|my database|my backend|my frontend|my city|my location|my timezone|where do i live|where do i work)\b",
        key,
    ):
        prof = read_profile(vault) if vault else ""
        facts = [line.strip() for line in prof.splitlines() if line.strip().startswith("- ")]
        if facts:
            if q_tokens:
                matched_facts = [f for f in facts if any(t in f.lower() for t in q_tokens)]
                if matched_facts:
                    return "[Profile Memory]\n" + "\n".join(matched_facts[:6])
            return "[Profile Memory]\n" + "\n".join(facts[:10])

    # 4. Bot-specific KnowledgeStore & AgentMemory (fixed signatures!)
    snippets = []
    try:
        from bot_knowledge import KnowledgeStore
        ks = KnowledgeStore(data_dir)
        rel = ks.relevant(bot_id, raw_query, require_match=True)
        if rel and isinstance(rel.get("items"), list):
            for hit in rel["items"][:2]:
                txt = str(hit.get("excerpt") or "").strip()
                if txt:
                    snippets.append(f"• {hit.get('title', 'Knowledge')}: {txt[:600]}")
        if not snippets and bot_id == "atlas" and re.search(
            r"\b(?:code|coding|bug|error|exception|traceback|stack|python|javascript|typescript|react|electron|node|api|http|sql|sqlite|css|html|json|port|server|deploy|git|npm|pip|function|class)\b",
            raw_query, re.I,
        ):
            rel_code = ks.relevant("code-helper", raw_query, require_match=True)
            if rel_code and isinstance(rel_code.get("items"), list):
                for hit in rel_code["items"][:2]:
                    txt = str(hit.get("excerpt") or "").strip()
                    if txt:
                        snippets.append(f"• {hit.get('title', 'Coding Knowledge')}: {txt[:320]}")
    except Exception:
        pass
    try:
        if vault and vault.exists():
            from agent_memory import AgentMemory
            am = AgentMemory(vault, data_dir)
            for hit in am.search(bot_id, raw_query)[:4]:
                hpath = str(hit.get("path", "") or "").replace("\\", "/")
                if "Task History/" in hpath or "Task Cards/" in hpath:
                    continue
                txt = str(hit.get("excerpt") or hit.get("text") or "").strip()
                if txt:
                    snippets.append(f"• Lesson ({hit.get('path', bot_id)}): {txt[:500]}")
                    if len(snippets) >= 3:
                        break
    except Exception:
        pass

    # 5. Obsidian Vault FTS5 search (vault is first argument, database is second!)
    if not snippets and bot_id == "atlas" and vault and vault.exists():
        try:
            from vault_index import search as search_vault
            for hit in search_vault(vault, data_dir / "vault-index.sqlite3", raw_query, limit=6):
                hpath = str(hit.get("path", "") or "").replace("\\", "/")
                if "Task History/" in hpath or "Task Cards/" in hpath:
                    continue
                txt = str(hit.get("excerpt") or "").strip()
                if txt:
                    snippets.append(f"• {hit.get('path', 'Vault Note')}: {txt[:500]}")
                    if len(snippets) >= 3:
                        break
        except Exception:
            pass

    if snippets:
        return "[Local Memory]\n" + "\n".join(snippets[:3])

    # 6. Fallback search over persistent chat-history.json for previously discussed topics
    if bot_id == "atlas" and len(q_tokens) >= 2:
        hist_file = Path(data_dir) / "chat-history.json"
        if hist_file.exists():
            try:
                turns = json.loads(hist_file.read_text(encoding="utf-8"))
                if isinstance(turns, list):
                    for idx in range(len(turns) - 2, -1, -1):
                        role, text_val = turns[idx]
                        if role in ("User", "user") and isinstance(text_val, str):
                            t_norm = normalize(text_val)
                            if t_norm == key:
                                continue
                            t_tokens = {w for w in re.findall(r"[a-z0-9]{3,}", t_norm) if w not in stop_words}
                            if len(q_tokens & t_tokens) >= max(2, int(len(q_tokens) * 0.7)):
                                if idx + 1 < len(turns) and turns[idx + 1][0] in ("Atlas", "assistant"):
                                    reply_val = str(turns[idx + 1][1]).strip()
                                    if reply_val and not any(reply_val.lower().startswith(p) for p in _SKIP_ANSWERS):
                                        return f"[Chat History Memory] {reply_val[:1500]}"
            except Exception:
                pass
    return None


