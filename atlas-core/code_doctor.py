"""Atlas Code Doctor & Autonomous Coding / Error-Fixing Knowledge Engine.

Provides LLM-independent code generation, stack-trace / compiler / runtime error
diagnosis, automatic extraction of code & bug-fix patterns from chat and YouTube
tutorials, and persistent storage in Atlas's local memory.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from pathlib import Path

from bot_knowledge import KnowledgeStore
from task_memory import normalize, redact, save_learned_qa

_LOCK = threading.RLock()


# Built-in high-precision error diagnosis & fix rules (works 100% offline / no LLM)
ERROR_SIGNATURES = [
    {
        "id": "py_module_not_found",
        "pattern": re.compile(r"(?:ModuleNotFoundError|ImportError):\s*No module named ['\"]([^'\"]+)['\"]", re.I),
        "language": "Python",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** Python cannot find the package `{m.group(1)}` in the current environment.\n"
            f"**Fix:** Install the missing package into the active Python interpreter:\n"
            f"```powershell\n"
            f"python -m pip install {m.group(1).split('.')[0]}\n"
            f"```\n"
            f"If using a virtual environment, activate it first (`.\\.venv\\Scripts\\Activate.ps1`) or run the venv's `python.exe -m pip install {m.group(1).split('.')[0]}`."
        ),
    },
    {
        "id": "py_key_error",
        "pattern": re.compile(r"KeyError:\s*['\"]?([^'\"\n]+)['\"]?", re.I),
        "language": "Python",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** Dictionary key `{m.group(1).strip()}` is missing when accessed with `d['{m.group(1).strip()}']`.\n"
            f"**Fix:** Use `.get()` with a safe default or check key existence before indexing:\n"
            f"```python\n"
            f"value = data.get({m.group(1).strip()!r}, default_value)\n"
            f"```"
        ),
    },
    {
        "id": "py_attribute_error_none",
        "pattern": re.compile(r"AttributeError:\s*'NoneType' object has no attribute ['\"]([^'\"]+)['\"]", re.I),
        "language": "Python",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** A variable is `None` when calling `.{m.group(1)}` on it (e.g. a function returned `None`, a regex match failed, or an optional lookup missed).\n"
            f"**Fix:** Guard against `None` before accessing `.{m.group(1)}`:\n"
            f"```python\n"
            f"if obj is not None:\n"
            f"    result = obj.{m.group(1)}\n"
            f"# Or for dict/object chaining:\n"
            f"result = getattr(obj, {m.group(1)!r}, None)\n"
            f"```"
        ),
    },
    {
        "id": "py_attribute_error",
        "pattern": re.compile(r"AttributeError:\s*'([^']+)' object has no attribute ['\"]([^'\"]+)['\"]", re.I),
        "language": "Python",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** Object of type `{m.group(1)}` does not define `.{m.group(2)}`.\n"
            f"**Fix:** Check the object's type (`type(obj)`) and available attributes (`dir(obj)`), or use `getattr(obj, {m.group(2)!r}, None)`:\n"
            f"```python\n"
            f"if hasattr(obj, {m.group(2)!r}):\n"
            f"    val = getattr(obj, {m.group(2)!r})\n"
            f"```"
        ),
    },
    {
        "id": "py_name_error",
        "pattern": re.compile(r"NameError:\s*name ['\"]([^'\"]+)['\"] is not defined", re.I),
        "language": "Python",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** Identifier `{m.group(1)}` is referenced before assignment or is missing an import.\n"
            f"**Fix:** Ensure `{m.group(1)}` is imported or initialized in scope before use:\n"
            f"```python\n"
            f"# Define or import '{m.group(1)}' before referencing it:\n"
            f"{m.group(1)} = None  # or: from <module> import {m.group(1)}\n"
            f"```"
        ),
    },
    {
        "id": "py_type_error_args",
        "pattern": re.compile(r"TypeError:\s*([A-Za-z0-9_.<>]+\(\))\s*(takes .*|missing \d+ required .*|got an unexpected keyword argument ['\"][^'\"]+['\"])", re.I),
        "language": "Python",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** Function call signature mismatch on `{m.group(1)}` ({m.group(2)}).\n"
            f"**Fix:** Inspect the function's expected parameters (`inspect.signature` or definition) and align positional/keyword arguments:\n"
            f"```python\n"
            f"import inspect\n"
            f"print(inspect.signature({m.group(1)[:-2]}))\n"
            f"```"
        ),
    },
    {
        "id": "py_json_decode",
        "pattern": re.compile(r"(?:json\.decoder\.)?JSONDecodeError:\s*([^\n]+)", re.I),
        "language": "Python / JSON",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** Invalid or empty JSON payload (`{m.group(1).strip()}`). Often caused by an empty string, HTML error page, UTF-8 BOM, or trailing comma.\n"
            f"**Fix:** Read with `utf-8-sig` (if BOM is present) and guard `json.loads` with a fallback:\n"
            f"```python\n"
            f"try:\n"
            f"    data = json.loads(raw_text.lstrip('\\ufeff')) if raw_text and raw_text.strip() else {{}}\n"
            f"except json.JSONDecodeError:\n"
            f"    data = {{}}\n"
            f"```"
        ),
    },
    {
        "id": "py_indentation_syntax",
        "pattern": re.compile(r"(IndentationError|TabError|SyntaxError):\s*([^\n]+)", re.I),
        "language": "Python",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** `{m.group(1)}: {m.group(2).strip()}`.\n"
            f"**Fix:** Ensure consistent 4-space indentation, matching brackets/quotes, and colons after `if/for/def/class/try/except`:\n"
            f"```powershell\n"
            f"python -m py_compile your_script.py\n"
            f"```"
        ),
    },
    {
        "id": "py_index_error",
        "pattern": re.compile(r"IndexError:\s*list index out of range", re.I),
        "language": "Python",
        "diagnose": lambda m, raw: (
            "**Root Cause:** Attempting to index a list at a position `i >= len(items)` or indexing an empty list `items[0]`.\n"
            "**Fix:** Check `if items:` or `if 0 <= idx < len(items):` before indexing:\n"
            "```python\n"
            "first = items[0] if items else None\n"
            "```"
        ),
    },
    {
        "id": "js_cannot_read_prop",
        "pattern": re.compile(r"TypeError:\s*Cannot read propert(?:y|ies) (?:of (undefined|null) \(reading ['\"]([^'\"]+)['\"]\)|['\"]([^'\"]+)['\"] of (undefined|null))", re.I),
        "language": "JavaScript / TypeScript",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** Attempting to access `.{m.group(2) or m.group(3)}` on `{m.group(1) or m.group(4)}` before data is loaded or when an object is missing.\n"
            f"**Fix:** Use optional chaining (`?.`) and nullish coalescing (`??`):\n"
            f"```javascript\n"
            f"const value = obj?.{m.group(2) or m.group(3)} ?? defaultValue;\n"
            f"```"
        ),
    },
    {
        "id": "js_not_a_function",
        "pattern": re.compile(r"TypeError:\s*([A-Za-z0-9_.$]+)\s+is not a function", re.I),
        "language": "JavaScript / TypeScript",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** `{m.group(1)}` was called like a function, but its runtime value is not callable (often a default vs named import mismatch, or calling `.map()` on a non-array).\n"
            f"**Fix:** Verify the import or ensure arrays with `Array.isArray()`:\n"
            f"```javascript\n"
            f"if (typeof {m.group(1)} === 'function') {{\n"
            f"  {m.group(1)}();\n"
            f"}}\n"
            f"// If calling .map():\n"
            f"const list = Array.isArray(items) ? items : [];\n"
            f"```"
        ),
    },
    {
        "id": "js_module_not_found",
        "pattern": re.compile(r"(?:Error:\s*Cannot find module|MODULE_NOT_FOUND|Failed to resolve import)\s*['\"]([^'\"]+)['\"]", re.I),
        "language": "Node.js / JavaScript",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** Node/bundler cannot resolve `{m.group(1)}`.\n"
            f"**Fix:** Install the dependency or verify the relative file path & extension:\n"
            f"```powershell\n"
            f"npm install {m.group(1)}\n"
            f"```"
        ),
    },
    {
        "id": "port_in_use",
        "pattern": re.compile(r"(?:EADDRINUSE|WinError 10048|Address already in use).*?(?::(\d{2,5}))?", re.I),
        "language": "Network / Server",
        "diagnose": lambda m, raw: (
            f"**Root Cause:** Port `{m.group(1) or 'target'}` is already bound by another running process.\n"
            f"**Fix:** Find and stop the process holding the port in PowerShell:\n"
            f"```powershell\n"
            f"Get-NetTCPConnection -LocalPort {m.group(1) or '9120'} -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {{ Stop-Process -Id $_ -Force }}\n"
            f"```"
        ),
    },
    {
        "id": "cors_blocked",
        "pattern": re.compile(r"(?:Access-Control-Allow-Origin|has been blocked by CORS policy)", re.I),
        "language": "Web / HTTP",
        "diagnose": lambda m, raw: (
            "**Root Cause:** Browser blocked a cross-origin request because the server response is missing `Access-Control-Allow-Origin` or preflight `OPTIONS` handling.\n"
            "**Fix:** Serve the frontend from the same origin/port as the API, proxy requests through the backend, or return CORS headers on `OPTIONS` and API responses:\n"
            "```python\n"
            "self.send_header('Access-Control-Allow-Origin', 'http://127.0.0.1:9120')\n"
            "self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-Atlas-Token')\n"
            "```"
        ),
    },
    {
        "id": "ps_execution_policy",
        "pattern": re.compile(r"(?:PSSecurityException|running scripts is disabled on this system|UnauthorizedAccess)", re.I),
        "language": "PowerShell",
        "diagnose": lambda m, raw: (
            "**Root Cause:** Windows PowerShell execution policy blocks `.ps1` scripts in the current scope.\n"
            "**Fix:** Allow local scripts for the current user or bypass for a single command:\n"
            "```powershell\n"
            "Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned -Force\n"
            "# Or for one invocation:\n"
            "powershell -NoProfile -ExecutionPolicy Bypass -File .\\script.ps1\n"
            "```"
        ),
    },
    {
        "id": "sqlite_locked",
        "pattern": re.compile(r"(?:sqlite3\.OperationalError:\s*database is locked|SQLITE_BUSY)", re.I),
        "language": "SQLite / Python",
        "diagnose": lambda m, raw: (
            "**Root Cause:** Concurrent threads/processes are writing to SQLite without a sufficient busy timeout or WAL journal mode.\n"
            "**Fix:** Enable WAL mode and set `timeout=15` on `sqlite3.connect`:\n"
            "```python\n"
            "conn = sqlite3.connect(db_path, timeout=15)\n"
            "conn.execute('PRAGMA journal_mode=WAL')\n"
            "conn.execute('PRAGMA busy_timeout=15000')\n"
            "```"
        ),
    },
]


# Built-in coding blueprints so Atlas can write working code offline without any LLM
CODE_RECIPES = [
    {
        "keywords": {"fastapi", "api", "rest", "endpoint", "server", "python"},
        "title": "Python HTTP / REST API Server Pattern",
        "answer": (
            "Here is a clean, dependency-free Python JSON HTTP server pattern (or FastAPI equivalent):\n"
            "```python\n"
            "from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\n"
            "import json\n\n"
            "class ApiHandler(BaseHTTPRequestHandler):\n"
            "    def _json(self, payload, status=200):\n"
            "        body = json.dumps(payload).encode('utf-8')\n"
            "        self.send_response(status)\n"
            "        self.send_header('Content-Type', 'application/json; charset=utf-8')\n"
            "        self.send_header('Content-Length', str(len(body)))\n"
            "        self.end_headers()\n"
            "        self.wfile.write(body)\n\n"
            "    def do_GET(self):\n"
            "        if self.path == '/api/health':\n"
            "            return self._json({'ok': True})\n"
            "        self._json({'error': 'Not found'}, 404)\n\n"
            "if __name__ == '__main__':\n"
            "    ThreadingHTTPServer(('127.0.0.1', 8000), ApiHandler).serve_forever()\n"
            "```"
        ),
    },
    {
        "keywords": {"react", "component", "state", "hook", "useeffect", "usestate", "frontend"},
        "title": "React Functional Component with Fetch & Error Boundary State",
        "answer": (
            "Here is a clean React component with `useState`, `useEffect`, abortable `fetch`, and error handling:\n"
            "```jsx\n"
            "import { useState, useEffect } from 'react';\n\n"
            "export function DataPanel({ endpoint = '/api/status' }) {\n"
            "  const [data, setData] = useState(null);\n"
            "  const [error, setError] = useState('');\n"
            "  const [loading, setLoading] = useState(true);\n\n"
            "  useEffect(() => {\n"
            "    const ctrl = new AbortController();\n"
            "    fetch(endpoint, { signal: ctrl.signal })\n"
            "      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })\n"
            "      .then(setData)\n"
            "      .catch(e => { if (e.name !== 'AbortError') setError(e.message); })\n"
            "      .finally(() => setLoading(false));\n"
            "    return () => ctrl.abort();\n"
            "  }, [endpoint]);\n\n"
            "  if (loading) return <div>Loading…</div>;\n"
            "  if (error) return <div role=\"alert\">Error: {error}</div>;\n"
            "  return <pre>{JSON.stringify(data, null, 2)}</pre>;\n"
            "}\n"
            "```"
        ),
    },
    {
        "keywords": {"sqlite", "database", "sql", "query", "table", "fts5"},
        "title": "SQLite + FTS5 Safe Connection Pattern",
        "answer": (
            "Here is a thread-safe SQLite + FTS5 full-text search pattern in Python:\n"
            "```python\n"
            "import sqlite3\n"
            "from contextlib import closing\n\n"
            "def init_db(db_path):\n"
            "    with closing(sqlite3.connect(db_path, timeout=10)) as conn, conn:\n"
            "        conn.execute('PRAGMA journal_mode=WAL')\n"
            "        conn.execute('CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(title, body)')\n\n"
            "def search_docs(db_path, query, limit=5):\n"
            "    with closing(sqlite3.connect(db_path, timeout=10)) as conn:\n"
            "        return conn.execute(\n"
            "            'SELECT title, snippet(docs, 1, \"[\", \"]\", \"...\", 24) FROM docs WHERE docs MATCH ? ORDER BY rank LIMIT ?',\n"
            "            (query, limit)\n"
            "        ).fetchall()\n"
            "```"
        ),
    },
    {
        "keywords": {"async", "await", "fetch", "javascript", "promise", "retry"},
        "title": "JavaScript Async Fetch with Timeout & Retry",
        "answer": (
            "Here is a resilient async `fetchWithRetry` helper with `AbortSignal.timeout`:\n"
            "```javascript\n"
            "async function fetchWithRetry(url, options = {}, retries = 2, timeoutMs = 10000) {\n"
            "  for (let attempt = 0; attempt <= retries; attempt++) {\n"
            "    try {\n"
            "      const res = await fetch(url, {\n"
            "        ...options,\n"
            "        signal: AbortSignal.timeout(timeoutMs),\n"
            "      });\n"
            "      if (!res.ok) throw new Error(`HTTP ${res.status}: ${await res.text()}`);\n"
            "      return await res.json();\n"
            "    } catch (err) {\n"
            "      if (attempt === retries) throw err;\n"
            "      await new Promise(r => setTimeout(r, 400 * (attempt + 1)));\n"
            "    }\n"
            "  }\n"
            "}\n"
            "```"
        ),
    },
]


def _fixes_path(data_dir: Path) -> Path:
    return Path(data_dir) / "learned-code-fixes.json"


def load_learned_fixes(data_dir: Path) -> dict:
    path = _fixes_path(data_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_learned_fix(data_dir: Path, trigger: str, solution: str, language: str = "code", source: str = "chat") -> bool:
    key = normalize(trigger)
    if not key or len(key) < 4 or len(solution.strip()) < 10:
        return False
    with _LOCK:
        store = load_learned_fixes(data_dir)
        store[key[:240]] = {
            "trigger": redact(trigger.strip())[:400],
            "solution": redact(solution.strip())[:5000],
            "language": language,
            "source": source,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        if len(store) > 400:
            oldest = sorted(store.keys(), key=lambda k: str((store[k] or {}).get("updated_at", "")))[: len(store) - 400]
            for k in oldest:
                store.pop(k, None)
        path = _fixes_path(data_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    return True


def looks_like_error_or_code_request(text: str) -> bool:
    s = str(text or "").strip()
    if not s:
        return False
    if re.search(
        r"\b(?:Traceback \(most recent call last\)|SyntaxError|IndentationError|TypeError|ReferenceError|"
        r"KeyError|AttributeError|NameError|ValueError|IndexError|ModuleNotFoundError|ImportError|"
        r"JSONDecodeError|sqlite3\.OperationalError|EADDRINUSE|MODULE_NOT_FOUND|PSSecurityException|"
        r"fix\s+(?:this\s+)?(?:error|bug|code|exception|traceback)|debug\s+(?:this|error|code)|"
        r"how\s+to\s+(?:code|write|implement|fix\s+error)|write\s+(?:a\s+)?(?:python|javascript|js|typescript|ts|react|sql|powershell|html|fastapi)\b)",
        s,
        re.I,
    ):
        return True
    return False


def diagnose_and_fix(text: str, data_dir: Path | None = None, vault: Path | None = None) -> str | None:
    """Analyze a traceback, compiler/runtime error, or coding request and return a concrete fix."""
    raw = str(text or "").strip()
    if not raw:
        return None

    # 1. Check built-in deterministic error signatures first
    matched_fixes = []
    for sig in ERROR_SIGNATURES:
        m = sig["pattern"].search(raw)
        if m:
            # Extract file/line context if present in a traceback
            tb_loc = re.findall(r'File "([^"]+)", line (\d+), in ([^\n]+)', raw)
            loc_header = ""
            if tb_loc:
                f_path, line_no, fn_name = tb_loc[-1]
                loc_header = f"**Location:** `{Path(f_path).name}` line `{line_no}` (in `{fn_name.strip()}`)\n"
            matched_fixes.append(f"### [Atlas Code Doctor · {sig['language']}]\n{loc_header}{sig['diagnose'](m, raw)}")

    if matched_fixes:
        return "\n\n".join(matched_fixes)

    # 2. Check learned-code-fixes.json
    if data_dir is not None:
        learned = load_learned_fixes(data_dir)
        norm_q = normalize(raw)
        if norm_q in learned:
            return f"### [Atlas Code Doctor · Learned Fix]\n{learned[norm_q]['solution']}"
        q_tokens = {w for w in re.findall(r"[a-z0-9_]{3,}", norm_q) if w not in {"fix", "the", "this", "error", "bug", "code", "how", "can", "you", "please", "with", "for", "and"}}
        if q_tokens:
            best_score = 0.0
            best_item = None
            for k, item in learned.items():
                k_tokens = set(re.findall(r"[a-z0-9_]{3,}", k))
                if not k_tokens:
                    continue
                overlap = len(q_tokens & k_tokens) / max(1, min(len(q_tokens), len(k_tokens)))
                if overlap > best_score and overlap >= 0.6:
                    best_score = overlap
                    best_item = item
            if best_item:
                return f"### [Atlas Code Doctor · Learned Fix]\n{best_item['solution']}"

    # 3. Check built-in coding recipes if the user is asking how to code/write something
    q_words = set(re.findall(r"[a-z0-9]{2,}", raw.lower()))
    if re.search(r"\b(?:how\s+to\s+(?:code|write|build|implement)|write\s+(?:a\s+)?(?:python|js|javascript|react|sql|api|function|script)|code\s+(?:for|example))\b", raw, re.I):
        best_recipe = None
        best_hits = 0
        for recipe in CODE_RECIPES:
            hits = len(q_words & recipe["keywords"])
            if hits > best_hits:
                best_hits = hits
                best_recipe = recipe
        if best_recipe and best_hits >= 2:
            return f"### [Atlas Code Doctor · {best_recipe['title']}]\n{best_recipe['answer']}"

    # 4. Search Bot KnowledgeStore ('code-helper' and 'atlas') for matching coding/YouTube lessons
    if data_dir is not None:
        try:
            store = KnowledgeStore(data_dir)
            for bot in ("code-helper", "atlas"):
                rel = store.relevant(bot, raw, require_match=True)
                if rel and rel.get("items"):
                    top = rel["items"][0]
                    if any(w in (top.get("title", "") + " " + top.get("excerpt", "")).lower() for w in q_words):
                        return f"### [Atlas Coding Memory · {top.get('title', 'Coding Note')}]\n{top.get('excerpt', '')}"
        except Exception:
            pass

    return None


def learn_code_from_turn(data_dir: Path, vault: Path, message: str, answer: str) -> bool:
    """Automatically extract code fixes or coding Q&As from a conversation turn."""
    msg = str(message or "").strip()
    ans = str(answer or "").strip()
    if len(msg) < 6 or len(ans) < 20:
        return False
    has_code = "```" in ans or looks_like_error_or_code_request(msg)
    if not has_code:
        return False
    save_learned_fix(data_dir, msg, ans, language="code", source="chat")
    try:
        store = KnowledgeStore(data_dir)
        title = " ".join(msg.split())[:80]
        payload = {"kind": "text", "title": f"Chat Code Lesson: {title}", "text": f"Question/Error:\n{msg[:2000]}\n\nSolution:\n{ans[:12000]}"}
        store.add("code-helper", payload)
    except Exception:
        pass
    return True


def ingest_video_coding_knowledge(data_dir: Path, vault: Path, title: str, channel: str, url: str, summary_text: str, skill_name: str):
    """Distill a YouTube video/playlist note into Q&A pairs, code fixes, and Code Helper memory."""
    clean_title = " ".join(str(title or "").split())[:100]
    clean_skill = " ".join(str(skill_name or "Coding").split())[:60]
    body = str(summary_text or "").strip()
    if not body:
        return
    # 1. Save Q&A pairs so local memory can answer questions about this video/app/skill directly
    save_learned_qa(
        data_dir,
        vault,
        f"How to {clean_title} ({clean_skill})",
        f"From YouTube tutorial '{clean_title}' by {channel} ({url}):\n\n{body[:3000]}",
        bot_id="atlas",
    )
    save_learned_qa(
        data_dir,
        vault,
        f"What did Atlas learn about {clean_skill} from {clean_title}?",
        f"Atlas learned '{clean_title}' ({channel}, {url}):\n\n{body[:3000]}",
        bot_id="atlas",
    )
    # 2. Also save to learned-code-fixes if coding/app related
    save_learned_fix(
        data_dir,
        f"{clean_skill} {clean_title}",
        f"Source: {clean_title} ({channel}) — {url}\n\n{body[:4000]}",
        language=clean_skill,
        source="youtube",
    )


def seed_coding_knowledge(data_dir: Path, vault: Path) -> int:
    """Ensure Atlas and Code Helper have baseline coding & error-fixing playbooks on disk."""
    marker = Path(data_dir) / ".coding_playbooks_seeded_v1"
    if marker.exists():
        return 0
    playbooks = [
        (
            "Python Debugging & Error Fixing Playbook",
            "How to fix common Python errors and tracebacks",
            (
                "1. ModuleNotFoundError: Run `python -m pip install <package>` using the active interpreter (`sys.executable`).\n"
                "2. KeyError: Replace `d[key]` with `d.get(key, default)`.\n"
                "3. AttributeError ('NoneType'): Check `if obj is not None:` before accessing attributes.\n"
                "4. JSONDecodeError: Strip UTF-8 BOM (`utf-8-sig`) and guard `json.loads()` with `try/except ValueError`.\n"
                "5. sqlite3.OperationalError (database is locked): Use `timeout=15` and `PRAGMA journal_mode=WAL`.\n"
                "6. Syntax/Indentation verification: Run `python -m py_compile file.py`."
            ),
        ),
        (
            "JavaScript, TypeScript, React & Electron Error Fixing Playbook",
            "How to fix JavaScript, React, and Electron errors",
            (
                "1. TypeError Cannot read properties of undefined: Use optional chaining `obj?.prop ?? fallback`.\n"
                "2. UnhandledPromiseRejection / fetch errors: Wrap `await fetch(...)` in `try/catch` and check `if (!res.ok)`.\n"
                "3. React state updates on unmounted component / race conditions: Pass `AbortController` `signal` inside `useEffect` cleanup.\n"
                "4. Electron iframe / subFrame blocked by X-Frame-Options or CSP: Strip `x-frame-options` and `frame-ancestors` in `session.defaultSession.webRequest.onHeadersReceived` for `subFrame` resources.\n"
                "5. EADDRINUSE port conflict: Find owning PID via `Get-NetTCPConnection -LocalPort <port>` and stop the stale process."
            ),
        ),
        (
            "Full-Stack App Architecture & Self-Healing Checklist",
            "How to build and debug a full-stack app in Atlas",
            (
                "1. Storage: Use atomic file writes (`.tmp` + `os.replace`) or SQLite WAL mode so power loss or crashes never corrupt state.\n"
                "2. API Boundaries: Validate JSON payloads, enforce `X-Atlas-Token` on local endpoints, and set explicit timeouts on every external HTTP call.\n"
                "3. UI Resilience: Never render `(untitled)` or raw `undefined`; provide fallback labels and retry buttons.\n"
                "4. LLM Independence: Persist chat turns (`chat-history.json`), learned Q&A (`learned-qa.json`), and code fixes (`learned-code-fixes.json`) locally so changing or removing the LLM never loses memory."
            ),
        ),
    ]
    store = KnowledgeStore(data_dir)
    count = 0
    for title, question, content in playbooks:
        save_learned_qa(data_dir, vault, question, content, bot_id="atlas")
        save_learned_qa(data_dir, vault, question, content, bot_id="code-helper")
        save_learned_fix(data_dir, question, content, language="coding", source="seed")
        for bot_id in ("atlas", "code-helper"):
            try:
                existing = store.list(bot_id).get("items", [])
                if not any(i.get("title") == title for i in existing):
                    store.add(bot_id, {"kind": "text", "title": title, "text": content})
            except Exception:
                pass
        count += 1
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    except OSError:
        pass
    return count
