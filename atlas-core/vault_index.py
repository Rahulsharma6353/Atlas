"""Incremental full-text index of the user's Obsidian Markdown vault."""
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path


_LOCK = threading.RLock()
_SKIP = {"what", "when", "where", "who", "why", "how", "the", "and", "for", "with", "from",
         "atlas", "memory", "note", "notes", "please", "about", "find", "tell", "show", "task"}
_INDEX_VERSION = "3"


def _scrub(text):
    text = re.sub(r"(?i)\b(api[_ -]?key|password|access[_ -]?token|secret)\s*(?:is|:|=)\s*[^\s`]+",
                  r"\1: [redacted]", text)
    return re.sub(r"(?i)\b(?:sk-[A-Za-z0-9_-]{12,}|AIza[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{20,})\b",
                  "[redacted]", text)


def _connect(database):
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database, timeout=10)
    connection.execute("CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime_ns INTEGER, size INTEGER, tier TEXT)")
    connection.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
    connection.execute("CREATE VIRTUAL TABLE IF NOT EXISTS notes USING fts5(path UNINDEXED, title, body, tokenize='porter unicode61')")
    return connection


def refresh(vault, database, allowed=None):
    """Read every Markdown note once; update changed notes and remove deleted ones."""
    if not vault.exists():
        return {"indexed": 0, "total": 0, "errors": 0, "staging": 0}
    with _LOCK, closing(_connect(database)) as connection, connection:
        version = connection.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        if version is None or version[0] != _INDEX_VERSION:
            connection.execute("DELETE FROM notes")
            connection.execute("DELETE FROM files")
            connection.execute("INSERT OR REPLACE INTO meta VALUES('version',?)", (_INDEX_VERSION,))
        old = {row[0]: (row[1], row[2], row[3]) for row in connection.execute("SELECT path,mtime_ns,size,tier FROM files")}
        seen = set()
        errors = 0
        staging = 0
        for path in vault.rglob("*.md"):
            if allowed is not None and not allowed(path):
                continue
            relative = path.relative_to(vault).as_posix()
            # Learned Q&A notes mirror learned-qa.json; indexing them let removed wrong answers resurface.
            if relative.startswith("Atlas Memory/Learned Q&A/"):
                continue
            seen.add(relative)
            tier = ("archive" if relative.endswith("Task History/Imported Activity.md") else
                    "staging" if "/_staging/" in ("/" + relative) else
                    "task" if relative.startswith("Atlas Memory/") else "curated")
            staging += tier == "staging"
            try:
                stat = path.stat()
                if old.get(relative) == (stat.st_mtime_ns, stat.st_size, tier):
                    continue
                body = _scrub(path.read_text(encoding="utf-8"))
                connection.execute("DELETE FROM notes WHERE path=?", (relative,))
                connection.execute("INSERT INTO notes(path,title,body) VALUES(?,?,?)",
                                   (relative, path.stem, body))
                connection.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?)",
                                   (relative, stat.st_mtime_ns, stat.st_size, tier))
            except (OSError, UnicodeError, sqlite3.Error):
                errors += 1
        for relative in set(old) - seen:
            connection.execute("DELETE FROM notes WHERE path=?", (relative,))
            connection.execute("DELETE FROM files WHERE path=?", (relative,))
        indexed = connection.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        return {"indexed": indexed, "total": len(seen), "errors": errors, "staging": staging,
                "updated_at": int(time.time())}


def status(database):
    if not database.exists():
        return {"indexed": 0, "staging": 0}
    with _LOCK, closing(_connect(database)) as connection, connection:
        indexed = connection.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        staging = connection.execute("SELECT COUNT(*) FROM files WHERE tier='staging'").fetchone()[0]
        return {"indexed": indexed, "staging": staging}


def search(vault, database, query, limit=8, allowed=None):
    refresh(vault, database, allowed=allowed)
    tokens = [word.lower() for word in re.findall(r"[^\W_]{3,}", query, re.UNICODE)
              if word.lower() not in _SKIP][:10]
    if not tokens:
        return []
    expression = " OR ".join('"' + word.replace('"', '') + '"' for word in tokens)
    with _LOCK, closing(_connect(database)) as connection, connection:
        rows = connection.execute(
            "SELECT notes.path, files.tier, bm25(notes,0.0,4.0,1.0) AS rank "
            "FROM notes JOIN files ON files.path=notes.path WHERE notes MATCH ? ORDER BY rank LIMIT 80",
            (expression,)).fetchall()
    rows.sort(key=lambda row: (row[1] == "archive", row[1] == "staging", row[2]))
    found = []
    for relative, tier, _ in rows[:limit]:
        path = vault / Path(relative)
        if allowed is not None and not allowed(path):
            continue
        try:
            body = _scrub(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError):
            continue
        lower = body.lower()
        positions = [lower.find(word) for word in tokens if word in lower]
        start = max(0, min(positions) - 250) if positions else 0
        found.append({"path": relative, "excerpt": body[start:start + 1800], "tier": tier})
    return found
