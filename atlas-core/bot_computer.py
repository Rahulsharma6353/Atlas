"""Per-bot isolated virtual computer: embedded browser session, Playwright fallback, and private files."""
from __future__ import annotations

import base64
import concurrent.futures
import json
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

BOT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,40}$")
SAFE_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,119}$")
MAX_FILE_BYTES = 512 * 1024
MAX_HISTORY = 60
MAX_ACTIVITY = 80
MAX_PAGE_TEXT = 12000

DEFAULT_BOOKMARKS = [
    {"title": "Google", "url": "https://www.google.com"},
    {"title": "YouTube", "url": "https://www.youtube.com"},
    {"title": "GitHub", "url": "https://github.com"},
    {"title": "X / Grok", "url": "https://x.com"},
    {"title": "Gmail", "url": "https://mail.google.com"},
    {"title": "Wikipedia", "url": "https://en.wikipedia.org"},
]

SITE_ALIASES = {
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "yt": "https://www.youtube.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "x": "https://x.com",
    "twitter": "https://x.com",
    "grok": "https://grok.com",
    "chatgpt": "https://chatgpt.com",
    "reddit": "https://www.reddit.com",
    "wikipedia": "https://en.wikipedia.org",
    "wiki": "https://en.wikipedia.org",
    "notion": "https://www.notion.so",
    "figma": "https://www.figma.com",
    "canva": "https://www.canva.com",
    "linkedin": "https://www.linkedin.com",
    "whatsapp": "https://web.whatsapp.com",
    "calendar": "https://calendar.google.com",
    "drive": "https://drive.google.com",
    "docs": "https://docs.google.com",
    "news": "https://news.google.com",
    "hackernews": "https://news.ycombinator.com",
    "hn": "https://news.ycombinator.com",
    "browser": "https://www.google.com",
    "a browser": "https://www.google.com",
    "the browser": "https://www.google.com",
    "your browser": "https://www.google.com",
}


def validate_bot_id(bot_id: str) -> str:
    bid = str(bot_id or "").strip().lower()
    if not BOT_ID_RE.fullmatch(bid):
        raise ValueError("Invalid bot id")
    return bid


def normalize_url(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return "https://www.google.com"
    low = text.lower()
    if low in SITE_ALIASES:
        return SITE_ALIASES[low]
    if re.match(r"^https?://", text, re.I):
        parsed = urllib.parse.urlparse(text)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError("Only http:// and https:// URLs are allowed in bot browsers")
        return text
    if " " not in text and "." in text and not text.startswith("."):
        return "https://" + text
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(text)


def validate_filename(name: str) -> str:
    raw = str(name or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw or not SAFE_FILE_RE.fullmatch(raw):
        raise ValueError("Filename must be simple (letters, numbers, spaces, dots, hyphens, underscores)")
    return raw


NEW_TAB_RE = re.compile(
    r"\b(?:in\s+(?:a\s+)?new\s+tab|open\s+(?:in\s+)?(?:a\s+)?new\s+tab|into\s+(?:a\s+)?new\s+tab|new\s+tab|naye\s+tab\s+mein|new\s+tab\s+mein)\b",
    re.I,
)

CONNECT_APP_ALIASES: dict[str, tuple[str, str]] = {
    "gmail": ("gmail", "Gmail"),
    "google mail": ("gmail", "Gmail"),
    "google calendar": ("calendar", "Google Calendar"),
    "calendar": ("calendar", "Google Calendar"),
    "google drive": ("drive", "Google Drive"),
    "drive": ("drive", "Google Drive"),
    "google docs": ("docs", "Google Docs"),
    "docs": ("docs", "Google Docs"),
    "google slides": ("slides", "Google Slides"),
    "slides": ("slides", "Google Slides"),
    "github": ("github", "GitHub"),
    "notion": ("notion", "Notion"),
    "slack": ("slack", "Slack"),
    "discord": ("discord", "Discord"),
    "linkedin": ("linkedin", "LinkedIn"),
    "whatsapp": ("whatsapp", "WhatsApp"),
    "whatsapp web": ("whatsapp", "WhatsApp"),
    "telegram": ("telegram", "Telegram"),
    "trello": ("trello", "Trello"),
    "canva": ("canva", "Canva"),
    "figma": ("figma", "Figma"),
    "x": ("x", "X"),
    "twitter": ("x", "X"),
    "instagram": ("instagram", "Instagram"),
}

_DESKTOP_ONLY_APPS = frozenset({
    "notepad", "calculator", "calc", "explorer", "file explorer", "downloads",
    "downloads folder", "documents", "cmd", "terminal", "paint", "mspaint",
    "taskmgr", "task manager", "obsidian", "code", "vscode", "settings",
})


def wants_new_tab(text: str) -> bool:
    """Return True only when the user explicitly requested opening/searching in a new tab."""
    return bool(NEW_TAB_RE.search(str(text or "")))


def strip_new_tab_phrase(text: str) -> str:
    """Strip explicit 'in (a) new tab' modifiers while preserving the core command."""
    s = str(text or "").strip()
    s = re.sub(
        r"^(?:please\s+)?(?:in\s+(?:a\s+)?new\s+tab|naye\s+tab\s+mein|new\s+tab\s+mein)[\s,:-]*",
        "",
        s,
        flags=re.I,
    )
    s = re.sub(
        r"[\s,]+(?:in\s+(?:a\s+)?new\s+tab|into\s+(?:a\s+)?new\s+tab|on\s+(?:a\s+)?new\s+tab|naye\s+tab\s+mein|new\s+tab\s+mein)\s*([.!?]*)$",
        r"\1",
        s,
        flags=re.I,
    )
    return s.strip()


def site_key_from_url(url: str) -> str:
    """Canonical site identifier so existing tabs (e.g. youtube.com vs m.youtube.com) match reliably."""
    try:
        host = (urllib.parse.urlparse(str(url or "")).hostname or "").lower()
    except Exception:
        host = ""
    if not host:
        return ""
    for prefix in ("www.", "m.", "mobile.", "music."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    google_sub_map = {
        "mail.google.com": "gmail",
        "drive.google.com": "drive",
        "docs.google.com": "docs",
        "calendar.google.com": "calendar",
        "maps.google.com": "maps",
    }
    if host in google_sub_map:
        return google_sub_map[host]
    if host in ("youtube.com", "youtu.be"):
        return "youtube"
    if host == "github.com":
        return "github"
    if host.endswith("wikipedia.org"):
        return "wikipedia"
    if host.endswith("reddit.com"):
        return "reddit"
    if host.endswith("linkedin.com"):
        return "linkedin"
    if host in ("x.com", "twitter.com"):
        return "x"
    if host.startswith("amazon.") or ".amazon." in host:
        return "amazon"
    if host.endswith("notion.so") or host.endswith("notion.site"):
        return "notion"
    if host.endswith("canva.com"):
        return "canva"
    if host.endswith("figma.com"):
        return "figma"
    if host.endswith("slack.com"):
        return "slack"
    if host.endswith("discord.com"):
        return "discord"
    if host.endswith("whatsapp.com"):
        return "whatsapp"
    if host.endswith("telegram.org"):
        return "telegram"
    if host.endswith("trello.com"):
        return "trello"
    if host.endswith("instagram.com"):
        return "instagram"
    if host.startswith("google.") or host.endswith(".google.com") or host == "google.com":
        return "google"
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def build_site_search_url(site: str, query: str) -> str:
    """Build a direct search URL on the specified site so in-place navigation searches within that site."""
    q = str(query or "").strip()
    sk = str(site or "google").strip().lower()
    sk = {"yt": "youtube", "wiki": "wikipedia", "twitter": "x", "google drive": "drive", "google mail": "gmail"}.get(sk, sk)
    if sk == "youtube":
        return "https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": q})
    if sk == "github":
        return "https://github.com/search?" + urllib.parse.urlencode({"q": q})
    if sk == "wikipedia":
        return "https://en.wikipedia.org/w/index.php?" + urllib.parse.urlencode({"search": q})
    if sk == "reddit":
        return "https://www.reddit.com/search/?" + urllib.parse.urlencode({"q": q})
    if sk == "linkedin":
        return "https://www.linkedin.com/search/results/all/?" + urllib.parse.urlencode({"keywords": q})
    if sk == "x":
        return "https://x.com/search?" + urllib.parse.urlencode({"q": q})
    if sk == "amazon":
        return "https://www.amazon.in/s?" + urllib.parse.urlencode({"k": q})
    if sk == "gmail":
        return "https://mail.google.com/mail/u/0/#search/" + urllib.parse.quote(q)
    if sk == "drive":
        return "https://drive.google.com/drive/search?" + urllib.parse.urlencode({"q": q})
    if sk == "canva":
        return "https://www.canva.com/templates/?" + urllib.parse.urlencode({"query": q})
    return "https://www.google.com/search?" + urllib.parse.urlencode({"q": q})


_SEARCHABLE_SITES_PAT = r"(?:youtube|yt|google|github|wikipedia|wiki|reddit|linkedin|twitter|x|amazon|gmail|google\s+drive|drive|canva)"

_YT_SEARCH_CACHE: dict[str, tuple[float, list[dict[str, str]]]] = {}
_YT_CACHE_LOCK = threading.Lock()


def normalize_spoken_command(text: str) -> str:
    """Normalize Whisper STT pause-commas and polite wrappers without altering search queries."""
    s = str(text or "").strip()
    s = re.sub(r"^(?:(?:hey|hi|hello|ok|okay|yo)\s+)?atlas[\s,.:;!?-]*", "", s, flags=re.I)
    s = re.sub(
        r"^(?:please\s+|kindly\s+)*(?:(?:can|could|would|will)\s+you(?:\s+(?:please|kindly|just))?[\s,:-]+)(?!(?:tell|explain|describe|define)\b)",
        "",
        s,
        flags=re.I,
    )
    s = re.sub(r"^(?:please|kindly)[\s,:-]+", "", s, flags=re.I).strip()
    s = re.sub(
        r"^(open|launch|start|visit|go\s+to|browse(?:\s+to)?|play|search(?:\s+for)?|look\s+up|find|click|tap|select|choose)\s*[,;:-]+\s*",
        r"\1 ",
        s,
        flags=re.I,
    )
    return s.strip(" ,.;:!?")


def resolve_youtube_results(query: str, limit: int = 5, timeout: float = 4.0) -> list[dict[str, str]]:
    """Resolve top organic YouTube videos ({video_id, title, url}) directly without requiring an API key."""
    q = str(query or "").strip()
    if not q:
        return []
    cache_key = q.casefold()
    now = time.time()
    with _YT_CACHE_LOCK:
        cached = _YT_SEARCH_CACHE.get(cache_key)
        if cached and (now - cached[0]) < 600 and cached[1]:
            return list(cached[1][:limit])

    url = "https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": q})
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    items: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            html = resp.read().decode("utf-8", "ignore")
        m = re.search(r"var\s+ytInitialData\s*=\s*(\{.+?\});</script>", html)
        if m:
            data = json.loads(m.group(1))

            def _walk(node: Any) -> None:
                if len(items) >= max(limit, 5):
                    return
                if isinstance(node, dict):
                    vr = node.get("videoRenderer")
                    if isinstance(vr, dict):
                        vid = str(vr.get("videoId") or "").strip()
                        runs = (vr.get("title") or {}).get("runs") or []
                        title = "".join(str(r.get("text") or "") for r in runs if isinstance(r, dict)).strip()
                        if not title:
                            title = str((vr.get("title") or {}).get("simpleText") or "").strip()
                        if vid and len(vid) == 11 and vid not in seen_ids:
                            seen_ids.add(vid)
                            items.append({
                                "video_id": vid,
                                "title": title or q,
                                "url": f"https://www.youtube.com/watch?v={vid}",
                            })
                    for v in node.values():
                        if len(items) >= max(limit, 5):
                            break
                        _walk(v)
                elif isinstance(node, list):
                    for elem in node:
                        if len(items) >= max(limit, 5):
                            break
                        _walk(elem)

            _walk(data)

        if not items:
            for vid, raw_title in re.findall(
                r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})".*?"title":\{"runs":\[\{"text":"((?:\\.|[^"\\])+)"',
                html,
            ):
                if vid not in seen_ids:
                    seen_ids.add(vid)
                    try:
                        clean_title = json.loads(f'"{raw_title}"')
                    except Exception:
                        clean_title = raw_title
                    items.append({
                        "video_id": vid,
                        "title": clean_title or q,
                        "url": f"https://www.youtube.com/watch?v={vid}",
                    })
                    if len(items) >= max(limit, 5):
                        break
    except Exception:
        return []

    if items:
        with _YT_CACHE_LOCK:
            _YT_SEARCH_CACHE[cache_key] = (now, items)
    return items[:limit]


_ORDINAL_WORDS = {
    "first": 1, "1st": 1, "one": 1, "1": 1, "#1": 1, "top": 1,
    "second": 2, "2nd": 2, "two": 2, "2": 2, "#2": 2,
    "third": 3, "3rd": 3, "three": 3, "3": 3, "#3": 3,
    "fourth": 4, "4th": 4, "four": 4, "4": 4, "#4": 4,
    "fifth": 5, "5th": 5, "five": 5, "5": 5, "#5": 5,
}


def parse_ordinal_result_intent(text: str) -> int | None:
    """Parse follow-up requests like 'Can you click one first result?' or 'can you click one first video?'.

    Returns 1-based index (1..5) or None.
    """
    cleaned = normalize_spoken_command(strip_new_tab_phrase(text))
    if not cleaned:
        return None
    # Match e.g. 'click one first result' ('one' = Whisper STT for 'on'), 'click on the 1st video', 'play first result'
    m = re.fullmatch(
        r"(?:click|double[\s-]?click|tap|open|select|choose|pick|play)"
        r"(?:\s+(?:on|one|at))?"
        r"(?:\s+(?:the|a|an))?"
        r"\s+(first|1st|top|second|2nd|third|3rd|fourth|4th|fifth|5th|one|#?[1-5])"
        r"(?:\s+(?:search|youtube|video))?"
        r"\s+(?:result|results|video|song|track|link|item|option)(?:\s+(?:there|here|on\s+(?:the\s+)?(?:page|screen|youtube)))?",
        cleaned,
        re.I,
    )
    if m:
        return _ORDINAL_WORDS.get(m.group(1).lower(), 1)

    m_rev = re.fullmatch(
        r"(?:click|tap|open|select|choose|play)(?:\s+(?:on|the))?\s+(?:result|video|link|item)\s+#?([1-5])",
        cleaned,
        re.I,
    )
    if m_rev:
        return int(m_rev.group(1))
    return None


def parse_youtube_play_intent(text: str, active_site: str = "") -> tuple[str, bool] | None:
    """Parse requests to directly PLAY a song/video on YouTube (returns (song_query, new_tab) or None)."""
    raw = str(text or "").strip()
    if not raw or parse_ordinal_result_intent(raw) is not None:
        return None
    new_tab = wants_new_tab(raw)
    cleaned = normalize_spoken_command(strip_new_tab_phrase(raw))
    if not cleaned:
        return None

    # Strip trailing clauses like "that you open(ed) on YouTube" / "which is open on YouTube" / "on YouTube"
    explicit_yt = False
    m_that_open = re.fullmatch(
        r"play\s+(.+?)\s+(?:that|which)\s+(?:you\s+|we\s+|i\s+|is\s+|are\s+)?(?:already\s+)?(?:open(?:ed)?|search(?:ed)?|showing)\s+(?:on|in|inside)\s+(?:youtube|yt|the\s+browser|chrome)",
        cleaned,
        re.I,
    )
    song = ""
    if m_that_open:
        song = m_that_open.group(1).strip(" \"'`,.;:!?")
        explicit_yt = True
    else:
        yt_patterns = (
            r"^(?:open\s+)?(?:youtube|yt)\s+and\s+play\s+(.+)$",
            r"^(?:in|on|inside)\s+(?:youtube|yt)[\s,:-]+(?:please\s+)?play\s+(.+)$",
            r"^play\s+(.+?)\s+(?:on|in|inside|from)\s+(?:youtube|yt)$",
            r"^(?:youtube|yt)\s+(?:pe|par|mein|me)\s+(.+?)\s+(?:chalao|baja\s*do|bajao|play\s+karo|laga\s*do)$",
        )
        for pat in yt_patterns:
            m_yt = re.match(pat, cleaned, re.I)
            if m_yt:
                song = m_yt.group(1).strip(" \"'`,.;:!?")
                explicit_yt = True
                break

    if not explicit_yt:
        # Bare "Play, Ordinary Music" / "play ordinary music" when YouTube is active OR query clearly names music/song
        m_bare = re.fullmatch(r"play\s+(.+)", cleaned, re.I)
        if m_bare:
            cand = m_bare.group(1).strip(" \"'`,.;:!?")
            cand_low = cand.lower()
            reserved = {
                "pause", "or pause", "media", "music", "that", "that music", "that song", "that video",
                "the music", "the song", "the video", "this", "this music", "this song", "this video",
                "it", "audio", "my favorite music", "my favourite music", "my favorite song", "my favourite song",
            }
            if (
                cand
                and cand_low not in reserved
                and not re.match(r"^(?:desktop\s+)?(?:macro|workflow|skill|recording)\b", cand_low)
                and (
                    active_site == "youtube"
                    or bool(re.search(r"\b(?:music|song|songs|lyrics|lofi|beats|playlist|official\s+video|track|audio|bhajan|gaana)\b", cand_low))
                )
            ):
                song = cand

    if not song:
        return None
    if song.lower() in ("my favorite music", "my favourite music", "my favorite song", "my favourite song"):
        return None
    return song, new_tab


_MEDIA_FILLER_LEAD_RE = re.compile(
    r"^(?:(?:ok(?:ay)?|then|so|now|and|alright|fine|yes|yeah|haan|acha|accha)[\s,.]+)+",
    re.I,
)
_MEDIA_TAIL_RE = re.compile(
    r"(?:\s+(?:on|in|inside|from|using|at)\s+(?:that|it|this|there|here|"
    r"(?:your|the|my|this|that|live|bot(?:'s)?)\s+(?:live\s+|built[\s-]?in\s+)?(?:browser|broswer|computer|tab|page|site)|"
    r"youtube|yt))+\s*$|\s+(?:there|here)\s*$",
    re.I,
)
_MEDIA_PRONOUN_RE = re.compile(
    r"\b(?:her|his|their|that\s+(?:artist|singer|band)(?:'s)?|this\s+(?:artist|singer|band)(?:'s)?)\b",
    re.I,
)
_PLAY_IT_RE = re.compile(
    r"(?:(?:open|go)\s+(?:it\s+|that\s+)?(?:in\s+(?:your|the|my)\s+\w+\s+)?and\s+)?"
    r"play\s+(?:it|that|this|that\s+one|this\s+one|(?:that|this|the)\s+(?:music|song|video|track))"
    r"(?:\s+(?:now|please|again|for\s+me))?",
    re.I,
)


def strip_media_filler(text: str) -> str:
    """Drop conversational lead-ins like 'ok then', 'so', 'now' before a command."""
    return _MEDIA_FILLER_LEAD_RE.sub("", str(text or "").strip()).strip()


def clean_media_query(query: str, subject: str = "") -> str:
    """Clean a spoken media query: drop 'on that'/'in your browser' tails and resolve 'her/his/their' to the subject."""
    q = str(query or "").strip(" \"'`,.;:!?")
    for _ in range(3):
        nq = _MEDIA_TAIL_RE.sub("", q).strip(" ,.;:!?")
        if nq == q:
            break
        q = nq
    subj = str(subject or "").strip(" \"'`,.;:!?")
    if _MEDIA_PRONOUN_RE.search(q):
        whole = re.fullmatch(
            r"(?:her|his|their)\s+(?:latest\s+|new\s+|best\s+|top\s+|popular\s+|famous\s+)?(?:music|songs?|tracks?|videos?|album|hits)",
            q,
            re.I,
        )
        if subj and whole:
            q = f"{subj} songs"
        else:
            q = _MEDIA_PRONOUN_RE.sub(" ", q)
            q = re.sub(r"\s+(?:music|song|songs|track)\s*$", "", q.strip(), flags=re.I).strip()
            if subj and subj.casefold() not in q.casefold():
                q = f"{q} {subj}".strip()
    return re.sub(r"\s+", " ", q).strip(" ,.;:!?")


def parse_named_song_intent(text: str) -> str | None:
    """'music name - thinking of you' / 'the song is X' / 'it's called X' -> 'X'."""
    cleaned = strip_media_filler(normalize_spoken_command(text))
    m = re.fullmatch(
        r"(?:the\s+)?(?:music|song|track|video|gaana)(?:\s*(?:name|title|ka\s+naam))?\s*(?:is\s+|=|-|:|–|—)\s*(.+)",
        cleaned,
        re.I,
    ) or re.fullmatch(r"(?:it'?s|its|that'?s|that\s+is)\s+(?:called|named|titled)\s+(.+)", cleaned, re.I)
    if not m:
        return None
    name = m.group(1).strip(" \"'`,.;:!?")
    return name or None


def is_play_it_intent(text: str) -> bool:
    """'then play it', 'play that music', 'open in your browser and play that music'."""
    cleaned = strip_media_filler(normalize_spoken_command(text))
    cleaned = _MEDIA_TAIL_RE.sub("", cleaned).strip(" ,.;:!?")
    return bool(_PLAY_IT_RE.fullmatch(cleaned))


def parse_contextual_or_site_search(text: str, active_site: str = "") -> tuple[str, str, str, bool] | None:
    """Parse site-scoped ('in YouTube, search X') or contextual ('on this, search X') search intents.

    Returns (search_url, site_key, clean_query, new_tab) or None.
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    new_tab = wants_new_tab(raw)
    cleaned = strip_new_tab_phrase(raw)
    cleaned = re.sub(r"^(?:please\s+|kindly\s+|now\s+)+", "", cleaned, flags=re.I).strip(" ,.;:!?")
    cleaned = re.sub(r"^(search(?:\s+for)?|look\s+up|find)\s*[,;:-]+\s*", r"\1 ", cleaned, flags=re.I)
    if not cleaned:
        return None

    # Strip optional leading context clause like "YouTube is/are already open, ..."
    m_already = re.match(
        rf"^({_SEARCHABLE_SITES_PAT})\s+(?:is|are)\s+(?:already\s+)?open[\s,;:-]+(.+)$",
        cleaned,
        re.I,
    )
    explicit_leading_site = ""
    if m_already:
        explicit_leading_site = m_already.group(1).lower()
        cleaned = m_already.group(2).strip()

    # 1. Contextual "on this / in this / here" search (uses open tab's site or explicit_leading_site)
    ctx_patterns = (
        r"^(?:on|in|inside)\s+(?:this|the\s+open|the\s+current|current)(?:\s+(?:page|tab|site|website|section|window|browser))?[\s,:-]+(?:please\s+)?(?:search(?:\s+for)?|look\s+up|find|play)\s+(.+)$",
        r"^(?:search|look\s+up|find|play)\s+(?:on|in|inside)\s+(?:this|the\s+open|the\s+current)(?:\s+(?:page|tab|site|website|section|window|browser))?(?:\s+for)?[\s,:-]+(.+)$",
        r"^(?:search|look\s+up|find)\s+(?:for\s+)?(.+?)\s+(?:on|in|inside)\s+(?:this|the\s+open|the\s+current)(?:\s+(?:page|tab|site|website|section|window|browser))?$",
        r"^(?:search|look\s+up|find)\s+here(?:\s+for)?[\s,:-]+(.+)$",
        r"^(?:search|look\s+up|find)\s+(?:for\s+)?(.+?)\s+here$",
        r"^(?:ispe|is\s+par|yahin(?:\s+par|\s+pe)?)\s+(.+?)\s+(?:search\s+karo|dhundo|chalao|play\s+karo)$",
    )
    for pat in ctx_patterns:
        m_ctx = re.match(pat, cleaned, re.I)
        if m_ctx:
            q = strip_new_tab_phrase(m_ctx.group(1)).strip(" \"'`.!?")
            if q:
                sk = explicit_leading_site or active_site or "google"
                sk = {"yt": "youtube", "wiki": "wikipedia", "twitter": "x", "google drive": "drive"}.get(sk, sk)
                return build_site_search_url(sk, q), sk, q, new_tab

    if explicit_leading_site:
        m_rem = re.match(r"^(?:please\s+)?(?:search(?:\s+for)?|look\s+up|find|play)\s+(.+)$", cleaned, re.I)
        if m_rem:
            q = strip_new_tab_phrase(m_rem.group(1)).strip(" \"'`.!?")
            if q:
                sk = {"yt": "youtube", "wiki": "wikipedia", "twitter": "x", "google drive": "drive"}.get(explicit_leading_site, explicit_leading_site)
                return build_site_search_url(sk, q), sk, q, new_tab

    # 2. Named-site search / play ("in YouTube, search ordinary music", "on YouTube search X", "search X in YouTube")
    site_patterns = (
        rf"^(?:in|on|inside)\s+({_SEARCHABLE_SITES_PAT})[\s,:-]+(?:please\s+)?(?:search(?:\s+for)?|look\s+up|find|play)\s+(.+)$",
        rf"^(?:open\s+)?({_SEARCHABLE_SITES_PAT})\s+and\s+(?:search(?:\s+for)?|look\s+up|find|play)\s+(.+)$",
        rf"^search\s+({_SEARCHABLE_SITES_PAT})\s+for\s+(.+)$",
        rf"^({_SEARCHABLE_SITES_PAT})\s+(?:mein|me|pe|par)\s+(.+?)\s+(?:search\s+karo|dhundo|chalao|baja\s*do|play\s+karo)$",
    )
    for pat in site_patterns:
        m_s = re.match(pat, cleaned, re.I)
        if m_s:
            raw_site, raw_q = m_s.group(1).lower(), m_s.group(2)
            q = strip_new_tab_phrase(raw_q).strip(" \"'`.!?")
            if q:
                sk = {"yt": "youtube", "wiki": "wikipedia", "twitter": "x", "google drive": "drive"}.get(raw_site, raw_site)
                return build_site_search_url(sk, q), sk, q, new_tab

    m_post = re.match(
        rf"^(?:search(?:\s+for)?|look\s+up|find|play)\s+(.+?)\s+(?:in|on|inside)\s+({_SEARCHABLE_SITES_PAT})$",
        cleaned,
        re.I,
    )
    if m_post:
        raw_q, raw_site = m_post.group(1), m_post.group(2).lower()
        q = strip_new_tab_phrase(raw_q).strip(" \"'`.!?")
        if q and q.lower() not in ("my favorite music", "my favourite music", "my favorite song", "my favourite song"):
            sk = {"yt": "youtube", "wiki": "wikipedia", "twitter": "x", "google drive": "drive"}.get(raw_site, raw_site)
            return build_site_search_url(sk, q), sk, q, new_tab

    return None


def parse_connect_app_intent(text: str) -> tuple[str, str, bool] | None:
    """Parse spoken/typed app connection commands like 'connect Gmail' or 'sign in to GitHub'.

    Returns (app_id, app_title, new_tab) or None.
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    new_tab = wants_new_tab(raw)
    cleaned = strip_new_tab_phrase(raw)
    cleaned = re.sub(
        r"\s+(?:in|on|using|inside)\s+(?:this|the|my|your|open|live|built[\s-]?in)?\s*(?:browser|computer|tab|window)\s*([.!?]*)$",
        r"\1",
        cleaned,
        flags=re.I,
    ).strip(" .!?")
    m = re.match(
        r"^(?:please\s+)?(?:connect(?:\s+to)?|sign\s+in\s+to|log\s*in\s+to|authenticate(?:\s+with)?|link(?:\s+my)?)\s+(?:my\s+)?(.+?)(?:\s+account|\s+app)?$",
        cleaned,
        re.I,
    )
    if not m:
        return None
    candidate = re.sub(r"\s+", " ", m.group(1).strip().lower())
    if candidate in CONNECT_APP_ALIASES:
        app_id, title = CONNECT_APP_ALIASES[candidate]
        return app_id, title, new_tab
    return None


class _PlaywrightSession:
    """Lazy per-bot persistent Chromium fallback pinned to a dedicated single-thread worker."""

    def __init__(self, profile_dir: Path):
        self.profile_dir = profile_dir
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="atlas-bot-pw")
        self._pw = None
        self._ctx = None
        self._page = None
        self._pages: dict[str, Any] = {}
        self.last_used = 0.0

    def _ensure(self):
        if self._page is not None and not self._page.is_closed():
            self.last_used = time.time()
            return self._page
        from playwright.sync_api import sync_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        if self._pw is None:
            self._pw = sync_playwright().start()
        if self._ctx is None:
            launch_kw = dict(
                headless=True,
                viewport={"width": 1280, "height": 800},
                ignore_https_errors=False,
            )
            try:
                self._ctx = self._pw.chromium.launch_persistent_context(str(self.profile_dir), channel="chrome", **launch_kw)
            except Exception:
                try:
                    self._ctx = self._pw.chromium.launch_persistent_context(str(self.profile_dir), **launch_kw)
                except Exception:
                    self._ctx = self._pw.chromium.launch_persistent_context(str(self.profile_dir), channel="msedge", **launch_kw)
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self.last_used = time.time()
        return self._page

    def _page_for_tab(self, tab_id: str | None, *, create_new: bool = False):
        base = self._ensure()
        if not tab_id:
            return base
        existing = self._pages.get(tab_id)
        if existing is not None and not existing.is_closed():
            self._page = existing
            return existing
        if create_new and self._pages and self._ctx is not None:
            np = self._ctx.new_page()
            self._pages[tab_id] = np
            self._page = np
            return np
        self._pages[tab_id] = base
        self._page = base
        return base

    def execute(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._executor.submit(self._execute_on_worker, action, payload).result(timeout=35)

    def _execute_on_worker(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        tab_id = str(payload.get("tab_id") or "").strip() or None
        is_new_tab = action == "new_tab" or bool(payload.get("new_tab"))
        if action == "close_tab" and tab_id and tab_id in self._pages:
            old_p = self._pages.pop(tab_id, None)
            try:
                if old_p is not None and not old_p.is_closed() and len(self._pages) >= 1:
                    old_p.close()
            except Exception:
                pass
            next_id = str(payload.get("active_tab_id") or "")
            page = self._page_for_tab(next_id or None, create_new=False)
        else:
            page = self._page_for_tab(tab_id, create_new=is_new_tab)

        if action in ("navigate", "open", "search", "new_tab"):
            raw_u = str(payload.get("url") or "").strip()
            url = (
                normalize_url(raw_u)
                if raw_u
                else "https://www.google.com/search?q=" + urllib.parse.quote_plus(str(payload.get("query") or ""))
            )
            page.goto(url, wait_until="domcontentloaded", timeout=25000)
        elif action == "back":
            page.go_back(wait_until="domcontentloaded", timeout=10000)
        elif action == "forward":
            page.go_forward(wait_until="domcontentloaded", timeout=10000)
        elif action == "reload":
            page.reload(wait_until="domcontentloaded", timeout=15000)
        elif action == "click":
            x, y = payload.get("x"), payload.get("y")
            selector = str(payload.get("selector") or "").strip()
            text = str(payload.get("text") or "").strip()
            if x is not None and y is not None:
                page.mouse.click(float(x), float(y))
            elif selector.startswith("nth_result:"):
                try:
                    n_idx = max(0, int(selector.split(":", 1)[1]) - 1)
                except ValueError:
                    n_idx = 0
                loc = page.locator("ytd-video-renderer a#video-title, a#video-title-link, #search a:has(h3), main a[href], article a[href]")
                count = loc.count()
                if count > 0:
                    loc.nth(min(n_idx, count - 1)).click(timeout=6000)
            elif selector:
                page.locator(selector).first.click(timeout=6000)
            elif text:
                page.get_by_text(text, exact=False).first.click(timeout=6000)
            page.wait_for_timeout(450)
        elif action == "type":
            text = str(payload.get("text") or "")
            selector = str(payload.get("selector") or "").strip()
            if selector:
                page.locator(selector).first.fill(text, timeout=6000)
            else:
                page.keyboard.type(text, delay=12)
            if payload.get("enter"):
                page.keyboard.press("Enter")
                page.wait_for_timeout(500)
        elif action == "scroll":
            dy = int(payload.get("delta_y", 520))
            page.mouse.wheel(0, dy)
            page.wait_for_timeout(200)
        elif action == "press":
            key = str(payload.get("key") or "Enter")
            page.keyboard.press(key)
            page.wait_for_timeout(250)

        title = ""
        try:
            title = page.title() or ""
        except Exception:
            pass
        text_excerpt = ""
        try:
            text_excerpt = (page.evaluate("() => (document.body && document.body.innerText) || ''") or "")[:MAX_PAGE_TEXT]
        except Exception:
            pass
        shot_b64 = ""
        try:
            raw = page.screenshot(type="jpeg", quality=72)
            shot_b64 = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
        except Exception:
            pass
        return {
            "url": page.url,
            "title": title[:300],
            "text_excerpt": text_excerpt,
            "screenshot": shot_b64,
        }

    def close(self):
        def _do_close():
            for obj in (self._ctx, self._pw):
                try:
                    if obj is not None:
                        obj.close() if hasattr(obj, "close") else obj.stop()
                except Exception:
                    pass
            self._pages.clear()
            self._page = None
            self._ctx = None
            self._pw = None
        try:
            self._executor.submit(_do_close).result(timeout=5)
        except Exception:
            pass
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass


class BotComputerManager:
    """Manages isolated virtual computers (browser sessions + files + logs) for every Atlas bot."""

    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "bot-computers"
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._pw_sessions: dict[str, _PlaywrightSession] = {}
        self._live_screenshots: dict[str, str] = {}
        self._webview_heartbeat: dict[str, float] = {}
        self._browser_open: dict[str, bool] = {}
        self._browser_open_ts: dict[str, float] = {}
        self._cmd_seq = 0

    def _bot_dir(self, bot_id: str) -> Path:
        bid = validate_bot_id(bot_id)
        d = self.root / bid
        (d / "files").mkdir(parents=True, exist_ok=True)
        return d

    def _state_path(self, bot_id: str) -> Path:
        return self._bot_dir(bot_id) / "state.json"

    def _default_state(self, bot_id: str) -> dict[str, Any]:
        return {
            "bot_id": bot_id,
            "partition": f"persist:bot-{bot_id}",
            "active_tab_id": "tab-1",
            "tabs": [{"id": "tab-1", "url": "https://www.google.com", "title": "Google"}],
            "current_url": "https://www.google.com",
            "current_title": "Google",
            "page_text": "",
            "bookmarks": list(DEFAULT_BOOKMARKS),
            "history": [],
            "activity": [],
            "pending_commands": [],
            "updated_at": time.time(),
        }

    def _load(self, bot_id: str) -> dict[str, Any]:
        bid = validate_bot_id(bot_id)
        sp = self._state_path(bid)
        if not sp.exists():
            st = self._default_state(bid)
            self._save(bid, st)
            return st
        try:
            data = json.loads(sp.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("corrupt")
        except Exception:
            data = self._default_state(bid)
        base = self._default_state(bid)
        for k, v in base.items():
            data.setdefault(k, v)
        if not isinstance(data.get("tabs"), list) or not data["tabs"]:
            data["tabs"] = base["tabs"]
            data["active_tab_id"] = "tab-1"
        return data

    def _save(self, bot_id: str, state: dict[str, Any]) -> None:
        bid = validate_bot_id(bot_id)
        state["updated_at"] = time.time()
        sp = self._state_path(bid)
        tmp = sp.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(sp)

    def _log_activity(self, state: dict[str, Any], kind: str, detail: str) -> None:
        entry = {"ts": round(time.time(), 2), "kind": kind, "detail": str(detail)[:300]}
        act = state.setdefault("activity", [])
        act.append(entry)
        if len(act) > MAX_ACTIVITY:
            del act[:-MAX_ACTIVITY]

    def has_live_webview(self, bot_id: str) -> bool:
        bid = validate_bot_id(bot_id)
        return (time.time() - self._webview_heartbeat.get(bid, 0.0)) < 12.0

    def is_browser_open(self, bot_id: str) -> bool:
        bid = validate_bot_id(bot_id)
        if self.has_live_webview(bid):
            return True
        return bool(self._browser_open.get(bid)) and (time.time() - self._browser_open_ts.get(bid, 0.0)) < 15.0

    def list_files(self, bot_id: str) -> list[dict[str, Any]]:
        fdir = self._bot_dir(bot_id) / "files"
        items = []
        for p in sorted(fdir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file():
                st = p.stat()
                items.append({
                    "name": p.name,
                    "size": st.st_size,
                    "updated_at": round(st.st_mtime, 2),
                })
        return items

    def read_file(self, bot_id: str, name: str) -> dict[str, Any]:
        fname = validate_filename(name)
        fpath = self._bot_dir(bot_id) / "files" / fname
        if not fpath.is_file():
            raise FileNotFoundError(f"File not found: {fname}")
        raw = fpath.read_bytes()
        text = raw[:MAX_FILE_BYTES].decode("utf-8", errors="replace")
        return {"name": fname, "size": len(raw), "content": text}

    def write_file(self, bot_id: str, name: str, content: str) -> dict[str, Any]:
        bid = validate_bot_id(bot_id)
        fname = validate_filename(name)
        encoded = str(content or "").encode("utf-8")
        if len(encoded) > MAX_FILE_BYTES:
            raise ValueError(f"File exceeds {MAX_FILE_BYTES // 1024} KB limit")
        fpath = self._bot_dir(bid) / "files" / fname
        fpath.write_bytes(encoded)
        with self._lock:
            st = self._load(bid)
            self._log_activity(st, "file_write", f"Saved {fname} ({len(encoded)} bytes)")
            self._save(bid, st)
        return {"ok": True, "name": fname, "size": len(encoded), "files": self.list_files(bid)}

    def delete_file(self, bot_id: str, name: str) -> dict[str, Any]:
        bid = validate_bot_id(bot_id)
        fname = validate_filename(name)
        fpath = self._bot_dir(bid) / "files" / fname
        if fpath.is_file():
            fpath.unlink()
        with self._lock:
            st = self._load(bid)
            self._log_activity(st, "file_delete", f"Deleted {fname}")
            self._save(bid, st)
        return {"ok": True, "name": fname, "files": self.list_files(bid)}

    def get_state(self, bot_id: str, *, include_screenshot: bool = False) -> dict[str, Any]:
        bid = validate_bot_id(bot_id)
        with self._lock:
            st = self._load(bid)
            out = {
                "bot_id": bid,
                "partition": f"persist:bot-{bid}",
                "workspace_dir": str(self._bot_dir(bid) / "files"),
                "live_webview": self.has_live_webview(bid),
                "browser_open": self.is_browser_open(bid),
                "active_tab_id": st.get("active_tab_id", "tab-1"),
                "tabs": st.get("tabs", []),
                "current_url": st.get("current_url", ""),
                "current_title": st.get("current_title", ""),
                "page_text_len": len(st.get("page_text") or ""),
                "page_excerpt": (st.get("page_text") or "")[:1200],
                "bookmarks": st.get("bookmarks", DEFAULT_BOOKMARKS),
                "history": (st.get("history") or [])[-20:],
                "activity": (st.get("activity") or [])[-25:],
                "pending_commands": list(st.get("pending_commands") or []),
                "handoff_paused": bool(st.get("handoff_paused", False)),
                "files": self.list_files(bid),
                "updated_at": st.get("updated_at", 0),
            }
            if include_screenshot and bid in self._live_screenshots:
                out["screenshot"] = self._live_screenshots[bid]
            return out

    def sync_webview(self, bot_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        bid = validate_bot_id(bot_id)
        with self._lock:
            is_open = bool(payload.get("is_open", True))
            is_wv = bool(payload.get("is_webview", True))
            self._browser_open[bid] = is_open
            self._browser_open_ts[bid] = time.time()
            if is_wv and is_open:
                self._webview_heartbeat[bid] = time.time()
            elif not is_open:
                self._webview_heartbeat.pop(bid, None)
            st = self._load(bid)
            if isinstance(payload.get("tabs"), list) and payload["tabs"]:
                clean_tabs = []
                for t in payload["tabs"][:12]:
                    if isinstance(t, dict) and t.get("id"):
                        clean_tabs.append({
                            "id": str(t["id"])[:40],
                            "url": str(t.get("url") or "https://www.google.com")[:2048],
                            "title": str(t.get("title") or "New Tab")[:200],
                        })
                if clean_tabs:
                    st["tabs"] = clean_tabs
            if payload.get("active_tab_id"):
                st["active_tab_id"] = str(payload["active_tab_id"])[:40]
            if payload.get("url"):
                url = str(payload["url"])[:2048]
                if url != st.get("current_url"):
                    hist = st.setdefault("history", [])
                    hist.append({"url": url, "title": str(payload.get("title") or "")[:200], "ts": round(time.time(), 2)})
                    if len(hist) > MAX_HISTORY:
                        del hist[:-MAX_HISTORY]
                st["current_url"] = url
            if "title" in payload:
                st["current_title"] = str(payload.get("title") or "")[:300]
            if "page_text" in payload and isinstance(payload["page_text"], str):
                st["page_text"] = payload["page_text"][:MAX_PAGE_TEXT]
            if isinstance(payload.get("screenshot"), str) and payload["screenshot"].startswith("data:image/"):
                self._live_screenshots[bid] = payload["screenshot"]
            ack_ids = set(str(x) for x in (payload.get("ack_ids") or []))
            if ack_ids:
                st["pending_commands"] = [c for c in st.get("pending_commands", []) if str(c.get("id")) not in ack_ids]
            self._save(bid, st)
            pending = list(st.get("pending_commands") or [])
            if st.get("handoff_paused"):
                pending = [c for c in pending if bool((c.get("payload") or {}).get("user_initiated"))]
            return {
                "ok": True,
                "pending_commands": pending,
                "handoff_paused": bool(st.get("handoff_paused", False)),
                "active_tab_id": st.get("active_tab_id"),
            }

    def set_handoff(self, bot_id: str, paused: bool, reason: str = "") -> dict[str, Any]:
        """Toggle Nod-style interactive user take-over ('You have control') vs autonomous agent control."""
        bid = validate_bot_id(bot_id)
        with self._lock:
            st = self._load(bid)
            st["handoff_paused"] = bool(paused)
            label = "User took manual control" if paused else "Returned browser control to agent"
            if reason:
                label += f" ({reason[:120]})"
            self._log_activity(st, "handoff", label)
            self._save(bid, st)
            return {"ok": True, "bot_id": bid, "handoff_paused": bool(paused), "state": self.get_state(bid)}

    def run_action(self, bot_id: str, payload: dict[str, Any], *, force_backend: bool = False) -> dict[str, Any]:
        bid = validate_bot_id(bot_id)
        action = str(payload.get("action") or "navigate").strip().lower()
        allowed = {"navigate", "open", "search", "click", "type", "scroll", "press", "back", "forward", "reload", "new_tab", "close_tab", "read_page", "screenshot"}
        if action not in allowed:
            raise ValueError(f"Unsupported bot computer action: {action}")

        cmd_payload = dict(payload)
        new_tab = action == "new_tab" or bool(cmd_payload.get("new_tab", False))
        if action in ("navigate", "open", "new_tab"):
            if cmd_payload.get("url") or action == "new_tab":
                cmd_payload["url"] = normalize_url(str(cmd_payload.get("url") or "https://www.google.com"))
        elif action == "search":
            q = str(cmd_payload.get("query") or cmd_payload.get("url") or "").strip()
            raw_url = str(cmd_payload.get("url") or "").strip()
            if raw_url.startswith(("http://", "https://")):
                cmd_payload["url"] = normalize_url(raw_url)
            else:
                site = str(cmd_payload.get("site") or "google").strip()
                cmd_payload["url"] = build_site_search_url(site, q)
            cmd_payload["query"] = q

        with self._lock:
            st = self._load(bid)
            if st.get("handoff_paused") and not payload.get("user_initiated"):
                return {
                    "ok": False,
                    "paused_for_handoff": True,
                    "handoff_paused": True,
                    "message": "Paused while you have manual browser control. Click 'Return to Atlas' to continue.",
                    "state": self.get_state(bid),
                }

            # Smart Tab Management: reuse matching-site tab or active tab in-place unless new_tab=True
            tabs = st.setdefault("tabs", [{"id": "tab-1", "url": "https://www.google.com", "title": "Google"}])
            if not tabs:
                tabs.append({"id": "tab-1", "url": "https://www.google.com", "title": "Google"})
            target_url = str(cmd_payload.get("url") or "").strip()
            if action in ("navigate", "open", "search", "new_tab") and target_url:
                if new_tab:
                    self._cmd_seq += 1
                    nt_id = f"tab-{int(time.time() * 1000) % 1000000}-{self._cmd_seq}"
                    sk_lbl = (site_key_from_url(target_url) or "New Tab").title()
                    tabs.append({"id": nt_id, "url": target_url, "title": sk_lbl})
                    if len(tabs) > 10:
                        del tabs[:-10]
                    st["active_tab_id"] = nt_id
                    cmd_payload["new_tab"] = True
                    cmd_payload["tab_id"] = nt_id
                else:
                    target_sk = site_key_from_url(target_url)
                    active_tab = next((t for t in tabs if t.get("id") == st.get("active_tab_id")), tabs[0])
                    chosen = active_tab
                    if target_sk and site_key_from_url(active_tab.get("url", "")) != target_sk:
                        same_site = next((t for t in tabs if site_key_from_url(t.get("url", "")) == target_sk), None)
                        if same_site is not None:
                            chosen = same_site
                    chosen["url"] = target_url
                    st["active_tab_id"] = chosen["id"]
                    cmd_payload["new_tab"] = False
                    cmd_payload["tab_id"] = chosen["id"]
                st["current_url"] = target_url
            else:
                cmd_payload.setdefault("tab_id", st.get("active_tab_id", tabs[0]["id"]))

            detail = cmd_payload.get("url") or cmd_payload.get("text") or cmd_payload.get("selector") or action
            self._log_activity(st, f"browser:{action}", f"{action} → {detail}")
            if not force_backend and self.has_live_webview(bid):
                self._cmd_seq += 1
                cmd = {"id": f"cmd-{int(time.time()*1000)}-{self._cmd_seq}", "action": action, "payload": cmd_payload, "ts": time.time()}
                q = st.setdefault("pending_commands", [])
                q.append(cmd)
                if len(q) > 20:
                    del q[:-20]
                self._save(bid, st)
                return {
                    "ok": True,
                    "mode": "webview",
                    "queued": cmd,
                    "state": self.get_state(bid),
                }
            self._save(bid, st)

        # Fallback: run inside this bot's persistent Playwright Chromium profile
        pw = self._pw_sessions.get(bid)
        if pw is None:
            pw = _PlaywrightSession(self._bot_dir(bid) / "profile")
            self._pw_sessions[bid] = pw
        result = pw.execute(action, cmd_payload)
        with self._lock:
            st = self._load(bid)
            st["current_url"] = result["url"]
            st["current_title"] = result["title"]
            st["page_text"] = result["text_excerpt"]
            if st["tabs"]:
                active = next((t for t in st["tabs"] if t["id"] == st.get("active_tab_id")), st["tabs"][0])
                active["url"] = result["url"]
                active["title"] = result["title"] or (site_key_from_url(result["url"]) or "Tab").title()
            if result.get("screenshot"):
                self._live_screenshots[bid] = result["screenshot"]
            self._save(bid, st)
        return {
            "ok": True,
            "mode": "playwright",
            "url": result["url"],
            "title": result["title"],
            "text_excerpt": result["text_excerpt"][:2000],
            "screenshot": result["screenshot"],
            "state": self.get_state(bid, include_screenshot=True),
        }

    def prompt_context(self, bot_id: str) -> str:
        """Compact computer state injected into the bot's prompt so it knows its open browser & files."""
        try:
            bid = validate_bot_id(bot_id)
        except ValueError:
            return ""
        st = self._load(bid)
        url = st.get("current_url") or ""
        title = st.get("current_title") or ""
        excerpt = (st.get("page_text") or "").strip()[:1800]
        files = [f["name"] for f in self.list_files(bid)[:12]]
        if not url and not files and not excerpt:
            return ""
        parts = [f"[Your Virtual Computer (bot={bid})]"]
        if url:
            parts.append(f"Open browser page: {title} ({url})")
        if excerpt:
            parts.append(f"Visible page text excerpt:\n{excerpt}")
        if files:
            parts.append("Files in your computer folder: " + ", ".join(files))
        return "\n".join(parts)

    def save_page_info(
        self,
        bot_id: str,
        *,
        vault_path: Path | None = None,
        data_dir: Path | None = None,
        title: str | None = None,
        note: str | None = None,
        url: str | None = None,
        page_text: str | None = None,
    ) -> dict[str, Any]:
        """Save live browser page information into bot files, Obsidian vault, and per-bot reference memory."""
        bid = validate_bot_id(bot_id)
        data_root = Path(data_dir) if data_dir is not None else self.root.parent
        with self._lock:
            st = self._load(bid)
            cur_url = str(url or st.get("current_url") or "").strip()
            cur_title = str(title or st.get("current_title") or "").strip()
            text = str(page_text if page_text is not None else (st.get("page_text") or "")).strip()

        # If text is empty (or a brand-new URL was passed), fetch live rendered page via Playwright
        if (not text or (url and url != st.get("current_url"))) and cur_url and cur_url.startswith(("http://", "https://")):
            try:
                res = self.run_action(bid, {"action": "navigate", "url": cur_url}, force_backend=True)
                cur_url = res.get("url") or cur_url
                cur_title = str(title or res.get("title") or cur_title).strip()
                text = str(self._load(bid).get("page_text") or res.get("text_excerpt") or "").strip()
            except Exception:
                pass

        if not cur_url and not text:
            raise ValueError("No open browser page or content to save yet.")

        clean_title = (cur_title or cur_url or "Saved Browser Page")[:110].strip()
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", clean_title).strip("-._")[:64] or f"page-{int(time.time())}"
        fname = validate_filename(f"{slug}.md")
        ts_str = time.strftime("%Y-%m-%d %H:%M")

        lines = [
            f"# {clean_title}",
            "",
            f"- **URL**: {cur_url or '(unknown)'}",
            f"- **Saved by**: `{bid}`",
            f"- **Saved at**: {ts_str}",
            "",
        ]
        if note and str(note).strip():
            lines.extend(["## Notes", str(note).strip(), ""])
        lines.extend([
            "## Extracted Page Information",
            text[:10000] if text else "(No visible text extracted from page.)",
            "",
        ])
        markdown = "\n".join(lines)

        # 1. Save into this bot's virtual computer files
        file_res = self.write_file(bid, fname, markdown)

        # 2. Save into Atlas Obsidian Vault (Browser Notes)
        saved_vault = ""
        if vault_path is not None:
            try:
                vroot = Path(vault_path)
                notes_dir = (vroot / "Browser Notes") if vroot.name.lower() == "atlas" else (vroot / "Atlas" / "Browser Notes")
                notes_dir.mkdir(parents=True, exist_ok=True)
                vfile = notes_dir / fname
                vfile.write_text(markdown, encoding="utf-8")
                saved_vault = str(vfile)
            except OSError:
                saved_vault = ""

        # 3. Save into per-bot searchable KnowledgeStore so the agent recalls it in future chats
        knowledge_id = ""
        try:
            from bot_knowledge import KnowledgeStore
            ks_text = f"Source URL: {cur_url}\nSaved: {ts_str}\n\n"
            if note and str(note).strip():
                ks_text += f"Notes: {str(note).strip()}\n\n"
            ks_text += (text[:8000] or clean_title)
            res_ks = KnowledgeStore(data_root).add(bid, {
                "kind": "text",
                "title": f"Browser: {clean_title}"[:118],
                "text": ks_text[:18000],
            })
            knowledge_id = str((res_ks.get("item") or res_ks).get("id") or "")
        except Exception:
            knowledge_id = ""

        with self._lock:
            st = self._load(bid)
            self._log_activity(st, "browser:save", f"Saved '{clean_title}' ({fname}) to files & memory")
            self._save(bid, st)

        try:
            import memory_orchestrator
            memory_orchestrator.orchestrator(data_root).upsert(
                source="browser",
                source_key=f"browser:{bid}:{cur_url or fname}",
                title=clean_title,
                content=markdown,
                bot_id=bid,
                category="Browser Notes",
                tags="browser, saved-page",
            )
        except Exception:
            pass

        try:
            import llm_finetuner
            atlas_root = data_root.parent.parent
            llm_finetuner.record_training_example(
                data_root, atlas_root, process="browser",
                user_text=f"What information did we save from {clean_title} ({cur_url})?",
                assistant_text=(text[:1200] or clean_title),
                bot_id=bid, vault_path=vault_path,
            )
        except Exception:
            pass

        return {
            "ok": True,
            "title": clean_title,
            "url": cur_url,
            "filename": fname,
            "vault_path": saved_vault,
            "knowledge_id": knowledge_id,
            "preview": (text[:700] if text else ""),
            "files": file_res.get("files", []),
        }

    def handle_chat_command(
        self,
        bot_id: str,
        message: str,
        *,
        vault_path: Path | None = None,
        data_dir: Path | None = None,
        context_subject: str = "",
    ) -> dict[str, Any] | None:
        """Handle natural-language live browser commands and page saving for this bot."""
        text = strip_media_filler(str(message or "").strip())
        if not text:
            return None
        bid = validate_bot_id(bot_id)
        new_tab = wants_new_tab(text)
        core_text = strip_media_filler(normalize_spoken_command(strip_new_tab_phrase(text)))
        wants_save = bool(re.search(r"\b(?:and\s+)?(?:save|remember|store|keep|note\s+down|bookmark)\b", core_text, re.I))
        browser_open = self.is_browser_open(bid)
        wants_ext_chrome = bool(re.search(r"\b(?:in\s+chrome|(?:in|using|with)\s+(?:my\s+)?(?:chrome\s+)?profile)\b", core_text, re.I))

        # 0. Open the built-in / per-bot live browser directly (e.g. "open a browser in your computer", "open your browser")
        m_open_browser = re.match(
            r"^(?:please\s+)?(?:open|launch|start|show(?:\s+me)?)\s+"
            r"(?:"
            r"(?:a\s+|the\s+|your\s+|my\s+|this\s+|atlas(?:'s)?\s+)?(?:built[\s-]?in\s+|live\s+|internal\s+|separate\s+|in[\s-]?app\s+)(?:web\s+)?(?:browser|computer)"
            r"|(?:your|atlas(?:'s)?|this\s+bot(?:'s)?)\s+(?:web\s+)?(?:browser|computer|virtual\s+computer)"
            r"|(?:a\s+|the\s+)?(?:web\s+)?browser\s+(?:in|on|inside)\s+(?:your|my|the|this|atlas(?:'s)?)\s+(?:computer|dashboard|app|window|workspace)"
            r")"
            r"(?:\s+(?:and\s+(?:open|go\s+to|visit|browse(?:\s+to)?)|to)\s+(.+?))?[\s.!?]*$",
            core_text,
            re.I,
        )
        if m_open_browser:
            extra_target = (m_open_browser.group(1) or "").strip()
            st = self.get_state(bid)
            dest_url = normalize_url(extra_target) if extra_target else (st.get("current_url") or "https://www.google.com")
            if extra_target or new_tab or not st.get("current_url"):
                res = self.run_action(bid, {"action": "navigate", "url": dest_url, "new_tab": new_tab, "user_initiated": True})
                return {
                    "answer": f"Opened **{dest_url}** in the live browser{' (new tab)' if new_tab else ''}.",
                    "open_computer": True,
                    "bot_computer": res,
                }
            return {
                "answer": "Opened the live browser.",
                "open_computer": True,
                "bot_computer": {"ok": True, "url": dest_url, "state": st},
            }

        # 0b. Connect an App inside the already-open Live Browser (or for a specialist bot / explicit live browser)
        conn_intent = parse_connect_app_intent(text)
        if conn_intent and not wants_ext_chrome and (
            browser_open
            or bid != "atlas"
            or re.search(r"\b(?:live|your|this|open|built[\s-]?in)\s+(?:browser|computer)\b", text, re.I)
        ):
            app_id, app_title, conn_new_tab = conn_intent
            auth_url = SITE_ALIASES.get(app_id, "https://www.google.com")
            try:
                import oauth_apps
                flow = oauth_apps.start_auth_flow(app_id, {"in_app": True})
                auth_url = str(flow.get("auth_url") or flow.get("signin_url") or auth_url)
            except Exception:
                pass
            res = self.run_action(bid, {"action": "navigate", "url": auth_url, "new_tab": conn_new_tab, "user_initiated": True})
            self.set_handoff(bid, True, f"Sign in to {app_title}")
            res_with_handoff = dict(res, handoff_paused=True)
            return {
                "answer": f"Opened **{app_title}** sign-in inside your open browser{' (new tab)' if conn_new_tab else ''}. Complete login right there.",
                "open_computer": True,
                "take_control": True,
                "bot_computer": res_with_handoff,
            }

        # 0c. Direct YouTube auto-play, Ordinal result/video click, & Site-scoped/Contextual search
        if not wants_ext_chrome and (
            browser_open
            or bid != "atlas"
            or re.search(r"\b(?:live|your|bot(?:'s)?|built[\s-]?in)\s+(?:browser|computer)\b", text, re.I)
        ):
            st_cur = self._load(bid)
            cur_url = str(st_cur.get("current_url") or "")
            active_sk = site_key_from_url(cur_url)
            subject = str(context_subject or st_cur.get("media_subject") or "").strip()

            def _remember_media(query: str) -> None:
                try:
                    st_m = self._load(bid)
                    st_m["last_media_query"] = query
                    if subject:
                        st_m["media_subject"] = subject
                    self._save(bid, st_m)
                except Exception:
                    pass

            def _play_youtube(query: str, p_new_tab: bool) -> dict[str, Any]:
                yt_items_p = resolve_youtube_results(query, limit=5)
                _remember_media(query)
                if yt_items_p:
                    chosen_p = yt_items_p[0]
                    res_p = self.run_action(bid, {"action": "navigate", "url": chosen_p["url"], "new_tab": p_new_tab, "user_initiated": True})
                    return {
                        "answer": f"Playing **{chosen_p['title']}** on YouTube{' in a new tab' if p_new_tab else ''}.",
                        "open_computer": True,
                        "bot_computer": res_p,
                    }
                s_url_p = build_site_search_url("youtube", query)
                res_p = self.run_action(bid, {"action": "navigate", "url": s_url_p, "new_tab": p_new_tab, "user_initiated": True})
                return {
                    "answer": f"Opened YouTube results for **{query}**.",
                    "open_computer": True,
                    "bot_computer": res_p,
                }

            # 0c-0. Named song follow-up ('music name - thinking of you') and 'then play it' / 'play that music'
            named_song = parse_named_song_intent(text)
            if named_song:
                return _play_youtube(clean_media_query(named_song + (" her music" if subject else ""), subject), new_tab)
            if is_play_it_intent(text):
                pending = str(st_cur.get("last_media_query") or "").strip()
                if not pending and active_sk == "youtube":
                    pending = (urllib.parse.parse_qs(urllib.parse.urlparse(cur_url).query).get("search_query") or [""])[0].strip()
                if pending:
                    return _play_youtube(pending, new_tab)
                if active_sk == "youtube" and "watch" in cur_url:
                    return {
                        "answer": "It's already playing in the live browser.",
                        "open_computer": True,
                        "bot_computer": {"ok": True, "url": cur_url, "state": self.get_state(bid)},
                    }

            # 0c-i. Ordinal click on open search results / video list ('Can you click one first result?', 'click first video')
            ord_idx = parse_ordinal_result_intent(text)
            if ord_idx is not None and cur_url:
                parsed_cur = urllib.parse.urlparse(cur_url)
                qs = urllib.parse.parse_qs(parsed_cur.query)
                yt_q = (qs.get("search_query") or [""])[0].strip() if active_sk == "youtube" else ""
                if yt_q:
                    yt_items = resolve_youtube_results(yt_q, limit=max(ord_idx, 5))
                    if len(yt_items) >= ord_idx:
                        chosen = yt_items[ord_idx - 1]
                        res = self.run_action(bid, {"action": "navigate", "url": chosen["url"], "new_tab": new_tab, "user_initiated": True})
                        return {
                            "answer": f"Playing #{ord_idx} result **{chosen['title']}** on YouTube.",
                            "open_computer": True,
                            "bot_computer": res,
                        }
                res = self.run_action(bid, {"action": "click", "selector": f"nth_result:{ord_idx}", "text": f"result #{ord_idx}", "user_initiated": True})
                return {
                    "answer": f"Opened result #{ord_idx} in `{bid}`'s live browser.",
                    "open_computer": True,
                    "bot_computer": res,
                }

            # 0c-ii. Direct YouTube video playback ('play ordinary music on YouTube', 'Play, Ordinary Music')
            yt_play = parse_youtube_play_intent(text, active_site=active_sk)
            if yt_play:
                song, p_new_tab = yt_play
                song = clean_media_query(song, subject) or song
                return _play_youtube(song, p_new_tab)

            # 0c-iii. Named-site & contextual search ('in YouTube, search ordinary music', 'on this, search lofi beats')
            ctx_search = parse_contextual_or_site_search(text, active_site=active_sk)
            if ctx_search:
                s_url, sk, q, s_new_tab = ctx_search
                q_clean = clean_media_query(q, subject if sk == "youtube" else "") or q
                if q_clean != q:
                    q = q_clean
                    s_url = build_site_search_url(sk, q)
                if sk == "youtube":
                    _remember_media(q)
                res = self.run_action(bid, {"action": "navigate", "url": s_url, "new_tab": s_new_tab, "user_initiated": True})
                tab_note = " in a new tab" if s_new_tab else ""
                return {
                    "answer": f"Searching **{q}** on **{sk.title()}**{tab_note}.",
                    "open_computer": True,
                    "bot_computer": res,
                }

            # 0c-iv. Bare 'Search <query>' while Live Browser is open on a searchable site
            if browser_open and not wants_save:
                m_bare_s = re.fullmatch(r"(?:search(?:\s+for)?|look\s+up|find)\s+(.+)", core_text, re.I)
                if m_bare_s:
                    q_bare = m_bare_s.group(1).strip(" \"'`,.;:!?")
                    q_bare = clean_media_query(q_bare, subject if active_sk == "youtube" else "") or q_bare
                    if active_sk == "youtube":
                        _remember_media(q_bare)
                    if q_bare and not re.search(r"\b(?:memory|obsidian|vault|files?|folder|downloads|documents|desktop)\b", q_bare, re.I):
                        sk_use = active_sk if active_sk in ("youtube", "google", "github", "wikipedia", "reddit", "amazon", "gmail", "drive", "canva") else "google"
                        s_url = build_site_search_url(sk_use, q_bare)
                        res = self.run_action(bid, {"action": "navigate", "url": s_url, "new_tab": new_tab, "user_initiated": True})
                        return {
                            "answer": f"Searching **{q_bare}** on **{sk_use.title()}**{' in a new tab' if new_tab else ''}.",
                            "open_computer": True,
                            "bot_computer": res,
                        }

        # 1. Save currently open browser page info
        m_save_cur = re.match(
            r"^(?:please\s+)?(?:save|store|remember)\s+(?:this|the|current)?\s*(?:browser\s+)?(?:page|website|site|webpage|web\s+info|browser\s+info|browser\s+information|page\s+info|page\s+information|information\s+from\s+(?:the\s+|your\s+)?browser)(?:\s+as\s+(.+))?\.?$",
            core_text,
            re.I,
        )
        if m_save_cur:
            custom_title = (m_save_cur.group(1) or "").strip() or None
            saved = self.save_page_info(bid, vault_path=vault_path, data_dir=data_dir, title=custom_title)
            where = [f"Computer file `{saved['filename']}`"]
            if saved.get("vault_path"):
                where.append("Atlas Vault (`Browser Notes`)")
            if saved.get("knowledge_id"):
                where.append("searchable memory")
            return {
                "answer": f"Saved **{saved['title']}** ({saved['url']}) to {', '.join(where)}.",
                "open_computer": True,
                "bot_computer": {"ok": True, "saved": saved, "state": self.get_state(bid)},
            }

        # 2. Live browser interactions (click, type, scroll, back, reload)
        m_click = re.match(r"^(?:in\s+(?:your|the)\s+browser\s+)?click\s+(?:on\s+)?(.+?)\s+(?:in|on)\s+(?:your|the|this|bot(?:'s)?)\s+(?:computer|browser)\.?$", core_text, re.I) or re.match(r"^browser\s+click\s+(.+)$", core_text, re.I)
        if m_click:
            target = m_click.group(1).strip().strip('"\'')
            res = self.run_action(bid, {"action": "click", "text": target, "user_initiated": True})
            return {"answer": f"Clicked **{target}** in `{bid}`'s live browser.", "open_computer": True, "bot_computer": res}

        m_type = re.match(r"^(?:in\s+(?:your|the)\s+browser\s+)?type\s+(.+?)\s+(?:in|into|on)\s+(?:your|the|this|bot(?:'s)?)\s+(?:computer|browser)\.?$", core_text, re.I) or re.match(r"^browser\s+type\s+(.+)$", core_text, re.I)
        if m_type:
            val = m_type.group(1).strip().strip('"\'')
            res = self.run_action(bid, {"action": "type", "text": val, "enter": True, "user_initiated": True})
            return {"answer": f"Typed **{val}** in `{bid}`'s live browser.", "open_computer": True, "bot_computer": res}

        m_scroll = re.match(r"^(?:scroll\s+(down|up)\s+(?:in|on)\s+(?:your|the|this)\s+browser|browser\s+scroll\s+(down|up))\.?$", core_text, re.I)
        if m_scroll:
            direction = (m_scroll.group(1) or m_scroll.group(2) or "down").lower()
            res = self.run_action(bid, {"action": "scroll", "delta_y": -600 if direction == "up" else 600, "user_initiated": True})
            return {"answer": f"Scrolled {direction} in `{bid}`'s live browser.", "open_computer": True, "bot_computer": res}

        # 3. Search in live browser (with optional auto-save)
        m_search = (
            re.match(r"^(?:please\s+)?(?:use\s+(?:the\s+|your\s+)?(?:live\s+)?browser\s+to\s+)?(?:search|google|look\s+up|find)\s+(?:for\s+)?(.+?)(?:\s+(?:in|on|using)\s+(?:your|this|the|live|bot(?:'s)?)\s+(?:computer|browser))?(?:\s+and\s+(?:save|remember|store|keep).*)?\.?$", core_text, re.I)
            if re.search(r"\b(?:live\s+browser|your\s+browser|bot(?:'s)?\s+browser|your\s+computer|browser\s+to\s+(?:search|find|look\s+up))\b", core_text, re.I)
            else None
        ) or re.match(r"^(?:in|on)\s+(?:your|this|the|bot(?:'s)?)\s+(?:computer|browser)\s+search\s+(?:for\s+)?(.+?)(?:\s+and\s+(?:save|remember|store|keep).*)?\.?$", core_text, re.I)
        if m_search:
            q = re.sub(r"\s+(?:in|on|using)\s+(?:your|this|the|live|bot(?:'s)?)\s+(?:computer|browser)\b.*$", "", m_search.group(1), flags=re.I).strip()
            active_sk = site_key_from_url(self._load(bid).get("current_url", "")) or "google"
            s_url = build_site_search_url(active_sk, q)
            if self.has_live_webview(bid) and not wants_save:
                res = self.run_action(bid, {"action": "navigate", "url": s_url, "new_tab": new_tab, "user_initiated": True})
                return {"answer": f"Searching **{q}** inside `{bid}`'s live browser.", "open_computer": True, "bot_computer": res}
            if self.has_live_webview(bid):
                self.run_action(bid, {"action": "navigate", "url": s_url, "new_tab": new_tab, "user_initiated": True})
            res = self.run_action(bid, {"action": "navigate", "url": s_url, "new_tab": new_tab, "user_initiated": True}, force_backend=True)
            excerpt = (res.get("text_excerpt") or "").strip()[:900]
            if wants_save:
                saved = self.save_page_info(bid, vault_path=vault_path, data_dir=data_dir, title=f"Search - {q}", url=res.get("url"), page_text=self._load(bid).get("page_text"))
                ans = f"Searched **{q}** in `{bid}`'s live browser and saved the information to `{saved['filename']}` + Atlas memory.\n\n**{saved['title']}** ({saved['url']})\n{excerpt[:600]}"
                return {"answer": ans, "open_computer": True, "bot_computer": {**res, "saved": saved}}
            ans = f"Searched **{q}** in `{bid}`'s live browser.\n\n**{res.get('title') or q}** ({res.get('url')})\n{excerpt[:700]}"
            return {"answer": ans, "open_computer": True, "bot_computer": res}

        # 4. Open / browse / visit URL or site in live browser (with optional read & auto-save)
        m_open = (
            re.match(r"^(?:please\s+)?(?:in\s+(?:your|bot)\s+(?:computer|browser)\s+)?(?:use\s+(?:the\s+|your\s+)?(?:live\s+)?browser\s+to\s+)?(?:open|browse|go\s+to|visit|check|read)\s+(.+?)\s+(?:in|on|using)\s+(?:your|this|the|live|bot(?:'s)?)\s+(?:computer|browser)(?:\s+and\s+.*)?\.?$", core_text, re.I)
            or re.match(r"^(?:bot\s+)?(?:computer|browser)\s*:\s*(?:open|browse|go\s+to|visit)?\s*(.+)$", core_text, re.I)
            or (
                re.match(r"^(?:please\s+)?(?:browse|go\s+to|visit|open|read|check)\s+(https?://\S+|[A-Za-z0-9-]+(?:\.[A-Za-z]{2,})(?:/\S*)?)\b.*$", core_text, re.I)
                if (wants_save or re.search(r"\b(?:read|extract|summarize|get\s+(?:the\s+)?info|browser|live)\b", core_text, re.I))
                else None
            )
        )
        if m_open:
            target = re.sub(r"\s+and\s+(?:save|remember|store|read|extract|get|summarize).*$", "", m_open.group(1), flags=re.I).strip()
            url = normalize_url(target)
            if self.has_live_webview(bid) and not wants_save:
                res = self.run_action(bid, {"action": "navigate", "url": url, "new_tab": new_tab, "user_initiated": True})
                return {"answer": f"Opened **{url}** inside `{bid}`'s live browser.", "open_computer": True, "bot_computer": res}
            if self.has_live_webview(bid):
                self.run_action(bid, {"action": "navigate", "url": url, "new_tab": new_tab, "user_initiated": True})
            res = self.run_action(bid, {"action": "navigate", "url": url, "new_tab": new_tab, "user_initiated": True}, force_backend=True)
            excerpt = (res.get("text_excerpt") or "").strip()[:900]
            if wants_save:
                saved = self.save_page_info(bid, vault_path=vault_path, data_dir=data_dir, url=res.get("url") or url, page_text=self._load(bid).get("page_text"))
                ans = (
                    f"Browsed **{saved['title']}** ({saved['url']}) in `{bid}`'s live browser and saved the information to "
                    f"`{saved['filename']}`, Atlas Vault (`Browser Notes`), and searchable memory.\n\n{excerpt[:650]}"
                )
                return {"answer": ans, "open_computer": True, "bot_computer": {**res, "saved": saved}}
            ans = f"Opened **{res.get('title') or url}** ({res.get('url') or url}) in `{bid}`'s live browser.\n\n{excerpt[:750]}"
            return {"answer": ans, "open_computer": True, "bot_computer": res}

        # 4b. When Live Browser is ALREADY open (or for specialist bots), reuse it for plain "open <site>" commands
        if not wants_ext_chrome and (browser_open or bid != "atlas"):
            m_plain_site = re.fullmatch(
                r"(?:please\s+)?(?:open|launch|visit|go\s+to|browse(?:\s+to)?)\s+(?:website\s+|my\s+)?(.+?)(?:\s+in\s+(?:this\s+|the\s+)?browser)?",
                core_text.strip(" .!?"),
                re.I,
            )
            if m_plain_site:
                dest = m_plain_site.group(1).strip(" .!?")
                dest_low = dest.lower()
                known_extra = {
                    "google drive": "https://drive.google.com",
                    "google docs": "https://docs.google.com",
                    "google slides": "https://docs.google.com/presentation",
                    "google calendar": "https://calendar.google.com",
                    "google maps": "https://maps.google.com",
                    "maps": "https://maps.google.com",
                    "whatsapp web": "https://web.whatsapp.com",
                    "slack": "https://app.slack.com/client",
                    "discord": "https://discord.com/app",
                    "telegram": "https://web.telegram.org",
                    "trello": "https://trello.com",
                    "instagram": "https://www.instagram.com",
                    "amazon": "https://www.amazon.in",
                }
                if dest_low not in _DESKTOP_ONLY_APPS and dest_low not in ("chrome", "google chrome"):
                    resolved_url = ""
                    if dest_low in SITE_ALIASES and dest_low not in ("browser", "a browser", "the browser", "your browser"):
                        resolved_url = SITE_ALIASES[dest_low]
                    elif dest_low in known_extra:
                        resolved_url = known_extra[dest_low]
                    elif re.fullmatch(r"https?://\S+", dest, re.I):
                        resolved_url = normalize_url(dest)
                    elif re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d{2,5})?(?:/\S*)?", dest, re.I):
                        resolved_url = "https://" + dest
                    if resolved_url:
                        res = self.run_action(bid, {"action": "navigate", "url": resolved_url, "new_tab": new_tab, "user_initiated": True})
                        return {
                            "answer": f"Opened **{resolved_url}** in your open browser{' (new tab)' if new_tab else ''}.",
                            "open_computer": True,
                            "bot_computer": res,
                        }

        # 5. Read / inspect what's currently open in bot's computer browser
        if re.match(
            r"^(?:read|show|inspect|what(?:'s| is)\s+(?:on|open\s+in))\s+(?:your|this|the|bot(?:'s)?)\s+(?:computer|browser)(?:\s+page)?\??$",
            text,
            re.I,
        ):
            st = self.get_state(bid)
            excerpt = (self._load(bid).get("page_text") or "").strip()
            if not excerpt:
                res = self.run_action(bid, {"action": "read_page"}, force_backend=True)
                excerpt = res.get("text_excerpt") or ""
                st = res.get("state") or st
            preview = excerpt[:1200] if excerpt else "(Page text not synced yet — open the Computer panel to view live.)"
            return {
                "answer": f"**{st.get('current_title') or 'Browser'}** ({st.get('current_url')})\n\n{preview}",
                "open_computer": True,
                "bot_computer": {"ok": True, "state": st},
            }

        # 6. List files / saved browser notes on bot's computer
        if re.match(
            r"^(?:list|show)\s+(?:the\s+)?(?:files|saved\s+browser\s+(?:notes|pages|info))\s*(?:(?:on|in)\s+(?:your|this|the|bot(?:'s)?)\s+(?:computer|browser))?\??$",
            text,
            re.I,
        ):
            files = self.list_files(bid)
            if not files:
                ans = f"`{bid}`'s computer folder is currently empty."
            else:
                lines = [f"- `{f['name']}` ({f['size']} bytes)" for f in files]
                ans = f"Saved files on `{bid}`'s computer:\n" + "\n".join(lines)
            return {"answer": ans, "open_computer": True, "bot_computer": {"ok": True, "files": files}}

        return None


_MANAGER: BotComputerManager | None = None
_MANAGER_LOCK = threading.Lock()


def manager(data_dir: Path | None = None) -> BotComputerManager:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            base = data_dir or (Path(__file__).resolve().parent / "data")
            _MANAGER = BotComputerManager(base)
        return _MANAGER
