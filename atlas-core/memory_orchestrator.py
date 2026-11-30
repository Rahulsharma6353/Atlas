"""Inbuilt Memory & Data Orchestration System for Atlas.

Stores actual memory records natively inside Atlas (`data/atlas-memory.db`, SQLite WAL + FTS5),
orchestrating structured ingestion from:
  - Obsidian Markdown vaults (full content + YAML frontmatter + tags + [[WikiLinks]])
  - Live Chat & Voice conversations
  - LLM Fine-Tuning datasets & Learned Q&A
  - Live Browser saved pages & per-bot reference knowledge
  - Manual user memories

Enforces strict per-bot memory isolation (`bot_id == owner OR bot_id == 'shared'`) and
automatically scrubs secrets via Password Vault + regex redaction before persistence.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from task_memory import redact
import supermemory_engine

_SCHEMA_VERSION = "1"
_MAX_CONTENT_CHARS = 32000
_SKIP_TOKENS = {
    "what", "when", "where", "who", "why", "how", "the", "and", "for", "with", "from",
    "this", "that", "have", "about", "find", "tell", "show", "please", "atlas", "memory",
    "note", "notes", "your", "mine", "into", "some", "there", "they", "them",
}
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
_HASHTAG_RE = re.compile(r"(?<!\w)#([A-Za-z][A-Za-z0-9/_-]{1,32})")
_SECRET_RE = re.compile(
    r"(?i)\b(?:bearer\s+[A-Za-z0-9._~+/=-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|"
    r"sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|otpauth://\S+|"
    r"(?:api[_ -]?key|password|passcode|access[_ -]?token|secret)\s*[:=]\s*[^\s`]+)\b"
)
_TRIVIAL_CHAT_RE = re.compile(r"^(?:hi|hey|hello|ok|okay|thanks|thank you|yes|no|stop|bye|yo|cool|nice)[.!?\s]*$", re.I)

_SOURCE_IMPORTANCE = {
    "profile": 2.2,
    "manual": 1.9,
    "obsidian": 1.6,
    "browser": 1.5,
    "knowledge": 1.45,
    "training": 1.25,
    "voice": 1.15,
    "chat": 1.1,
}


def _scrub(text: str, data_dir: Path | None = None) -> str:
    s = redact(str(text or ""))
    s = _SECRET_RE.sub("[redacted]", s)
    if data_dir is not None:
        try:
            import password_vault
            pv = password_vault.vault(data_dir)
            if pv.path.exists():
                s = pv.redact_text(s)
        except Exception:
            pass
    return s.replace("\x00", "").strip()


def _parse_frontmatter(md_text: str) -> tuple[dict[str, str], str]:
    if not md_text.startswith("---"):
        return {}, md_text
    lines = md_text.splitlines()
    end = -1
    for i in range(1, min(len(lines), 45)):
        if lines[i].strip() == "---":
            end = i
            break
    if end == -1:
        return {}, md_text
    meta: dict[str, str] = {}
    for line in lines[1:end]:
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    body = "\n".join(lines[end + 1:]).strip()
    return meta, body


def _extract_tags_and_entities(text: str, meta: dict[str, str]) -> tuple[str, str]:
    tags: list[str] = []
    seen_t: set[str] = set()
    for raw in (meta.get("tags", ""), meta.get("topics", "")):
        for tok in re.findall(r"[A-Za-z0-9/_-]{2,32}", raw):
            low = tok.lower()
            if low not in seen_t:
                seen_t.add(low)
                tags.append(tok)
    for tok in _HASHTAG_RE.findall(text[:4000]):
        low = tok.lower()
        if low not in seen_t:
            seen_t.add(low)
            tags.append(tok)

    entities: list[str] = []
    seen_e: set[str] = set()
    for link in _WIKILINK_RE.findall(text[:8000]):
        clean = " ".join(link.split()).strip()
        if clean and clean.lower() not in seen_e:
            seen_e.add(clean.lower())
            entities.append(clean)
    if meta.get("channel"):
        ch = meta["channel"].strip()
        if ch and ch.lower() not in seen_e:
            entities.append(ch)
    return ", ".join(tags[:24]), ", ".join(entities[:24])


class MemoryOrchestrator:
    """Unified inbuilt SQLite FTS5 memory store, portable Markdown vault, and multi-source orchestrator."""

    def __init__(self, data_dir: Path, vault_dir: Path | None = None):
        self.data_dir = Path(data_dir)
        self.db_path = self.data_dir / "atlas-memory.db"
        self.vault_dir = Path(vault_dir) if vault_dir is not None else (self.data_dir.parent.parent / "memory-vault")
        self._lock = threading.RLock()
        self._init_db()
        self._ensure_portable_vault()

    def _ensure_portable_vault(self) -> None:
        try:
            self.vault_dir.mkdir(parents=True, exist_ok=True)
            for sub in ("Core Notes", "Profile", "Browser Notes", "Chat Memories", "Saved Memory", "Knowledge"):
                (self.vault_dir / sub).mkdir(parents=True, exist_ok=True)
            welcome = self.vault_dir / "Core Notes" / "Welcome to Atlas Vault.md"
            if not welcome.exists():
                welcome.write_text(
                    "---\ntitle: Welcome to Atlas Vault\ntags: [atlas, memory, guide]\n---\n"
                    "# Welcome to Atlas Vault\n\n"
                    "This is Atlas's **built-in, portable Obsidian-style memory system** stored right inside your main Atlas folder (`memory-vault/`).\n\n"
                    "- Use `[[WikiLinks]]` to connect ideas across notes.\n"
                    "- Use `#tags` to group topics.\n"
                    "- Everything you chat, browse, save, or train is stored here automatically and indexed in `atlas-memory.db`.\n"
                    "- Copying or installing Atlas on another computer brings this entire memory vault with it automatically.\n",
                    encoding="utf-8",
                )
        except OSError:
            pass

    @staticmethod
    def _safe_slug(name: str, fallback: str = "note") -> str:
        s = re.sub(r'[\\/*?:"<>|]+', "-", str(name or "")).strip(" .-")
        s = re.sub(r"\s+", " ", s)[:90]
        return s or fallback

    def _note_md_path(self, category: str, title: str, bot_id: str = "atlas") -> Path:
        cat_parts = [self._safe_slug(p, "General") for p in str(category or "Saved Memory").replace("\\", "/").split("/") if p.strip()]
        if not cat_parts:
            cat_parts = ["Saved Memory"]
        if bot_id not in ("atlas", "shared") and cat_parts[0].lower() != "agents":
            cat_parts = ["Agents", self._clean_bot_id(bot_id)] + cat_parts
        folder = self.vault_dir.joinpath(*cat_parts[:3])
        folder.mkdir(parents=True, exist_ok=True)
        return folder / (self._safe_slug(title, "note") + ".md")

    def _write_portable_md(self, *, title: str, content: str, category: str, tags: str, source: str, bot_id: str) -> str:
        try:
            md_path = self._note_md_path(category, title, bot_id=bot_id)
            tag_list = [t.strip() for t in str(tags or "").split(",") if t.strip()]
            fm = [
                "---",
                f"title: {title}",
                f"source: {source}",
                f"category: {category}",
                f"bot_id: {bot_id}",
            ]
            if tag_list:
                fm.append("tags: [" + ", ".join(tag_list[:16]) + "]")
            fm.append("---")
            body = content if content.startswith("---") else ("\n".join(fm) + "\n\n" + content.strip() + "\n")
            tmp = md_path.with_suffix(".tmp")
            tmp.write_text(body, encoding="utf-8")
            tmp.replace(md_path)
            return md_path.relative_to(self.vault_dir).as_posix()
        except OSError:
            return ""

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    bot_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    source_key TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    entities TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    importance REAL NOT NULL DEFAULT 1.0,
                    content_hash TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    last_accessed REAL NOT NULL DEFAULT 0,
                    hit_count INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_mem_bot_source ON memories(bot_id, source)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_mem_updated ON memories(updated_at DESC)")
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    id UNINDEXED,
                    bot_id UNINDEXED,
                    title,
                    tags,
                    entities,
                    content,
                    tokenize='porter unicode61'
                )
                """
            )
            conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('version', ?)", (_SCHEMA_VERSION,))
            supermemory_engine.init_supermemory_tables(conn)

    def _scrub_text(self, text: str) -> str:
        return _scrub(text, self.data_dir)

    @staticmethod
    def _clean_bot_id(bot_id: str) -> str:
        bid = str(bot_id or "atlas").strip().lower()
        if bid == "shared":
            return "shared"
        cleaned = re.sub(r"[^a-z0-9-]", "", bid)
        return cleaned if re.fullmatch(r"[a-z][a-z0-9-]*", cleaned) else "atlas"

    def upsert(
        self,
        *,
        source: str,
        source_key: str,
        title: str,
        content: str,
        bot_id: str = "atlas",
        category: str = "General",
        tags: str = "",
        entities: str = "",
        importance: float | None = None,
        extract_facts: bool | None = None,
    ) -> tuple[str, bool]:
        """Insert or update a memory record natively. Returns (id, changed)."""
        bid = self._clean_bot_id(bot_id)
        src = re.sub(r"[^a-z0-9_-]", "", str(source or "manual").lower()) or "manual"
        skey = str(source_key or "").strip()[:400]
        if not skey:
            skey = f"{src}:{hashlib.sha256((title + content[:200]).encode('utf-8')).hexdigest()[:16]}"
        clean_title = _scrub(title or "Memory", self.data_dir)[:160] or "Memory"
        clean_content = _scrub(content or "", self.data_dir)[:_MAX_CONTENT_CHARS]
        if not clean_content:
            return "", False
        clean_cat = _scrub(category or src.title(), self.data_dir)[:80] or "General"
        clean_tags = _scrub(tags, self.data_dir)[:400]
        clean_entities = _scrub(entities, self.data_dir)[:400]
        imp = float(importance if importance is not None else _SOURCE_IMPORTANCE.get(src, 1.0))
        mid = hashlib.sha256(f"{bid}|{skey}".encode("utf-8")).hexdigest()[:24]
        chash = hashlib.sha256(f"{clean_title}|{clean_cat}|{clean_tags}|{clean_content}".encode("utf-8")).hexdigest()[:24]
        now = time.time()
        should_extract = extract_facts if extract_facts is not None else (
            src in ("profile", "manual", "chat", "voice", "browser")
            or clean_cat.lower() in ("core notes", "profile", "saved memory", "knowledge", "skills")
        )

        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT id, content_hash FROM memories WHERE source_key=?", (skey,)).fetchone()
            if row and row[1] == chash:
                return row[0], False
            if row:
                mid = row[0]
                conn.execute(
                    """
                    UPDATE memories
                    SET bot_id=?, source=?, title=?, category=?, tags=?, entities=?,
                        content=?, importance=?, content_hash=?, updated_at=?
                    WHERE id=?
                    """,
                    (bid, src, clean_title, clean_cat, clean_tags, clean_entities, clean_content, imp, chash, now, mid),
                )
                conn.execute("DELETE FROM memories_fts WHERE id=?", (mid,))
            else:
                conn.execute(
                    """
                    INSERT INTO memories(
                        id, bot_id, source, source_key, title, category, tags, entities,
                        content, importance, content_hash, created_at, updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (mid, bid, src, skey, clean_title, clean_cat, clean_tags, clean_entities, clean_content, imp, chash, now, now),
                )
            conn.execute(
                "INSERT INTO memories_fts(id, bot_id, title, tags, entities, content) VALUES(?,?,?,?,?,?)",
                (mid, bid, clean_title, clean_tags, clean_entities, clean_content),
            )
            if should_extract:
                try:
                    supermemory_engine.extract_and_link_facts(
                        conn,
                        doc_id=mid,
                        bot_id=bid,
                        title=clean_title,
                        content=clean_content,
                        source=src,
                        category=clean_cat,
                        scrub_fn=self._scrub_text,
                    )
                except Exception:
                    pass
        return mid, True

    def delete(self, memory_id: str) -> bool:
        mid = str(memory_id or "").strip()
        if not mid:
            return False
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM memories WHERE id=?", (mid,))
            conn.execute("DELETE FROM memories_fts WHERE id=?", (mid,))
            # Supermemory documentDelete semantics: soft-forget atomic memories extracted from deleted document
            conn.execute("UPDATE memory_facts SET forgotten=1, is_latest=0, updated_at=? WHERE doc_id=?", (now, mid))
            return cur.rowcount > 0

    def ingest_obsidian(self, obsidian_root: Path) -> dict[str, int]:
        """Import all Markdown files from Obsidian vault into inbuilt atlas-memory.db."""
        root = Path(obsidian_root)
        if not root.is_dir():
            return {"scanned": 0, "updated": 0, "skipped": 0, "errors": 0}
        scanned = updated = skipped = errors = 0
        for path in root.rglob("*.md"):
            if ".obsidian" in path.parts or ".trash" in path.parts:
                continue
            scanned += 1
            try:
                rel = path.relative_to(root).as_posix()
                raw = path.read_text(encoding="utf-8", errors="replace").strip()
                if not raw:
                    skipped += 1
                    continue
                meta, body = _parse_frontmatter(raw)
                tags, entities = _extract_tags_and_entities(body, meta)

                # Normalize relative path across both D:\Atlas\Obsidian\Vault\Atlas and D:\Atlas\memory-vault
                parts = list(path.relative_to(root).parts)
                norm_parts = parts[2:] if len(parts) >= 3 and parts[0].lower() == "vault" and parts[1].lower() == "atlas" else parts
                canon_rel = "/".join(norm_parts)
                bot_id = "shared"
                source = "obsidian"
                category = norm_parts[0] if len(norm_parts) > 1 else "Core Notes"
                importance = _SOURCE_IMPORTANCE["obsidian"]

                owner_first = ""
                try:
                    s_file = self.data_dir / "settings.json"
                    if s_file.is_file():
                        owner_first = (json.loads(s_file.read_text(encoding="utf-8")).get("owner_name") or "").strip().split()[0].lower()
                except Exception:
                    owner_first = ""
                profile_names = {"profile.md", "user.md"} | ({f"{owner_first}.md"} if owner_first else set())

                if len(norm_parts) >= 3 and norm_parts[0].lower() == "agents":
                    bot_id = self._clean_bot_id(norm_parts[1])
                    category = f"Agent/{bot_id}"
                    importance = 1.8
                elif path.name.lower() in profile_names:
                    bot_id = "atlas"
                    source = "profile"
                    category = "Profile"
                    importance = _SOURCE_IMPORTANCE["profile"]
                elif "browser notes" in rel.lower():
                    source = "browser"
                    category = "Browser Notes"
                    importance = _SOURCE_IMPORTANCE["browser"]
                elif "/_staging/" in ("/" + rel.lower()) or rel.lower().endswith("imported activity.md"):
                    importance = 0.85

                title = meta.get("title") or path.stem.replace("_", " ").strip()
                _, changed = self.upsert(
                    source=source,
                    source_key=f"vault:{canon_rel.lower()}",
                    title=title,
                    content=body or raw,
                    bot_id=bot_id,
                    category=category,
                    tags=tags,
                    entities=entities,
                    importance=importance,
                )
                if changed:
                    updated += 1
                else:
                    skipped += 1
            except Exception:
                errors += 1
        return {"scanned": scanned, "updated": updated, "skipped": skipped, "errors": errors}

    def ingest_training(self, atlas_root: Path) -> dict[str, int]:
        """Import curated training datasets (JSONL) and learned Q&A into inbuilt memory."""
        updated = skipped = 0
        ds_dir = Path(atlas_root) / "models" / "finetune" / "datasets"
        if ds_dir.is_dir():
            for jf in ds_dir.glob("*.jsonl"):
                try:
                    for line in jf.read_text(encoding="utf-8", errors="ignore").splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        obj = json.loads(line)
                        msgs = obj.get("messages") or []
                        u = next((m.get("content", "") for m in msgs if m.get("role") == "user"), "").strip()
                        a = next((m.get("content", "") for m in msgs if m.get("role") == "assistant"), "").strip()
                        if not u or not a:
                            continue
                        # Unwrap JSON plan answers cleanly for natural recall
                        try:
                            parsed = json.loads(a)
                            if isinstance(parsed, dict) and parsed.get("answer"):
                                a_clean = str(parsed["answer"])
                            else:
                                a_clean = a
                        except Exception:
                            a_clean = a
                        bid = str(obj.get("bot_id") or "atlas")
                        proc = str(obj.get("process") or "training")
                        eid = str(obj.get("id") or hashlib.sha256((u + a_clean).encode("utf-8")).hexdigest()[:16])
                        _, changed = self.upsert(
                            source="training",
                            source_key=f"training:{bid}:{eid}",
                            title=u[:120],
                            content=f"Q: {u}\nA: {a_clean}",
                            bot_id=bid,
                            category=f"Training/{proc}",
                            tags=f"training, {proc}",
                        )
                        if changed:
                            updated += 1
                        else:
                            skipped += 1
                except Exception:
                    continue

        qa_path = self.data_dir / "learned-qa.json"
        if qa_path.is_file():
            try:
                qa_raw = json.loads(qa_path.read_text(encoding="utf-8"))
                items = qa_raw.get("items") if isinstance(qa_raw, dict) else (qa_raw if isinstance(qa_raw, list) else [])
                for item in items or []:
                    if not isinstance(item, dict) or not item.get("question") or not item.get("answer"):
                        continue
                    q = str(item["question"]).strip()
                    a = str(item["answer"]).strip()
                    bid = str(item.get("bot_id") or "atlas")
                    h = hashlib.sha256((bid + q).encode("utf-8")).hexdigest()[:16]
                    _, changed = self.upsert(
                        source="training",
                        source_key=f"learned_qa:{bid}:{h}",
                        title=q[:120],
                        content=f"Q: {q}\nA: {a}",
                        bot_id=bid,
                        category="Learned Q&A",
                        tags="learned-qa, training",
                        importance=1.55,
                    )
                    if changed:
                        updated += 1
                    else:
                        skipped += 1
            except Exception:
                pass
        return {"updated": updated, "skipped": skipped}

    def ingest_bot_knowledge(self) -> dict[str, int]:
        """Import per-bot reference knowledge and saved virtual computer markdown notes."""
        updated = skipped = 0
        kb_root = self.data_dir / "bot-knowledge"
        if kb_root.is_dir():
            for bot_dir in kb_root.iterdir():
                if not bot_dir.is_dir():
                    continue
                bid = bot_dir.name
                idx = bot_dir / "index.json"
                if not idx.is_file():
                    continue
                try:
                    entries = json.loads(idx.read_text(encoding="utf-8"))
                    for item in entries or []:
                        if not isinstance(item, dict) or not item.get("id"):
                            continue
                        tfile = bot_dir / "text" / f"{item['id']}.txt"
                        if not tfile.is_file():
                            continue
                        title = str(item.get("title") or "Knowledge Note")
                        body = tfile.read_text(encoding="utf-8", errors="ignore").strip()
                        if not body:
                            continue
                        src = "browser" if title.lower().startswith("browser:") else "knowledge"
                        _, changed = self.upsert(
                            source=src,
                            source_key=f"botkb:{bid}:{item['id']}",
                            title=title,
                            content=body,
                            bot_id=bid,
                            category="Browser Notes" if src == "browser" else f"Bot Knowledge/{bid}",
                            tags=src,
                        )
                        if changed:
                            updated += 1
                        else:
                            skipped += 1
                except Exception:
                    continue
        return {"updated": updated, "skipped": skipped}

    def ingest_turn(self, user_text: str, assistant_text: str, *, bot_id: str = "atlas", source: str = "chat", category: str = "") -> str:
        """Persist meaningful chat or voice exchanges into inbuilt memory."""
        u = str(user_text or "").strip()
        a = str(assistant_text or "").strip()
        if len(u) < 4 or len(a) < 12 or _TRIVIAL_CHAT_RE.fullmatch(u):
            return ""
        src = "voice" if source == "voice" else "chat"
        h = hashlib.sha256(f"{bot_id}|{u.lower()[:240]}".encode("utf-8")).hexdigest()[:16]
        mid, _ = self.upsert(
            source=src,
            source_key=f"{src}:{bot_id}:{h}",
            title=u[:120],
            content=f"User: {u}\nAtlas: {a}",
            bot_id=bot_id,
            category=category or ("Voice Memory" if src == "voice" else "Chat Memory"),
            tags=src,
        )
        return mid

    def sync_all(self, obsidian_root: Path, atlas_root: Path) -> dict[str, Any]:
        """Run full data orchestration across portable memory-vault, Obsidian, training datasets, and bot knowledge."""
        t0 = time.perf_counter()
        self._ensure_portable_vault()
        portable = self.ingest_obsidian(self.vault_dir)
        obs = self.ingest_obsidian(obsidian_root) if Path(obsidian_root).resolve() != self.vault_dir.resolve() else {"scanned": 0, "updated": 0, "skipped": 0, "errors": 0}
        trn = self.ingest_training(atlas_root)
        kb = self.ingest_bot_knowledge()
        exported = self.export_to_portable_vault()
        dream_res = supermemory_engine.run_dream_pass(self, bot_id="atlas", max_docs=100, use_llm=False)
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('last_sync_at', ?)", (str(int(now)),))
        st = self.stats()
        st["sync"] = {
            "portable": portable,
            "obsidian": obs,
            "training": trn,
            "knowledge": kb,
            "exported_md": exported,
            "supermemory_dream": dream_res,
            "elapsed_s": round(time.perf_counter() - t0, 2),
        }
        return st

    def export_to_portable_vault(self) -> int:
        """Materialize all inbuilt memories as portable .md files inside <atlasRoot>/memory-vault/."""
        self._ensure_portable_vault()
        written = 0
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT title, content, category, tags, source, bot_id FROM memories ORDER BY updated_at DESC"
            ).fetchall()
        for title, content, cat, tags, src, bid in rows:
            try:
                md_path = self._note_md_path(cat, title, bot_id=bid)
                if not md_path.exists():
                    if self._write_portable_md(title=title, content=content, category=cat, tags=tags, source=src, bot_id=bid):
                        written += 1
            except Exception:
                continue
        return written

    def list_tree(self, *, bot_id: str = "atlas", query: str = "", tag: str = "") -> dict[str, Any]:
        """Return Obsidian-style folder tree & tag index for the Memories Vault Explorer."""
        bid = self._clean_bot_id(bot_id)
        q = str(query or "").strip().lower()
        tfilter = str(tag or "").strip().lower().lstrip("#")
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, title, category, source, tags, entities, bot_id, updated_at, length(content) "
                "FROM memories WHERE bot_id IN (?, 'shared') ORDER BY category ASC, updated_at DESC",
                (bid,),
            ).fetchall()
        folders: dict[str, list[dict[str, Any]]] = {}
        tag_counts: dict[str, int] = {}
        total_matched = 0
        for mid, title, cat, src, tags, ents, r_bid, upd, clen in rows:
            tlist = [t.strip() for t in (tags or "").split(",") if t.strip()]
            for t in tlist:
                tl = t.lower()
                tag_counts[tl] = tag_counts.get(tl, 0) + 1
            if tfilter and tfilter not in [t.lower() for t in tlist]:
                continue
            if q and (q not in title.lower() and q not in cat.lower() and q not in (tags or "").lower() and q not in (ents or "").lower()):
                continue
            total_matched += 1
            folders.setdefault(cat or "General", []).append({
                "id": mid,
                "title": title,
                "category": cat or "General",
                "source": src,
                "tags": tlist[:8],
                "bot_id": r_bid,
                "updated_at": round(upd, 1),
                "chars": clen,
            })
        top_tags = [{"tag": k, "count": v} for k, v in sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))[:30]]
        tree = [{"folder": k, "count": len(v), "notes": v} for k, v in sorted(folders.items(), key=lambda x: (-len(x[1]), x[0]))]
        return {"total": total_matched, "vault_dir": str(self.vault_dir), "folders": tree, "tags": top_tags}

    def get_note(self, *, memory_id: str = "", title: str = "", bot_id: str = "atlas") -> dict[str, Any] | None:
        """Fetch full note content + outgoing [[WikiLinks]] + incoming Backlinks."""
        bid = self._clean_bot_id(bot_id)
        with self._lock, closing(self._connect()) as conn:
            if memory_id:
                row = conn.execute(
                    "SELECT id, bot_id, source, source_key, title, category, tags, entities, content, updated_at, hit_count "
                    "FROM memories WHERE id=? AND bot_id IN (?, 'shared')",
                    (memory_id, bid),
                ).fetchone()
            elif title:
                row = conn.execute(
                    "SELECT id, bot_id, source, source_key, title, category, tags, entities, content, updated_at, hit_count "
                    "FROM memories WHERE lower(title)=lower(?) AND bot_id IN (?, 'shared') LIMIT 1",
                    (title.strip(), bid),
                ).fetchone()
                if not row:
                    row = conn.execute(
                        "SELECT id, bot_id, source, source_key, title, category, tags, entities, content, updated_at, hit_count "
                        "FROM memories WHERE lower(title) LIKE lower(?) AND bot_id IN (?, 'shared') LIMIT 1",
                        ("%" + title.strip() + "%", bid),
                    ).fetchone()
            else:
                return None
            if not row:
                return None
            mid, r_bid, src, skey, ntitle, cat, tags, ents, content, upd, hits = row
            # Resolve outgoing [[WikiLinks]]
            out_names = list(dict.fromkeys([m.strip() for m in _WIKILINK_RE.findall(content) if m.strip()]))[:30]
            outgoing = []
            for name in out_names:
                hit = conn.execute(
                    "SELECT id, title, category FROM memories WHERE lower(title)=lower(?) AND bot_id IN (?, 'shared') LIMIT 1",
                    (name, bid),
                ).fetchone()
                outgoing.append({"name": name, "id": hit[0] if hit else "", "exists": bool(hit), "category": hit[2] if hit else ""})
            # Find Backlinks (notes linking to [[ntitle]])
            bl_rows = conn.execute(
                "SELECT id, title, category, source FROM memories "
                "WHERE id != ? AND bot_id IN (?, 'shared') AND (lower(content) LIKE lower(?) OR lower(entities) LIKE lower(?)) LIMIT 30",
                (mid, bid, f"%[[{ntitle}]]%", f"%{ntitle}%"),
            ).fetchall()
            backlinks = [{"id": r[0], "title": r[1], "category": r[2], "source": r[3]} for r in bl_rows]
            return {
                "id": mid,
                "bot_id": r_bid,
                "source": src,
                "source_key": skey,
                "title": ntitle,
                "category": cat,
                "tags": [t.strip() for t in (tags or "").split(",") if t.strip()],
                "entities": [e.strip() for e in (ents or "").split(",") if e.strip()],
                "content": content,
                "updated_at": round(upd, 1),
                "hit_count": hits,
                "outgoing": outgoing,
                "backlinks": backlinks,
            }

    def save_note(self, *, title: str, content: str, category: str = "Saved Memory", memory_id: str = "", bot_id: str = "atlas", source: str = "manual") -> dict[str, Any]:
        """Create or update a note in BOTH portable memory-vault/*.md and atlas-memory.db."""
        clean_title = str(title or "").strip()[:140]
        clean_body = str(content or "").strip()
        if not clean_title or not clean_body:
            raise ValueError("Title and content are required")
        meta, body_only = _parse_frontmatter(clean_body)
        tags, entities = _extract_tags_and_entities(body_only, meta)
        cat = str(category or "Saved Memory").strip()[:80] or "Saved Memory"
        bid = self._clean_bot_id(bot_id)
        skey = ""
        if memory_id:
            with self._lock, closing(self._connect()) as conn:
                r = conn.execute("SELECT source_key, source FROM memories WHERE id=?", (memory_id,)).fetchone()
                if r:
                    skey, source = r[0], r[1]
        rel_md = self._write_portable_md(title=clean_title, content=clean_body, category=cat, tags=tags, source=source, bot_id=bid)
        if not skey:
            skey = f"portable:{rel_md}" if rel_md else f"manual:{bid}:{self._safe_slug(clean_title)}"
        mid, _ = self.upsert(
            source=source,
            source_key=skey,
            title=clean_title,
            content=clean_body,
            bot_id=bid,
            category=cat,
            tags=tags,
            entities=entities,
        )
        note = self.get_note(memory_id=mid, bot_id=bid)
        return {"ok": True, "id": mid, "vault_rel": rel_md, "note": note}

    def graph_data(self, *, bot_id: str = "atlas", focus_id: str = "", limit: int = 90) -> dict[str, Any]:
        """Return nodes and links for the interactive Obsidian-style Knowledge Graph."""
        bid = self._clean_bot_id(bot_id)
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, title, category, source, entities, tags, importance, hit_count "
                "FROM memories WHERE bot_id IN (?, 'shared') "
                "ORDER BY (importance + hit_count * 0.2) DESC, updated_at DESC LIMIT ?",
                (bid, max(limit, 30)),
            ).fetchall()
            if focus_id and not any(r[0] == focus_id for r in rows):
                fr = conn.execute(
                    "SELECT id, title, category, source, entities, tags, importance, hit_count "
                    "FROM memories WHERE id=? AND bot_id IN (?, 'shared')",
                    (focus_id, bid),
                ).fetchone()
                if fr:
                    rows.insert(0, fr)

        nodes = []
        title_to_id: dict[str, str] = {}
        cat_members: dict[str, list[str]] = {}
        for mid, title, cat, src, ents, tags, imp, hits in rows:
            title_to_id[title.lower()] = mid
            cat_members.setdefault(cat, []).append(mid)
            nodes.append({
                "id": mid,
                "title": title[:48],
                "category": cat,
                "source": src,
                "weight": round(float(imp) + min(hits, 10) * 0.15, 2),
            })

        edges = []
        seen_edges: set[tuple[str, str]] = set()
        for mid, title, cat, src, ents, tags, imp, hits in rows:
            for e in [x.strip().lower() for x in (ents or "").split(",") if x.strip()]:
                target = title_to_id.get(e)
                if target and target != mid:
                    pair = (mid, target) if mid < target else (target, mid)
                    if pair not in seen_edges:
                        seen_edges.add(pair)
                        edges.append({"source": mid, "target": target, "kind": "wikilink"})

        # Connect notes inside the same folder hub cleanly so every category forms a readable cluster
        for cat, members in cat_members.items():
            hub = members[0]
            for other in members[1:14]:
                pair = (hub, other) if hub < other else (other, hub)
                if pair not in seen_edges:
                    seen_edges.add(pair)
                    edges.append({"source": hub, "target": other, "kind": "folder"})

        if focus_id:
            neighbor_ids = {focus_id}
            for e in edges:
                if e["source"] == focus_id:
                    neighbor_ids.add(e["target"])
                elif e["target"] == focus_id:
                    neighbor_ids.add(e["source"])
            local_nodes = [n for n in nodes if n["id"] in neighbor_ids]
            local_edges = [e for e in edges if e["source"] in neighbor_ids and e["target"] in neighbor_ids]
            return {"nodes": local_nodes, "edges": local_edges, "mode": "local", "focus_id": focus_id}

        return {"nodes": nodes, "edges": edges, "mode": "global", "focus_id": ""}

    def retrieve(self, query: str, *, bot_id: str = "atlas", limit: int = 8, sources: list[str] | None = None) -> list[dict[str, Any]]:
        """Supermemory Hybrid Recall: active atomic facts (`is_latest=1`) + graph relations + FTS5 BM25 documents."""
        bid = self._clean_bot_id(bot_id)
        q = str(query or "").strip()
        if re.search(r"\b(?:who am i|about me|my profile|my preferences|know about me)\b", q, re.I):
            owner_hint = ""
            try:
                s_file = self.data_dir / "settings.json"
                if s_file.is_file():
                    owner_hint = str(json.loads(s_file.read_text(encoding="utf-8")).get("owner_name") or "").strip()
            except Exception:
                owner_hint = ""
            q += f" {owner_hint} profile" if owner_hint else " user profile"
        tokens = [w.lower() for w in re.findall(r"[^\W_]{2,}", q, re.UNICODE) if w.lower() not in _SKIP_TOKENS][:12]
        if not tokens:
            return []
        expr = " OR ".join('"' + t.replace('"', "") + '"' for t in tokens)

        sql = (
            "SELECT m.id, m.bot_id, m.source, m.source_key, m.title, m.category, m.content, m.importance, "
            "bm25(memories_fts, 0.0, 0.0, 5.0, 3.0, 2.0, 1.0) AS rank "
            "FROM memories_fts JOIN memories m ON m.id = memories_fts.id "
            "WHERE memories_fts MATCH ? AND m.bot_id IN (?, 'shared') "
        )
        params: list[Any] = [expr, bid]
        if sources:
            placeholders = ",".join("?" for _ in sources)
            sql += f"AND m.source IN ({placeholders}) "
            params.extend(sources)
        sql += "ORDER BY (rank / MAX(m.importance, 0.5)) ASC LIMIT ?"
        params.append(max(limit * 3, 24))

        with self._lock, closing(self._connect()) as conn:
            results: list[dict[str, Any]] = []
            seen_doc_ids: set[str] = set()
            # 1. Active Supermemory atomic facts (`is_latest=1, forgotten=0`) + 1-hop related graph facts
            if not sources:
                try:
                    fact_hits = supermemory_engine.search_facts(conn, q, bot_id=bid, limit=min(3, limit), include_related=True)
                    for fh in fact_hits:
                        rel_txt = ""
                        if fh.get("related"):
                            rel_parts = [f"[{r['relation']}: {r['memory']}]" for r in fh["related"][:2] if r.get("is_latest") or r.get("relation") != "updates"]
                            if rel_parts:
                                rel_txt = " " + " ".join(rel_parts)
                        results.append({
                            "id": fh["id"],
                            "doc_id": fh["doc_id"],
                            "path": f"supermemory/{fh['bucket']}/{fh['id']}",
                            "title": f"Memory ({fh['bucket'].title()})",
                            "category": fh["bucket"].title(),
                            "source": "supermemory",
                            "source_key": fh["id"],
                            "bot_id": fh["bot_id"],
                            "excerpt": (fh["memory"] + rel_txt)[:1200],
                            "tier": "supermemory-fact",
                            "related": fh.get("related", []),
                        })
                except Exception:
                    pass

            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.Error:
                return results[:limit]
            hit_ids = []
            for mid, r_bid, src, skey, title, cat, content, imp, _rank in rows:
                if len(results) >= limit:
                    break
                if mid in seen_doc_ids:
                    continue
                seen_doc_ids.add(mid)
                low = content.lower()
                positions = [low.find(t) for t in tokens if t in low]
                start = max(0, min(positions) - 220) if positions else 0
                excerpt = content[start:start + 1600].strip()
                results.append({
                    "id": mid,
                    "path": f"inbuilt/{cat}/{title}",
                    "title": title,
                    "category": cat,
                    "source": src,
                    "source_key": skey,
                    "bot_id": r_bid,
                    "excerpt": excerpt,
                    "tier": "inbuilt-" + src,
                })
                hit_ids.append(mid)
            if hit_ids:
                now = time.time()
                with conn:
                    conn.executemany(
                        "UPDATE memories SET hit_count = hit_count + 1, last_accessed = ? WHERE id = ?",
                        [(now, mid) for mid in hit_ids],
                    )
            return results[:limit]

    def get_profile(self, *, bot_id: str = "atlas", query: str = "") -> dict[str, Any]:
        bid = self._clean_bot_id(bot_id)
        with self._lock, closing(self._connect()) as conn, conn:
            return supermemory_engine.build_user_profile(conn, bot_id=bid, query=query)

    def profile_prompt(self, bot_id: str = "atlas") -> str:
        bid = self._clean_bot_id(bot_id)
        with self._lock, closing(self._connect()) as conn, conn:
            return supermemory_engine.compact_profile_prompt(conn, bot_id=bid)

    def supermemory_graph(
        self,
        *,
        bot_id: str = "atlas",
        space: str = "all",
        query: str = "",
        include_superseded: bool = True,
        limit: int = 52,
    ) -> dict[str, Any]:
        bid = self._clean_bot_id(bot_id)
        with self._lock, closing(self._connect()) as conn, conn:
            return supermemory_engine.build_supermemory_graph(
                conn,
                bot_id=bid,
                space=space,
                query=query,
                include_superseded=include_superseded,
                doc_limit=limit,
            )

    def add_supermemory(
        self,
        *,
        content: str,
        title: str = "",
        bot_id: str = "atlas",
        category: str = "",
    ) -> dict[str, Any]:
        """Universal Supermemory ingestion: accepts atomic fact, Markdown note, or live https:// URL."""
        raw = str(content or "").strip()
        if not raw:
            raise ValueError("Memory content or URL is required")
        bid = self._clean_bot_id(bot_id)
        is_url = bool(re.match(r"^https?://\S+$", raw, re.I))
        if is_url:
            fetched_title, fetched_body = supermemory_engine.fetch_url_readable(raw)
            final_title = str(title or "").strip()[:140] or fetched_title
            final_cat = str(category or "").strip()[:80] or "Browser Notes"
            saved = self.save_note(
                title=final_title,
                content=fetched_body,
                category=final_cat,
                bot_id=bid,
                source="browser",
            )
            doc_id = saved["id"]
        else:
            inferred_title = str(title or "").strip()[:140]
            if not inferred_title:
                first_ln = next((ln.strip("# -*").strip() for ln in raw.splitlines() if ln.strip()), "Saved Memory")
                inferred_title = first_ln[:84]
            final_cat = str(category or "").strip()[:80] or "Saved Memory"
            saved = self.save_note(
                title=inferred_title,
                content=raw,
                category=final_cat,
                bot_id=bid,
                source="manual",
            )
            doc_id = saved["id"]

        with self._lock, closing(self._connect()) as conn, conn:
            facts = supermemory_engine.extract_and_link_facts(
                conn,
                doc_id=doc_id,
                bot_id=bid,
                title=saved["note"]["title"] if saved.get("note") else (title or "Memory"),
                content=saved["note"]["content"] if saved.get("note") else raw,
                source="browser" if is_url else "manual",
                category=final_cat,
                scrub_fn=self._scrub_text,
                max_facts=6,
            )
        return {
            "ok": True,
            "id": doc_id,
            "kind": "url" if is_url else "note",
            "vault_rel": saved.get("vault_rel", ""),
            "note": saved.get("note"),
            "extracted_facts": facts,
        }

    def forget_fact(self, *, fact_id: str = "", query: str = "", bot_id: str = "atlas", restore: bool = False) -> dict[str, Any]:
        bid = self._clean_bot_id(bot_id)
        with self._lock, closing(self._connect()) as conn, conn:
            return supermemory_engine.forget_or_restore_fact(conn, bot_id=bid, fact_id=fact_id, query=query, restore=restore)

    def dream(self, *, bot_id: str = "atlas", max_docs: int = 90, use_llm: bool = True) -> dict[str, Any]:
        bid = self._clean_bot_id(bot_id)
        return supermemory_engine.run_dream_pass(self, bot_id=bid, max_docs=max_docs, use_llm=use_llm)

    def stats(self, *, recent_limit: int = 12) -> dict[str, Any]:
        with self._lock, closing(self._connect()) as conn:
            total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            by_source = {row[0]: row[1] for row in conn.execute("SELECT source, COUNT(*) FROM memories GROUP BY source")}
            by_category = {row[0]: row[1] for row in conn.execute("SELECT category, COUNT(*) FROM memories GROUP BY category ORDER BY COUNT(*) DESC LIMIT 12")}
            last_sync_row = conn.execute("SELECT value FROM meta WHERE key='last_sync_at'").fetchone()
            recent_rows = conn.execute(
                "SELECT id, title, source, category, bot_id, updated_at, substr(content, 1, 220) "
                "FROM memories ORDER BY updated_at DESC LIMIT ?",
                (recent_limit,),
            ).fetchall()
            sm_counts = conn.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE forgotten = 0 AND is_latest = 1),
                    COUNT(*) FILTER (WHERE forgotten = 0 AND is_static = 1 AND is_latest = 1),
                    COUNT(*) FILTER (WHERE forgotten = 0 AND is_static = 0 AND is_latest = 1),
                    (SELECT COUNT(*) FROM memory_relations)
                FROM memory_facts
                """
            ).fetchone()
        size_mb = round(self.db_path.stat().st_size / (1024 * 1024), 2) if self.db_path.is_file() else 0.0
        return {
            "indexed": total,
            "total": total,
            "db_path": str(self.db_path),
            "db_mb": size_mb,
            "by_source": by_source,
            "by_category": by_category,
            "last_sync_at": int(last_sync_row[0]) if last_sync_row and str(last_sync_row[0]).isdigit() else 0,
            "supermemory": {
                "active_facts": sm_counts[0] if sm_counts else 0,
                "static_facts": sm_counts[1] if sm_counts else 0,
                "dynamic_facts": sm_counts[2] if sm_counts else 0,
                "relations": sm_counts[3] if sm_counts else 0,
            },
            "recent": [
                {
                    "id": r[0], "title": r[1], "source": r[2], "category": r[3],
                    "bot_id": r[4], "updated_at": round(r[5], 1), "preview": r[6],
                }
                for r in recent_rows
            ],
        }


_INSTANCE: MemoryOrchestrator | None = None
_INSTANCE_LOCK = threading.Lock()


def orchestrator(data_dir: Path | None = None) -> MemoryOrchestrator:
    global _INSTANCE
    with _INSTANCE_LOCK:
        target = Path(data_dir) if data_dir is not None else (Path(__file__).resolve().parent / "data")
        if _INSTANCE is None or _INSTANCE.data_dir.resolve() != target.resolve():
            _INSTANCE = MemoryOrchestrator(target)
        return _INSTANCE
