"""Antigravity link: lets Atlas hand a coding task to the Antigravity IDE (temporary-use, off by default).

When enabled and the user says e.g. "build a landing page with Antigravity", Atlas
  (a) picks/creates a project folder (default D:\\Atlas\\projects\\<slug>),
  (b) writes ANTIGRAVITY_TASK.md + AGENTS.md (+ .agents/rules/atlas.md) with the task and constraints,
  (c) opens Antigravity on that folder through its CLI,
  (d) returns an English confirmation.
Nothing here runs a shell command string: the launcher is started with an argument list.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

ENABLED_KEY = "antigravity_link_enabled"
DIR_KEY = "antigravity_projects_dir"
MAX_TASK = 4000
COOLDOWN_SECONDS = 15

_LOCK = threading.Lock()
_LAST = {"path": "", "at": 0.0}

MENTION = r"(?:google\s+)?anti[\s-]?gravity"
_USE_PATTERNS = (
    re.compile(r"\b(?:with|using|in|via|through|on|inside|into)\s+" + MENTION + r"\b", re.I),
    re.compile(r"\b(?:use|using|ask|tell|let|have|get|open|launch|start|run|fire\s+up)\s+(?:up\s+)?(?:the\s+)?" + MENTION + r"\b", re.I),
    re.compile(r"\b" + MENTION + r"\s+(?:to|and|for|se|par|pe|mein|me)\b", re.I),
)
_VERBS = re.compile(r"\b(?:build|make|create|write|code|develop|design|generate|fix|refactor|implement|add|scaffold|prototype|set\s*up|work\s+on|debug|test|open|launch|start|use|using|run|program|ship)\b", re.I)
_QUESTION = re.compile(r"^\s*(?:what|who|why|when|where|which|how\s+(?:do|does|is|are))\b", re.I)
_SECRET_LIKE = re.compile(r"(?i)\b(?:sk-[a-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|ghp_[0-9A-Za-z]{20,}|xox[abp]-[0-9A-Za-z-]{10,}|(?:api[_ -]?key|token|password|secret)\s*[:=]\s*\S+)")

CONSTRAINTS = (
    "Work only inside this project folder. Do not read, copy or print secrets: no .env files, API keys, tokens, passwords, "
    "browser profiles, auth.json or anything under D:\\Atlas outside this folder.",
    "Ask the user before any destructive or hard-to-undo action: deleting or overwriting files, force-pushing, git push, "
    "publishing, installing global tools, changing system settings, or sending anything over the network to a third party.",
    "Do not touch Atlas itself (D:\\Atlas\\atlas-core, atlas-dashboard, voice, ingest or guardian). This is a separate project.",
    "Prefer small, reviewable steps. Keep a short README.md describing how to run what you build.",
    "Before writing code, follow D:\\Atlas\\tools\\ponytail\\AGENTS.md. If the same logic already exists, change that one place instead of writing it again. Do not delete backups, snapshots, or last-known-good copies.",
    "When finished, summarize what changed and how to run it. If anything in the task is unclear, ask instead of guessing.",
)


def _setting(settings, key, default):
    value = (settings or {}).get(key, default)
    return default if value is None else value


def enabled(settings):
    return bool(_setting(settings, ENABLED_KEY, False))


def default_projects_dir(atlas_root):
    return Path(atlas_root) / "projects"


def projects_dir(settings, atlas_root):
    configured = str(_setting(settings, DIR_KEY, "") or "").strip()
    return Path(configured) if configured else default_projects_dir(atlas_root)


def validate_projects_dir(value):
    """Raise ValueError unless value is an absolute local Windows (or POSIX, for tests) directory path."""
    text = str(value).strip()
    if not text:
        return ""
    if len(text) > 240 or "\x00" in text or ".." in re.split(r"[\\/]+", text):
        raise ValueError("Use a plain folder path such as D:\\Atlas\\projects")
    if text.startswith("\\\\") or text.startswith("//"):
        raise ValueError("Network folders are not supported")
    if not (re.match(r"^[A-Za-z]:[\\/]", text) or text.startswith("/")):
        raise ValueError("Use a full folder path such as D:\\Atlas\\projects")
    if re.search(r'[<>"|?*]', text):
        raise ValueError("That folder path has invalid characters")
    return text


def find_launcher(local_appdata=None):
    """Return (argv_prefix, label) for the folder-capable Antigravity CLI, or (None, reason)."""
    base = Path(local_appdata or os.environ.get("LOCALAPPDATA", r"C:\Users\User\AppData\Local")) / "Programs"
    ide = base / "Antigravity IDE"
    exe, cli = ide / "Antigravity IDE.exe", ide / "resources" / "app" / "out" / "cli.js"
    if exe.exists() and cli.exists():
        return [str(exe), str(cli)], "Antigravity IDE"
    for cmd in (ide / "bin" / "antigravity-ide.cmd", base / "Antigravity" / "bin" / "antigravity.cmd"):
        if cmd.exists():
            return [str(cmd)], "Antigravity CLI"
    found = shutil.which("antigravity") or shutil.which("antigravity-ide")
    if found:
        return [found], "Antigravity CLI"
    return None, "Antigravity CLI was not found"


def mentions_antigravity(message):
    return bool(re.search(r"\b" + MENTION + r"\b", message or "", re.I))


def is_request(message):
    """True when the message asks Atlas to do something with Antigravity (not just mentions it)."""
    text = message or ""
    if not mentions_antigravity(text) or len(text) > 6000:
        return False
    if not any(p.search(text) for p in _USE_PATTERNS):
        return False
    if _QUESTION.match(text) and not re.search(r"\b(?:build|make|create|write|code|open|launch|use)\b", text, re.I):
        return False
    return bool(_VERBS.search(text))


def extract_task(message):
    text = re.sub(r"\s+", " ", (message or "").strip())
    text = re.sub(r"^(?:hey|hi|ok|okay|please)?[\s,]*atlas[\s,:-]*", "", text, flags=re.I)
    text = re.sub(r"^(?:please|can you|could you|would you|will you)[\s,]+", "", text, flags=re.I)
    m = re.search(r"\b(?:use|using|ask|tell|let|have|get|launch|open|start|run)\s+(?:up\s+)?(?:the\s+)?" + MENTION + r"\s+(?:to|and|for|so\s+(?:it|that)\s+can)\s+(.+)$", text, re.I)
    if m:
        task = m.group(1)
    else:
        task = re.sub(r"[\s,]*\b(?:with|using|in|via|through|on|inside|into)\s+(?:the\s+)?" + MENTION + r"(?:\s+(?:ide|app|editor))?\b[\s,]*", " ", text, flags=re.I)
        task = re.sub(r"^(?:open|launch|start|use)\s+" + MENTION + r"[\s,]*(?:and|then|to)?\s*", "", task, flags=re.I)
    task = re.sub(r"\s+", " ", task).strip(" ,.;:!?-")
    return task[:MAX_TASK]


_STOP = {"a", "an", "the", "to", "of", "for", "and", "me", "my", "please", "new", "simple", "small", "basic", "some", "that", "this", "with", "on", "in", "is", "it", "i", "want", "need", "you", "can", "could", "make", "build", "create", "write", "develop", "code", "generate", "design", "implement", "app", "using"}


def slugify(task, now=None):
    words = [w for w in re.findall(r"[a-z0-9]+", (task or "").lower()) if w not in _STOP]
    slug = "-".join(words[:5])[:40].strip("-")
    if len(slug) < 3:
        slug = "project-" + (now or datetime.now()).strftime("%Y%m%d-%H%M")
    return slug


def pick_folder(base, task, now=None):
    base = Path(base)
    slug = slugify(task, now)
    folder = base / slug
    if folder.exists():
        folder = base / (slug + "-" + (now or datetime.now()).strftime("%Y%m%d-%H%M%S"))
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def _scrub(text):
    return _SECRET_LIKE.sub("[removed: looks like a secret]", text or "")


def write_brief(folder, task, original, now=None):
    now = now or datetime.now()
    folder = Path(folder)
    stamp = now.strftime("%Y-%m-%d %H:%M")
    rules = "\n".join("- " + c for c in CONSTRAINTS)
    task_md = (
        "# Antigravity task (from Atlas)\n\n"
        f"Requested via Atlas on {stamp}.\n\n"
        "## Task\n\n" + _scrub(task) + "\n\n"
        "## Original request (verbatim)\n\n> " + _scrub(original).replace("\n", "\n> ") + "\n\n"
        "## Constraints\n\n" + rules + "\n\n"
        "## Definition of done\n\n"
        "- The task above works end to end and can be run from this folder.\n"
        "- README.md explains how to run it.\n"
        "- A short summary of what was built and any open questions is left at the end of your reply.\n"
    )
    agents_md = (
        "# AGENTS.md - project rules for the Antigravity agent\n\n"
        "Read `ANTIGRAVITY_TASK.md` in this folder first: it holds the task Atlas handed over.\n\n"
        "## Rules\n\n" + rules + "\n"
    )
    rule_md = (
        "---\ntrigger: always_on\n---\n\n"
        "# Atlas hand-off rules\n\nFollow `AGENTS.md` and `ANTIGRAVITY_TASK.md` in the project root.\n\n" + rules + "\n"
    )
    (folder / "ANTIGRAVITY_TASK.md").write_text(task_md, encoding="utf-8")
    (folder / "AGENTS.md").write_text(agents_md, encoding="utf-8")
    rule_dir = folder / ".agents" / "rules"
    rule_dir.mkdir(parents=True, exist_ok=True)
    (rule_dir / "atlas.md").write_text(rule_md, encoding="utf-8")
    return ["ANTIGRAVITY_TASK.md", "AGENTS.md", ".agents/rules/atlas.md"]


def launch(folder, local_appdata=None, popen=subprocess.Popen):
    """Open Antigravity on `folder`. Returns the launcher label. Raises RuntimeError if it cannot start."""
    argv, label = find_launcher(local_appdata)
    if not argv:
        raise RuntimeError(label + ". Install Antigravity or check C:\\Users\\User\\AppData\\Local\\Programs.")
    env = dict(os.environ)
    env["ELECTRON_RUN_AS_NODE"] = "1"
    env.pop("VSCODE_DEV", None)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = popen(argv + ["--new-window", str(folder)], env=env, creationflags=flags,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    try:
        code = process.wait(timeout=10)
        if code not in (0, None):
            raise RuntimeError("Antigravity did not start (exit code %s)." % code)
    except subprocess.TimeoutExpired:
        pass  # the CLI is still handing off; the IDE window is opening
    return label


def status(settings, atlas_root, data_dir=None):
    base = projects_dir(settings, atlas_root)
    argv, label = find_launcher()
    last = {}
    if data_dir:
        try:
            last = json.loads((Path(data_dir) / "antigravity-last.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            last = {}
    return {"enabled": enabled(settings), "projects_dir": str(base), "default_projects_dir": str(default_projects_dir(atlas_root)),
            "projects_dir_exists": base.exists(), "launcher_found": bool(argv), "launcher": label, "last": last}


def handle(message, settings, atlas_root, data_dir=None, source="chat", launcher=launch):
    """Return a chat-style response dict when `message` is an Antigravity request, otherwise None."""
    if not is_request(message):
        return None
    base_info = {"action": "antigravity", "source": source}
    if not enabled(settings):
        return {"answer": "The Antigravity link is off. Turn it on in Settings > Antigravity and ask me again.",
                "routing": dict(base_info, state="off"), "notes": []}
    if not _setting(settings, "system_control_enabled", True):
        return {"answer": "System control is off in Settings, so I can't open Antigravity. Turn it on first.",
                "routing": dict(base_info, state="blocked"), "notes": []}
    task = extract_task(message)
    if len(re.findall(r"[A-Za-z0-9]+", task)) < 2:
        return {"answer": "What should Antigravity work on? Tell me the project, for example: build a landing page with Antigravity.",
                "routing": dict(base_info, state="needs-task"), "notes": []}
    with _LOCK:
        base = projects_dir(settings, atlas_root)
        try:
            base.mkdir(parents=True, exist_ok=True)
            folder = pick_folder(base, task)
        except OSError as exc:
            return {"answer": "I couldn't create the project folder in %s: %s" % (base, exc), "routing": dict(base_info, state="error"), "notes": []}
        now = time.time()
        if _LAST["path"] == str(folder) and now - _LAST["at"] < COOLDOWN_SECONDS:
            return {"answer": "Antigravity was just opened on that folder.", "routing": dict(base_info, state="duplicate"), "notes": []}
        files = write_brief(folder, task, message)
        try:
            label = launcher(folder)
        except Exception as exc:
            return {"answer": "I prepared %s with the task brief, but couldn't open Antigravity: %s" % (folder, str(exc)[:200]),
                    "routing": dict(base_info, state="error", folder=str(folder)), "notes": []}
        _LAST.update(path=str(folder), at=now)
    record = {"folder": str(folder), "task": _scrub(task)[:300], "files": files, "launcher": label, "at": datetime.now().isoformat(timespec="seconds")}
    if data_dir:
        try:
            Path(data_dir, "antigravity-last.json").write_text(json.dumps(record), encoding="utf-8")
        except OSError:
            pass
    answer = ("Opened %s on %s. I wrote ANTIGRAVITY_TASK.md and AGENTS.md there with the task and the rules "
              "(no secrets, ask before anything destructive)." % (label, folder))
    return {"answer": answer, "routing": dict(base_info, state="opened", folder=str(folder)), "notes": [], "antigravity": record}
