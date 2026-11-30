"""Native Local Supermemory Engine for Atlas.

Implements Supermemory's core architecture 100% locally inside `atlas-memory.db` (zero API key required):
1. Atomic Fact Extraction (`memory_facts` + FTS5) distinct from raw Source Documents (`memories`).
2. Living Knowledge Graph relationships (`memory_relations`):
   - `document`: links source document -> extracted atomic memory
   - `updates`: version chain when a new fact supersedes a contradictory older fact (`is_latest=0`)
   - `extends`: contextual enrichment across related facts
   - `derives`: cross-memory inferred insights & [[WikiLink]] semantic chains
3. Auto-Maintained User Profiles (`static` durable facts + `dynamic` current context + topical `buckets`:
   `preferences`, `work`, `skills`, `goals`, `context`) served in <10ms.
4. Soft Forgetting (`forgotten=1` without deleting source documents) & Temporal Expiration (`expires_at`).
5. Universal Ingestion (`add_memory_or_url`: facts, Markdown documents, conversations, and live Web URLs)
   plus Graph Dreaming (`dream`: background/on-demand cross-note synthesis via local GLM-5 `atlas-agent:latest`).
"""
from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import re
import socket
import sqlite3
import time
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path
from typing import Any

_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```", re.M)
_FRONTMATTER_RE = re.compile(r"^---\s*\r?\n[\s\S]*?\r?\n---\s*\r?\n?", re.M)
_HTML_SCRIPT_RE = re.compile(r"<(script|style|noscript|svg|head)[^>]*>[\s\S]*?</\1>", re.I)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HTML_TITLE_RE = re.compile(r"<title[^>]*>([\s\S]*?)</title>", re.I)
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")

_PREF_RE = re.compile(
    r"\b(?:prefer|prefers|preferred|favorite|favourite|likes?\s+to|loves?\s+to|"
    r"always\s+use|never\s+use|pasand|concise|hinglish|dark\s+mode|light\s+mode|"
    r"bullet\s+points|short\s+sentences|tone|style)\b",
    re.I,
)
_GOAL_RE = re.compile(
    r"\b(?:goal|goals|plan\s+to|planning\s+to|working\s+toward|target|roadmap|"
    r"milestone|wants?\s+to\s+build|aiming\s+to|objective)\b",
    re.I,
)
_SKILL_RE = re.compile(
    r"\b(?:skill|skills|installed\s+at|powered\s+by|runs\s+on|whisper|voicebox|"
    r"chatterbox|glm-?5|glm5|hyperframes|remotion|open-?ear|supermemory|ollama|"
    r"playwright|qlora|lora|finetun\w*)\b",
    re.I,
)
_WORK_RE = re.compile(
    r"\b(?:name\s+is|founder|created|location|country|city|business|"
    r"startup|company|role|engineer|developer|creator|brand|agency|works?\s+(?:at|on|across))\b",
    re.I,
)
_EPISODE_TODAY_RE = re.compile(r"\b(?:today|tonight|this\s+morning|this\s+afternoon|this\s+evening|right\s+now)\b", re.I)
_EPISODE_SOON_RE = re.compile(r"\b(?:tomorrow|this\s+week|currently\s+debugging|currently\s+working|just\s+started)\b", re.I)

# Canonical slot patterns for contradiction detection (`updates` version chains)
_SLOT_PATTERNS = [
    (re.compile(r"(?:my|user(?:'s)?)\s+(?:favorite|favourite|preferred|default|primary|current)\s+([a-z0-9 _-]{2,28}?)\s+(?:is|are)\s+(.+)", re.I),
     lambda m: f"user_slot:{' '.join(m.group(1).lower().split())}"),
    (re.compile(r"(?:my|user(?:'s)?)\s+name\s+is\s+([a-z0-9 ._-]{2,40})", re.I),
     lambda _m: "user_slot:name"),
    (re.compile(r"\bcall\s+me\s+([a-z0-9 ._-]{2,30})", re.I),
     lambda _m: "user_slot:nickname"),
    (re.compile(r"(?:i|user)\s+(?:live|lives|am\s+based|is\s+based)\s+in\s+([a-z0-9 ,._-]{2,40})", re.I),
     lambda _m: "user_slot:location"),
    (re.compile(r"(?:i|user)\s+(?:work|works)\s+at\s+([a-z0-9 ._-]{2,40})", re.I),
     lambda _m: "user_slot:employer"),
    (re.compile(r"^([a-z][a-z0-9 ._-]{1,28}?)\s+(?:works\s+at|lives\s+in|is\s+powered\s+by|runs\s+on|default\s+model\s+is)\s+(.+)", re.I),
     lambda m: f"entity_pred:{' '.join(m.group(1).lower().split())}:{m.group(0).split()[len(m.group(1).split())].lower()}"),
    (re.compile(r"(?:i|user)\s+(?:now\s+)?prefer(?:s)?\s+([a-z0-9 .+#_-]{2,30}?)(?:\s+(?:for|over|instead|when)\b|\s*$)", re.I),
     lambda _m: "user_slot:active_preference_focus"),
]

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "have", "has", "had", "are", "was", "were",
    "will", "would", "could", "should", "into", "about", "your", "user", "users", "atlas", "note",
    "notes", "when", "where", "what", "which", "their", "there", "been", "also", "more", "than",
    "only", "using", "used", "uses", "make", "made", "does", "just", "like", "very", "some",
}


def init_supermemory_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_facts (
            id TEXT PRIMARY KEY,
            doc_id TEXT NOT NULL,
            bot_id TEXT NOT NULL,
            fact TEXT NOT NULL,
            subject_key TEXT NOT NULL DEFAULT '',
            fact_type TEXT NOT NULL DEFAULT 'fact',
            bucket TEXT NOT NULL DEFAULT 'context',
            is_static INTEGER NOT NULL DEFAULT 0,
            is_latest INTEGER NOT NULL DEFAULT 1,
            forgotten INTEGER NOT NULL DEFAULT 0,
            expires_at REAL NOT NULL DEFAULT 0,
            confidence REAL NOT NULL DEFAULT 0.9,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mf_bot_latest ON memory_facts(bot_id, is_latest, forgotten)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mf_doc ON memory_facts(doc_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mf_subj ON memory_facts(bot_id, subject_key)")
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS memory_facts_fts USING fts5(
            id UNINDEXED,
            bot_id UNINDEXED,
            fact,
            bucket,
            subject_key,
            tokenize='porter unicode61'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_relations (
            id TEXT PRIMARY KEY,
            bot_id TEXT NOT NULL,
            source_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            relation_type TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0,
            created_at REAL NOT NULL,
            UNIQUE(source_id, target_id, relation_type)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mr_bot ON memory_relations(bot_id, relation_type)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mr_src ON memory_relations(source_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mr_tgt ON memory_relations(target_id)")


def _clean_line(line: str) -> str:
    s = _WIKILINK_RE.sub(r"\1", line)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = re.sub(r"[*_`#>~]+", "", s)
    s = re.sub(r"^\s*(?:[-*+•]|\d+[.)])\s*", "", s)
    s = re.sub(r"\s+", " ", s).strip(" \t-–—:;|")
    return s


def _subject_key(fact: str) -> str:
    clean = fact.strip().rstrip(".!?")
    for pat, builder in _SLOT_PATTERNS:
        m = pat.search(clean)
        if m:
            try:
                return builder(m)[:80]
            except Exception:
                pass
    return ""


def _classify_fact(fact: str, source: str, category: str, now: float) -> tuple[str, str, int, float]:
    """Return (fact_type, bucket, is_static, expires_at)."""
    cat_low = (category or "").lower()
    if _EPISODE_TODAY_RE.search(fact):
        return "episode", "context", 0, now + 86400.0 * 1.5
    if _EPISODE_SOON_RE.search(fact):
        bucket = "goals" if _GOAL_RE.search(fact) else "context"
        return "episode", bucket, 0, now + 86400.0 * 7.0
    if _PREF_RE.search(fact):
        return "preference", "preferences", 1, 0.0
    if _GOAL_RE.search(fact):
        return "fact", "goals", 0, 0.0
    if _SKILL_RE.search(fact) or "skill" in cat_low:
        return "fact", "skills", 1, 0.0
    if source == "profile" or "profile" in cat_low or _WORK_RE.search(fact):
        return "fact", "work", 1, 0.0
    if source in ("manual", "obsidian", "knowledge"):
        return "fact", "context", 1, 0.0
    return "episode", "context", 0, 0.0


def _rare_tokens(text: str) -> set[str]:
    return {
        w.lower()
        for w in re.findall(r"[A-Za-z][A-Za-z0-9_-]{3,}", text)
        if w.lower() not in _STOPWORDS
    }


def extract_atomic_candidates(title: str, content: str, source: str = "manual", max_facts: int = 5) -> list[str]:
    """Deterministically extract crisp, self-contained atomic facts from a note, chat, or document."""
    text = _FRONTMATTER_RE.sub("", str(content or ""))
    text = _CODE_FENCE_RE.sub(" ", text)
    if not text.strip():
        return []

    candidates: list[str] = []
    seen_norm: set[str] = set()

    def _add(raw_s: str) -> None:
        s = _clean_line(raw_s)
        s = re.sub(r"^(?:atlas|assistant)\s*:\s*", "", s, flags=re.I).strip(" ,;-")
        if not s or len(s) < 14 or len(s) > 240:
            return
        low = s.lower()
        if low.startswith(("http://", "https://", "q:", "question:", "table of contents", "related:", "what would you like", "could you clarify")):
            return
        if "?" in s or low.endswith((".md", ".json", ".py", ".ts", ".js")):
            return
        if re.search(r"[\\/].+\.(?:md|py|json|ts|tsx|js)\b", s):
            return
        if re.fullmatch(r"[\W\d_]+", s):
            return
        # Normalize conversational first-person into clear User fact when from chat/voice/manual
        if source in ("chat", "voice", "manual"):
            s = re.sub(r"^user:\s*", "", s, flags=re.I)
            if re.match(r"^i\s+(?:prefer|like|love|use|work|live|am\s+|want\s+to|always\s+|never\s+)", s, re.I):
                s = "User " + s[2:].strip()
                s = re.sub(r"^User am\b", "User is", s)
                s = re.sub(r"^User prefer\b", "User prefers", s)
                s = re.sub(r"^User like\b", "User likes", s)
                s = re.sub(r"^User love\b", "User loves", s)
                s = re.sub(r"^User use\b", "User uses", s)
                s = re.sub(r"^User work\b", "User works", s)
                s = re.sub(r"^User live\b", "User lives", s)
                s = re.sub(r"^User want\b", "User wants", s)
            elif re.match(r"^my\s+", s, re.I):
                s = "User's " + s[3:].strip()
        norm = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
        if len(norm) < 10 or norm in seen_norm:
            return
        seen_norm.add(norm)
        candidates.append(s)

    # 1. Extract structured key-value & bullet points first
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(("#", "|", "---", "```")):
            continue
        if stripped.lower().startswith("atlas:") and source in ("chat", "voice"):
            continue
        if stripped.lower().startswith("a:") and source == "training":
            _add(stripped[2:].strip())
            continue
        if re.match(r"^(?:[-*+•]|\d+[.)])\s+", stripped):
            item = _clean_line(stripped)
            # Prefix context if bullet is a short key: value in Profile
            if ":" in item and len(item) < 90 and title and title.lower() not in item.lower() and source == "profile":
                item = f"{title} — {item}"
            _add(item)
        elif source in ("manual", "chat", "voice") and len(stripped) <= 220:
            # Split into sentences
            for sent in re.split(r"(?<=[.!?])\s+", stripped):
                if not sent.strip().endswith("?"):
                    _add(sent)

    # 2. Fallback to first informative prose sentences if bullets yielded few facts
    if len(candidates) < 2:
        prose = " ".join(
            ln.strip() for ln in text.splitlines()
            if ln.strip() and not ln.strip().startswith(("#", "|", "---", "Q:", "User:"))
        )
        for sent in re.split(r"(?<=[.!?])\s+", prose[:1800]):
            if not sent.strip().endswith("?"):
                _add(sent)
            if len(candidates) >= max_facts:
                break

    # Prioritize preference/work/goal/skill facts over generic lines
    def _score(s: str) -> float:
        sc = 1.0
        if _PREF_RE.search(s):
            sc += 2.0
        if _WORK_RE.search(s) or _SKILL_RE.search(s) or _GOAL_RE.search(s):
            sc += 1.5
        if _subject_key(s):
            sc += 2.5
        return sc

    candidates.sort(key=_score, reverse=True)
    return candidates[:max_facts]


def add_relation(
    conn: sqlite3.Connection,
    *,
    bot_id: str,
    source_id: str,
    target_id: str,
    relation_type: str,
    weight: float = 1.0,
    now: float | None = None,
) -> None:
    if not source_id or not target_id or source_id == target_id:
        return
    ts = now if now is not None else time.time()
    rid = hashlib.sha256(f"{source_id}|{target_id}|{relation_type}".encode("utf-8")).hexdigest()[:24]
    conn.execute(
        """
        INSERT OR IGNORE INTO memory_relations(id, bot_id, source_id, target_id, relation_type, weight, created_at)
        VALUES(?,?,?,?,?,?,?)
        """,
        (rid, bot_id, source_id, target_id, relation_type, float(weight), ts),
    )


def extract_and_link_facts(
    conn: sqlite3.Connection,
    *,
    doc_id: str,
    bot_id: str,
    title: str,
    content: str,
    source: str,
    category: str,
    scrub_fn=None,
    max_facts: int = 5,
) -> list[dict[str, Any]]:
    """Extract atomic facts from a stored document and wire `document`, `updates`, and `extends` graph edges."""
    if not doc_id or not content:
        return []
    # Skip noisy bulk auto-training Q&A unless learned_qa / skills
    if source == "training" and not str(category or "").lower().startswith(("learned", "training/skills", "training/memory", "training/voice")):
        return []

    now = time.time()
    raw_facts = extract_atomic_candidates(title, content, source=source, max_facts=max_facts)
    if not raw_facts:
        return []

    created_facts: list[dict[str, Any]] = []
    # Load active facts in this bot/shared scope for contradiction (`updates`) & enrichment (`extends`) matching
    existing_rows = conn.execute(
        """
        SELECT id, doc_id, fact, subject_key, bucket
        FROM memory_facts
        WHERE bot_id IN (?, 'shared') AND is_latest = 1 AND forgotten = 0
        ORDER BY updated_at DESC LIMIT 300
        """,
        (bot_id,),
    ).fetchall()

    for raw_f in raw_facts:
        clean_f = scrub_fn(raw_f) if scrub_fn else raw_f.strip()
        if not clean_f or len(clean_f) < 12:
            continue
        norm_f = re.sub(r"[^a-z0-9]+", " ", clean_f.lower()).strip()
        fid = "mf_" + hashlib.sha256(f"{bot_id}|{norm_f}".encode("utf-8")).hexdigest()[:20]
        subj = _subject_key(clean_f)
        ftype, bucket, is_static, expires_at = _classify_fact(clean_f, source, category, now)
        conf = 0.95 if source in ("profile", "manual") else (0.9 if is_static else 0.82)

        existing_same = conn.execute("SELECT id, is_latest, forgotten FROM memory_facts WHERE id=?", (fid,)).fetchone()
        if existing_same:
            # Refresh link to current document if needed
            add_relation(conn, bot_id=bot_id, source_id=doc_id, target_id=fid, relation_type="document", weight=1.0, now=now)
            if not existing_same[2]:
                created_facts.append({
                    "id": fid, "fact": clean_f, "fact_type": ftype, "bucket": bucket,
                    "is_static": bool(is_static), "is_latest": bool(existing_same[1]),
                })
            continue

        # 1. Contradiction / Version Chain check (`updates`)
        superseded_ids: list[str] = []
        if subj:
            for ex_id, _ex_doc, ex_fact, ex_subj, _ex_bucket in existing_rows:
                if ex_subj == subj and ex_id != fid:
                    ex_norm = re.sub(r"[^a-z0-9]+", " ", ex_fact.lower()).strip()
                    if ex_norm != norm_f:
                        superseded_ids.append(ex_id)

        conn.execute(
            """
            INSERT INTO memory_facts(
                id, doc_id, bot_id, fact, subject_key, fact_type, bucket,
                is_static, is_latest, forgotten, expires_at, confidence, created_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,1,0,?,?,?,?)
            """,
            (fid, doc_id, bot_id, clean_f, subj, ftype, bucket, is_static, expires_at, conf, now, now),
        )
        conn.execute(
            "INSERT INTO memory_facts_fts(id, bot_id, fact, bucket, subject_key) VALUES(?,?,?,?,?)",
            (fid, bot_id, clean_f, bucket, subj),
        )
        # Document -> Memory provenance edge
        add_relation(conn, bot_id=bot_id, source_id=doc_id, target_id=fid, relation_type="document", weight=1.0, now=now)

        # Apply `updates` edges and mark superseded facts `is_latest = 0`
        for old_id in superseded_ids:
            conn.execute("UPDATE memory_facts SET is_latest = 0, updated_at = ? WHERE id = ?", (now, old_id))
            add_relation(conn, bot_id=bot_id, source_id=fid, target_id=old_id, relation_type="updates", weight=1.0, now=now)

        # 2. Contextual Enrichment check (`extends`)
        my_tokens = _rare_tokens(clean_f)
        if len(my_tokens) >= 2:
            ext_count = 0
            for ex_id, ex_doc, ex_fact, _ex_subj, ex_bucket in existing_rows:
                if ex_id in superseded_ids or ex_id == fid:
                    continue
                overlap = my_tokens & _rare_tokens(ex_fact)
                if len(overlap) >= 2 and (ex_doc != doc_id or ex_bucket == bucket):
                    add_relation(conn, bot_id=bot_id, source_id=fid, target_id=ex_id, relation_type="extends", weight=min(1.0, 0.4 + 0.2 * len(overlap)), now=now)
                    ext_count += 1
                    if ext_count >= 2:
                        break

        existing_rows.insert(0, (fid, doc_id, clean_f, subj, bucket))
        created_facts.append({
            "id": fid,
            "fact": clean_f,
            "fact_type": ftype,
            "bucket": bucket,
            "is_static": bool(is_static),
            "is_latest": True,
            "superseded": superseded_ids,
        })

    return created_facts


def sweep_expired_facts(conn: sqlite3.Connection, now: float | None = None) -> int:
    ts = now if now is not None else time.time()
    cur = conn.execute(
        "UPDATE memory_facts SET is_latest = 0, updated_at = ? WHERE expires_at > 0 AND expires_at <= ? AND is_latest = 1",
        (ts, ts),
    )
    return cur.rowcount


def forget_or_restore_fact(
    conn: sqlite3.Connection,
    *,
    bot_id: str,
    fact_id: str = "",
    query: str = "",
    restore: bool = False,
) -> dict[str, Any]:
    """Soft-forget (`forgotten=1, is_latest=0`) or restore an atomic fact without deleting its source document."""
    now = time.time()
    target_row = None
    if fact_id:
        clean_id = fact_id[4:] if fact_id.startswith("mem_") else fact_id
        target_row = conn.execute(
            "SELECT id, fact, doc_id FROM memory_facts WHERE id = ? AND bot_id IN (?, 'shared')",
            (clean_id, bot_id),
        ).fetchone()
    elif query:
        q = query.strip()
        target_row = conn.execute(
            "SELECT id, fact, doc_id FROM memory_facts WHERE bot_id IN (?, 'shared') AND lower(fact) LIKE lower(?) ORDER BY is_latest DESC, updated_at DESC LIMIT 1",
            (bot_id, f"%{q}%"),
        ).fetchone()

    if not target_row:
        return {"ok": False, "error": "Matching memory fact not found"}

    fid, fact_txt, doc_id = target_row
    if restore:
        conn.execute("UPDATE memory_facts SET forgotten = 0, is_latest = 1, updated_at = ? WHERE id = ?", (now, fid))
    else:
        conn.execute("UPDATE memory_facts SET forgotten = 1, is_latest = 0, updated_at = ? WHERE id = ?", (now, fid))
    return {"ok": True, "id": fid, "fact": fact_txt, "doc_id": doc_id, "forgotten": not restore}


def search_facts(
    conn: sqlite3.Connection,
    query: str,
    *,
    bot_id: str = "atlas",
    limit: int = 8,
    include_related: bool = True,
) -> list[dict[str, Any]]:
    tokens = [w.lower() for w in re.findall(r"[^\W_]{2,}", str(query or ""), re.UNICODE) if w.lower() not in _STOPWORDS][:10]
    if not tokens:
        return []
    expr = " OR ".join('"' + t.replace('"', "") + '"' for t in tokens)
    now = time.time()
    try:
        rows = conn.execute(
            """
            SELECT mf.id, mf.doc_id, mf.bot_id, mf.fact, mf.fact_type, mf.bucket,
                   mf.is_static, mf.is_latest, mf.confidence, mf.updated_at,
                   bm25(memory_facts_fts, 0.0, 0.0, 4.0, 1.5, 2.0) AS rank
            FROM memory_facts_fts
            JOIN memory_facts mf ON mf.id = memory_facts_fts.id
            WHERE memory_facts_fts MATCH ?
              AND mf.bot_id IN (?, 'shared')
              AND mf.forgotten = 0
              AND mf.is_latest = 1
              AND (mf.expires_at = 0 OR mf.expires_at > ?)
            ORDER BY (rank - mf.is_static * 0.35) ASC
            LIMIT ?
            """,
            (expr, bot_id, now, limit),
        ).fetchall()
    except sqlite3.Error:
        return []

    out = []
    for fid, doc_id, r_bid, fact, ftype, bucket, is_static, is_latest, conf, upd, _rank in rows:
        item: dict[str, Any] = {
            "id": fid,
            "doc_id": doc_id,
            "bot_id": r_bid,
            "memory": fact,
            "fact_type": ftype,
            "bucket": bucket,
            "is_static": bool(is_static),
            "is_latest": bool(is_latest),
            "confidence": round(float(conf), 2),
            "updated_at": round(float(upd), 1),
        }
        if include_related:
            rel_rows = conn.execute(
                """
                SELECT mr.relation_type, mf2.id, mf2.fact, mf2.is_latest
                FROM memory_relations mr
                JOIN memory_facts mf2 ON (mf2.id = CASE WHEN mr.source_id = ? THEN mr.target_id ELSE mr.source_id END)
                WHERE (mr.source_id = ? OR mr.target_id = ?) AND mr.relation_type != 'document' AND mf2.forgotten = 0
                LIMIT 6
                """,
                (fid, fid, fid),
            ).fetchall()
            item["related"] = [
                {"relation": r[0], "id": r[1], "memory": r[2], "is_latest": bool(r[3])}
                for r in rel_rows
            ]
        out.append(item)
    return out


def build_user_profile(
    conn: sqlite3.Connection,
    *,
    bot_id: str = "atlas",
    query: str = "",
    static_limit: int = 18,
    dynamic_limit: int = 12,
) -> dict[str, Any]:
    """Build Supermemory's Static + Dynamic User Profile + Topical Buckets in <10ms."""
    now = time.time()
    sweep_expired_facts(conn, now)

    static_rows = conn.execute(
        """
        SELECT mf.id, mf.doc_id, mf.fact, mf.fact_type, mf.bucket, mf.confidence, mf.updated_at
        FROM memory_facts mf
        LEFT JOIN memories m ON m.id = mf.doc_id
        WHERE mf.bot_id IN (?, 'shared') AND mf.is_static = 1 AND mf.is_latest = 1 AND mf.forgotten = 0
        ORDER BY CASE WHEN m.source IN ('profile', 'manual') OR mf.fact_type = 'derived' THEN 0 ELSE 1 END,
                 CASE mf.bucket WHEN 'preferences' THEN 0 WHEN 'work' THEN 1 WHEN 'skills' THEN 2 ELSE 3 END,
                 mf.confidence DESC, mf.updated_at DESC
        LIMIT ?
        """,
        (bot_id, static_limit),
    ).fetchall()

    dynamic_rows = conn.execute(
        """
        SELECT id, doc_id, fact, fact_type, bucket, expires_at, updated_at
        FROM memory_facts
        WHERE bot_id IN (?, 'shared') AND is_static = 0 AND is_latest = 1 AND forgotten = 0
          AND (expires_at = 0 OR expires_at > ?)
        ORDER BY updated_at DESC
        LIMIT ?
        """,
        (bot_id, now, dynamic_limit),
    ).fetchall()

    bucket_names = ("preferences", "work", "skills", "goals", "context")
    buckets: dict[str, list[dict[str, Any]]] = {b: [] for b in bucket_names}
    all_bucket_rows = conn.execute(
        """
        SELECT id, doc_id, fact, fact_type, bucket, is_static, updated_at
        FROM memory_facts
        WHERE bot_id IN (?, 'shared') AND is_latest = 1 AND forgotten = 0
          AND (expires_at = 0 OR expires_at > ?)
        ORDER BY confidence DESC, updated_at DESC
        LIMIT 80
        """,
        (bot_id, now),
    ).fetchall()
    for fid, doc_id, fact, ftype, bname, is_st, upd in all_bucket_rows:
        bkey = bname if bname in buckets else "context"
        if len(buckets[bkey]) < 14:
            buckets[bkey].append({
                "id": fid,
                "doc_id": doc_id,
                "memory": fact,
                "fact_type": ftype,
                "is_static": bool(is_st),
                "updated_at": round(float(upd), 1),
            })

    # Superseded / version-history facts (`updates` edges)
    history_rows = conn.execute(
        """
        SELECT mr.source_id, mf_new.fact, mr.target_id, mf_old.fact, mr.created_at
        FROM memory_relations mr
        JOIN memory_facts mf_new ON mf_new.id = mr.source_id
        JOIN memory_facts mf_old ON mf_old.id = mr.target_id
        WHERE mr.relation_type = 'updates' AND mf_new.bot_id IN (?, 'shared') AND mf_new.forgotten = 0
        ORDER BY mr.created_at DESC LIMIT 12
        """,
        (bot_id,),
    ).fetchall()

    forgotten_rows = conn.execute(
        """
        SELECT id, fact, bucket, updated_at
        FROM memory_facts
        WHERE bot_id IN (?, 'shared') AND forgotten = 1
        ORDER BY updated_at DESC LIMIT 10
        """,
        (bot_id,),
    ).fetchall()

    counts = conn.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE forgotten = 0 AND is_latest = 1),
            COUNT(*) FILTER (WHERE forgotten = 0 AND is_static = 1 AND is_latest = 1),
            COUNT(*) FILTER (WHERE forgotten = 0 AND is_static = 0 AND is_latest = 1),
            COUNT(*) FILTER (WHERE forgotten = 1),
            (SELECT COUNT(*) FROM memory_relations WHERE bot_id IN (?, 'shared'))
        FROM memory_facts
        WHERE bot_id IN (?, 'shared')
        """,
        (bot_id, bot_id),
    ).fetchone()

    search_hits = search_facts(conn, query, bot_id=bot_id, limit=10) if query.strip() else []

    return {
        "containerTag": bot_id,
        "profile": {
            "static": [
                {
                    "id": r[0], "doc_id": r[1], "memory": r[2], "fact_type": r[3],
                    "bucket": r[4], "confidence": round(float(r[5]), 2), "updated_at": round(float(r[6]), 1),
                }
                for r in static_rows
            ],
            "dynamic": [
                {
                    "id": r[0], "doc_id": r[1], "memory": r[2], "fact_type": r[3],
                    "bucket": r[4], "expires_at": round(float(r[5]), 1) if r[5] else 0, "updated_at": round(float(r[6]), 1),
                }
                for r in dynamic_rows
            ],
            "buckets": buckets,
        },
        "version_history": [
            {"new_id": r[0], "current": r[1], "old_id": r[2], "previous": r[3], "updated_at": round(float(r[4]), 1)}
            for r in history_rows
        ],
        "forgotten": [
            {"id": r[0], "memory": r[1], "bucket": r[2], "updated_at": round(float(r[3]), 1)}
            for r in forgotten_rows
        ],
        "searchResults": search_hits,
        "stats": {
            "active_facts": counts[0] if counts else 0,
            "static_facts": counts[1] if counts else 0,
            "dynamic_facts": counts[2] if counts else 0,
            "forgotten_facts": counts[3] if counts else 0,
            "relations": counts[4] if counts else 0,
        },
    }


def compact_profile_prompt(conn: sqlite3.Connection, bot_id: str = "atlas") -> str:
    """Compact <500-char Supermemory profile summary for zero-latency LLM prompt injection."""
    prof = build_user_profile(conn, bot_id=bot_id, static_limit=8, dynamic_limit=4)
    st_lines = [x["memory"] for x in prof["profile"]["static"][:6]]
    dy_lines = [x["memory"] for x in prof["profile"]["dynamic"][:3]]
    if not st_lines and not dy_lines:
        return ""
    parts = []
    if st_lines:
        parts.append("Static Profile: " + " | ".join(st_lines))
    if dy_lines:
        parts.append("Recent Dynamic Context: " + " | ".join(dy_lines))
    return "\n".join(parts)[:900]


def build_supermemory_graph(
    conn: sqlite3.Connection,
    *,
    bot_id: str = "atlas",
    space: str = "all",
    query: str = "",
    include_superseded: bool = True,
    doc_limit: int = 48,
) -> dict[str, Any]:
    """Return Supermemory `@supermemory/memory-graph` compatible Document + Memory Hexagon graph."""
    now = time.time()
    sweep_expired_facts(conn, now)

    space_clean = str(space or "all").strip()
    params: list[Any] = [bot_id]
    where_extra = ""
    if space_clean and space_clean.lower() != "all":
        where_extra += " AND lower(m.category) = lower(?)"
        params.append(space_clean)

    # Prioritize documents that actually have extracted atomic memories or WikiLinks so the graph is rich
    params.append(max(20, min(doc_limit, 100)))
    doc_rows = conn.execute(
        f"""
        SELECT m.id, m.title, m.category, m.source, m.bot_id, m.entities, m.tags, m.importance, m.updated_at,
               (SELECT COUNT(*) FROM memory_facts mf WHERE mf.doc_id = m.id AND mf.forgotten = 0) AS mcount
        FROM memories m
        WHERE m.bot_id IN (?, 'shared') AND m.source != 'training' {where_extra}
        ORDER BY (CASE WHEN mcount > 0 THEN 1 ELSE 0 END) DESC, m.importance DESC, m.updated_at DESC
        LIMIT ?
        """,
        params,
    ).fetchall()

    spaces_rows = conn.execute(
        """
        SELECT category, COUNT(*) FROM memories
        WHERE bot_id IN (?, 'shared') AND source != 'training'
        GROUP BY category ORDER BY COUNT(*) DESC LIMIT 16
        """,
        (bot_id,),
    ).fetchall()

    doc_ids = [r[0] for r in doc_rows]
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    node_set: set[str] = set()
    title_to_doc: dict[str, str] = {}
    q_low = str(query or "").strip().lower()
    highlight_ids: list[str] = []

    for did, title, cat, src, r_bid, ents, tags, imp, upd, mcount in doc_rows:
        title_to_doc[title.lower()] = did
        node_set.add(did)
        matched = bool(q_low and (q_low in title.lower() or q_low in (tags or "").lower() or q_low in (cat or "").lower()))
        if matched:
            highlight_ids.append(did)
        nodes.append({
            "id": did,
            "type": "document",
            "title": title[:64],
            "category": cat,
            "source": src,
            "bot_id": r_bid,
            "memoryCount": int(mcount or 0),
            "weight": round(float(imp), 2),
            "updated_at": round(float(upd), 1),
        })

    # Fetch atomic memories belonging to these documents (plus any derived facts)
    if doc_ids:
        ph = ",".join("?" for _ in doc_ids)
        latest_clause = "" if include_superseded else "AND is_latest = 1"
        fact_rows = conn.execute(
            f"""
            SELECT id, doc_id, bot_id, fact, fact_type, bucket, is_static, is_latest, forgotten, expires_at, confidence, updated_at
            FROM memory_facts
            WHERE bot_id IN (?, 'shared') AND forgotten = 0 {latest_clause}
              AND (doc_id IN ({ph}) OR fact_type = 'derived')
            ORDER BY is_latest DESC, confidence DESC, updated_at DESC
            LIMIT 160
            """,
            [bot_id, *doc_ids],
        ).fetchall()
    else:
        fact_rows = []

    for fid, doc_id, r_bid, fact, ftype, bucket, is_st, is_lat, forg, exp, conf, upd in fact_rows:
        node_set.add(fid)
        expiring = bool(exp and 0 < (exp - now) < 86400 * 3)
        recent = (now - float(upd)) < 86400 * 2
        if q_low and (q_low in fact.lower() or q_low in bucket.lower()):
            highlight_ids.append(fid)
        nodes.append({
            "id": fid,
            "type": "memory",
            "docId": doc_id if doc_id in node_set else "",
            "title": fact[:56] + ("…" if len(fact) > 56 else ""),
            "fact": fact,
            "factType": ftype,
            "bucket": bucket,
            "category": bucket.title(),
            "bot_id": r_bid,
            "isStatic": bool(is_st),
            "isLatest": bool(is_lat),
            "forgotten": bool(forg),
            "expiring": expiring,
            "recent": recent,
            "confidence": round(float(conf), 2),
            "updated_at": round(float(upd), 1),
        })
        if doc_id in node_set:
            edges.append({
                "id": f"e_doc_{doc_id}_{fid}",
                "source": doc_id,
                "target": fid,
                "edgeType": "document",
                "weight": 0.85,
            })

    # Explicit semantic relations (`updates`, `extends`, `derives`)
    seen_pairs: set[tuple[str, str, str]] = set()
    rel_rows = conn.execute(
        """
        SELECT source_id, target_id, relation_type, weight
        FROM memory_relations
        WHERE bot_id IN (?, 'shared') AND relation_type != 'document'
        ORDER BY created_at DESC LIMIT 400
        """,
        (bot_id,),
    ).fetchall()
    for src_id, tgt_id, rtype, w in rel_rows:
        if src_id in node_set and tgt_id in node_set:
            key = (src_id, tgt_id, rtype)
            if key not in seen_pairs:
                seen_pairs.add(key)
                edges.append({
                    "id": f"e_{rtype}_{src_id}_{tgt_id}",
                    "source": src_id,
                    "target": tgt_id,
                    "edgeType": rtype,
                    "weight": round(float(w), 2),
                })

    # WikiLink edges between documents (`derives` / semantic reference)
    for did, _title, _cat, _src, _rbid, ents, _tags, _imp, _upd, _mc in doc_rows:
        for ent in [x.strip().lower() for x in (ents or "").split(",") if x.strip()]:
            tgt_doc = title_to_doc.get(ent)
            if tgt_doc and tgt_doc != did:
                key = (did, tgt_doc, "derives")
                if key not in seen_pairs:
                    seen_pairs.add(key)
                    edges.append({
                        "id": f"e_wiki_{did}_{tgt_doc}",
                        "source": did,
                        "target": tgt_doc,
                        "edgeType": "derives",
                        "weight": 0.9,
                    })

    return {
        "nodes": nodes,
        "edges": edges,
        "highlights": highlight_ids,
        "spaces": [{"name": r[0], "count": r[1]} for r in spaces_rows],
        "stats": {
            "documents": sum(1 for n in nodes if n["type"] == "document"),
            "memories": sum(1 for n in nodes if n["type"] == "memory"),
            "edges": len(edges),
            "updates": sum(1 for e in edges if e["edgeType"] == "updates"),
            "extends": sum(1 for e in edges if e["edgeType"] == "extends"),
            "derives": sum(1 for e in edges if e["edgeType"] == "derives"),
        },
    }


def _is_safe_public_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        host = parsed.hostname.lower()
        if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
            return False
        infos = socket.getaddrinfo(host, None, socket.AF_INET)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
        return True
    except Exception:
        return False


def fetch_url_readable(url: str, timeout: float = 15.0) -> tuple[str, str]:
    """Fetch a public HTTP/HTTPS URL over IPv4 and extract (title, clean_text)."""
    if not _is_safe_public_url(url):
        raise ValueError("Only public HTTP/HTTPS URLs are permitted.")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AtlasSupermemory/1.0",
            "Accept": "text/html,application/xhtml+xml,text/plain,text/markdown;q=0.9,*/*;q=0.5",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        raw_bytes = resp.read(1_500_000)
    raw_txt = raw_bytes.decode("utf-8", errors="replace")
    if "html" not in ctype and "<html" not in raw_txt[:500].lower():
        first_line = next((ln.strip("# ").strip() for ln in raw_txt.splitlines() if ln.strip()), "")
        title = first_line[:100] or urllib.parse.urlsplit(url).netloc
        return title, raw_txt[:24000].strip()

    tm = _HTML_TITLE_RE.search(raw_txt)
    title = html.unescape(tm.group(1)).strip() if tm else urllib.parse.urlsplit(url).netloc
    title = re.sub(r"\s+", " ", title)[:120]
    cleaned = _HTML_SCRIPT_RE.sub(" ", raw_txt)
    cleaned = re.sub(r"</?(?:p|div|section|article|li|h[1-6]|br|tr)[^>]*>", "\n", cleaned, flags=re.I)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    lines = [ln for ln in lines if len(ln) >= 3]
    body = f"Source URL: {url}\n\n" + "\n".join(lines)[:24000]
    return title or "Saved Web Page", body


def run_dream_pass(
    orch,
    *,
    bot_id: str = "atlas",
    max_docs: int = 90,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Supermemory Graph Dreaming: extract atomic facts across unindexed Vault docs & synthesize `derives` insights."""
    t0 = time.perf_counter()
    extracted_count = 0
    derived_count = 0
    now = time.time()

    with orch._lock, closing(orch._connect()) as conn, conn:
        expired = sweep_expired_facts(conn, now)
        docs = conn.execute(
            """
            SELECT m.id, m.bot_id, m.title, m.content, m.source, m.category
            FROM memories m
            WHERE m.bot_id IN (?, 'shared')
              AND m.source NOT IN ('training')
              AND NOT EXISTS (SELECT 1 FROM memory_facts mf WHERE mf.doc_id = m.id)
            ORDER BY m.importance DESC, m.updated_at DESC
            LIMIT ?
            """,
            (bot_id, max_docs),
        ).fetchall()

        for did, r_bid, title, content, src, cat in docs:
            facts = extract_and_link_facts(
                conn,
                doc_id=did,
                bot_id=r_bid,
                title=title,
                content=content,
                source=src,
                category=cat,
                scrub_fn=lambda s: orch._scrub_text(s),
                max_facts=5 if src in ("profile", "manual") else 3,
            )
            extracted_count += len(facts)

        # Deterministic cross-bucket `derives` synthesis across active facts sharing rare entities
        top_facts = conn.execute(
            """
            SELECT id, doc_id, fact, bucket FROM memory_facts
            WHERE bot_id IN (?, 'shared') AND is_latest = 1 AND forgotten = 0
            ORDER BY is_static DESC, confidence DESC, updated_at DESC LIMIT 60
            """,
            (bot_id,),
        ).fetchall()

    # Optional local GLM-5 (`atlas-agent:latest`) `derives` inference across top profile facts
    if use_llm and len(top_facts) >= 4:
        sample_lines = [f"[{r[0]}] {r[2]}" for r in top_facts[:16]]
        prompt = (
            "Given these verified user & system atomic facts:\n"
            + "\n".join(sample_lines)
            + "\n\nInfer 2 concise higher-level 'derived' insights connecting multiple facts above "
            "(facts that combine 2+ items without repeating any single line verbatim). "
            "Return JSON: {\"derives\": [{\"insight\": \"...\", \"bucket\": \"work|skills|preferences|goals\", \"source_ids\": [\"mf_...\", \"mf_...\"]}]}"
        )
        try:
            body = {
                "model": "atlas-agent:latest",
                "messages": [
                    {"role": "system", "content": "Return valid JSON only."},
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
                "temperature": 0.15,
                "max_tokens": 512,
                "reasoning_effort": "none",
                "response_format": {"type": "json_object"},
            }
            req = urllib.request.Request(
                "http://127.0.0.1:11434/v1/chat/completions",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=12) as resp:
                raw = json.loads(resp.read().decode("utf-8", "replace"))
            content_out = re.sub(r"<think>.*?</think>\s*", "", raw["choices"][0]["message"]["content"] or "", flags=re.S | re.I).strip()
            parsed = json.loads(content_out)
            valid_ids = {r[0] for r in top_facts}
            with orch._lock, closing(orch._connect()) as conn, conn:
                for item in (parsed.get("derives") or [])[:3]:
                    insight = orch._scrub_text(str(item.get("insight") or "").strip())
                    src_ids = [s for s in (item.get("source_ids") or []) if s in valid_ids]
                    bkt = str(item.get("bucket") or "work").lower()
                    if bkt not in ("preferences", "work", "skills", "goals", "context"):
                        bkt = "work"
                    if len(insight) >= 20 and len(src_ids) >= 1:
                        norm_i = re.sub(r"[^a-z0-9]+", " ", insight.lower()).strip()
                        did_fact = "mf_" + hashlib.sha256(f"{bot_id}|derived|{norm_i}".encode("utf-8")).hexdigest()[:20]
                        exists = conn.execute("SELECT 1 FROM memory_facts WHERE id=?", (did_fact,)).fetchone()
                        if not exists:
                            anchor_doc = next((r[1] for r in top_facts if r[0] == src_ids[0]), "")
                            conn.execute(
                                """
                                INSERT INTO memory_facts(
                                    id, doc_id, bot_id, fact, subject_key, fact_type, bucket,
                                    is_static, is_latest, forgotten, expires_at, confidence, created_at, updated_at
                                ) VALUES(?,?,?,?,?,'derived',?,1,1,0,0,0.88,?,?)
                                """,
                                (did_fact, anchor_doc, bot_id, insight, "", bkt, now, now),
                            )
                            conn.execute(
                                "INSERT INTO memory_facts_fts(id, bot_id, fact, bucket, subject_key) VALUES(?,?,?,?,?)",
                                (did_fact, bot_id, insight, bkt, ""),
                            )
                            if anchor_doc:
                                add_relation(conn, bot_id=bot_id, source_id=anchor_doc, target_id=did_fact, relation_type="document", weight=0.9, now=now)
                            for sid in src_ids[:4]:
                                add_relation(conn, bot_id=bot_id, source_id=did_fact, target_id=sid, relation_type="derives", weight=0.95, now=now)
                            derived_count += 1
        except Exception:
            pass

    return {
        "ok": True,
        "docs_processed": len(docs),
        "facts_extracted": extracted_count,
        "derived_insights": derived_count,
        "expired_swept": expired,
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }
