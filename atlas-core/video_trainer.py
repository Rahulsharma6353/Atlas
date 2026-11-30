"""Atlas Video Trainer: Continuous YouTube learning loop across creators and skills.
Knowledge is saved to Obsidian and Atlas FTS5 memory, making it model-agnostic.
"""
import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ATLAS = ROOT.parent
INGEST_DIR = ATLAS / "knowledge-ingest"
VAULT = ATLAS / "Obsidian" / "Vault" / "Atlas"
KNOW = VAULT / "Knowledge"
CHANNELS_FILE = INGEST_DIR / "channels.json"
STATE_FILE = INGEST_DIR / "state.json"
QUEUE_FILE = ROOT / "data" / "training_queue.json"

_LOCK = threading.Lock()
_TRAINER_THREAD = None
_RUNNING = False
_STATUS = {"state": "idle", "current_target": None, "processed": 0, "errors": 0, "last_updated": time.time()}


def _ensure_sys_path():
    ingest_path = str(INGEST_DIR)
    if ingest_path not in sys.path:
        sys.path.insert(0, ingest_path)


def load_channels():
    if not CHANNELS_FILE.exists():
        return []
    try:
        return json.loads(CHANNELS_FILE.read_text(encoding="utf-8")).get("channels", [])
    except Exception:
        return []


def load_queue():
    if not QUEUE_FILE.exists():
        return []
    try:
        return json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_queue(queue):
    QUEUE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = QUEUE_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(queue, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(QUEUE_FILE)


def queue_target(target_type, value, limit=2):
    with _LOCK:
        queue = load_queue()
        queue.append({"type": target_type, "value": value, "limit": limit, "added_at": time.time()})
        save_queue(queue)


def search_skill_videos(query: str, limit: int = 3):
    """Searches YouTube for top videos matching a skill using yt-dlp."""
    _ensure_sys_path()
    import ingest
    with ingest.ydl({"extract_flat": "in_playlist"}) as y:
        res = y.extract_info(f"ytsearch{limit}:{query}", download=False)
        videos = []
        for x in res.get("entries") or []:
            if x and x.get("id") and len(x["id"]) == 11:
                videos.append({
                    "id": x["id"],
                    "title": x.get("title") or x["id"],
                    "duration": x.get("duration") or 0,
                    "views": x.get("view_count") or 0
                })
        return videos


_YT_VID_RE = re.compile(r"(?:v=|youtu\.be/|/embed/|/shorts/)([A-Za-z0-9_-]{11})")
_YT_LIST_RE = re.compile(r"[?&]list=([A-Za-z0-9_-]+)")


def extract_youtube_id(url_or_id: str) -> str | None:
    s = str(url_or_id or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return s
    m = _YT_VID_RE.search(s)
    return m.group(1) if m else None


def extract_playlist_id(url: str) -> str | None:
    m = _YT_LIST_RE.search(str(url or ""))
    return m.group(1) if m else None


def _index_into_bot_knowledge(title: str, channel: str, url: str, summary_text: str, skill_name: str, data_dir: Path | None = None, vault: Path | None = None):
    """Save distilled video coding/skill lessons into Atlas and Code Helper KnowledgeStore, learned Q&A, and FTS5 index."""
    target_data = Path(data_dir) if data_dir is not None else (ROOT / "data")
    target_vault = Path(vault) if vault is not None else VAULT
    try:
        from bot_knowledge import KnowledgeStore
        store = KnowledgeStore(target_data)
        payload = {
            "kind": "text",
            "title": f"[{skill_name[:28]}] {title[:55]} ({channel[:22]})"[:118],
            "text": f"Source: {url}\nSkill/Topic: {skill_name}\n\n{summary_text[:18000]}",
        }
        store.add("atlas", payload)
        if any(k in skill_name.lower() for k in ("code", "coding", "python", "js", "javascript", "typescript", "react", "rust", "debug", "error", "fix", "dev", "app", "web", "api", "nextjs", "fastapi", "node", "electron", "sql", "git")):
            store.add("code-helper", payload)
    except Exception:
        pass
    try:
        import code_doctor
        code_doctor.ingest_video_coding_knowledge(target_data, target_vault, title, channel, url, summary_text, skill_name)
    except Exception:
        pass
    try:
        from vault_index import refresh
        refresh(target_vault, target_data / "vault-index.sqlite3")
    except Exception:
        pass


def process_video_for_skill(vid: str, skill_name: str):
    """Transcribes, cleans, and distills a video into Obsidian Knowledge/Skills and Bot KnowledgeStore."""
    _ensure_sys_path()
    import ingest
    vid_id = extract_youtube_id(vid) or vid
    url = f"https://www.youtube.com/watch?v={vid_id}"
    with ingest.ydl() as y:
        info = y.extract_info(url, download=False)
        tr = ingest.pick_track(info)
        title = info.get("title") or vid_id
        channel = info.get("channel") or info.get("uploader") or "Unknown"
        date = info.get("upload_date") or ""
        date = f"{date[:4]}-{date[4:6]}-{date[6:]}" if len(date) == 8 else ""
        description = str(info.get("description") or "").strip()
        if tr:
            j3 = ingest.fetch_json3(y, tr[0])
            text, stats = ingest.clean_transcript(j3, vid_id)
        else:
            text = description

    if len(text) < 120 and len(description) >= 80:
        text = f"{title}\n\n{description}"
    if len(text) < 120:
        return None, "transcript too short"

    notes = ingest.norm_notes(
        ingest.distill_extractive(title, channel, text, ["skills"]),
        ["skills"]
    )

    clean_skill = ingest.safe_name(skill_name, 50).capitalize() or "Coding"
    note_dir = KNOW / "Skills" / clean_skill
    note_dir.mkdir(parents=True, exist_ok=True)
    note_file = note_dir / (ingest.safe_name(title) + f" [{vid_id}].md")

    rec = {
        "id": vid_id, "title": title, "channel": channel, "ckey": "skills", "url": url,
        "date": date or "unknown", "lang": tr[1] if tr else "en", "kind": tr[2] if tr else "description",
        "distilled_by": "extractive", "ingested": datetime.now().strftime("%Y-%m-%d"),
        "transcript": "", "note": str(note_file), "status": "done",
        "topics": notes["topics"], "chars": len(text)
    }

    ingest.write_note(rec, notes)
    try:
        rendered = note_file.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        rendered = text[:4000]
    _index_into_bot_knowledge(title, channel, url, rendered, clean_skill)
    return rec, "ok"


def process_playlist(playlist_url: str, skill_name: str = "Coding", limit: int = 5):
    """Ingests a YouTube playlist URL (or video URL) and distills its lessons into Atlas's coding/skill memory."""
    _ensure_sys_path()
    import ingest
    pid = extract_playlist_id(playlist_url)
    target_url = f"https://www.youtube.com/playlist?list={pid}" if pid else playlist_url
    results = []
    with ingest.ydl({"extract_flat": "in_playlist", "playlistend": max(1, min(int(limit), 15))}) as y:
        info = y.extract_info(target_url, download=False)
        entries = info.get("entries") if isinstance(info, dict) else None
        if not entries and isinstance(info, dict) and info.get("id"):
            entries = [info]
        for entry in (entries or [])[:limit]:
            vid_id = extract_youtube_id((entry or {}).get("id") or (entry or {}).get("url") or "")
            if not vid_id:
                continue
            rec, st = process_video_for_skill(vid_id, skill_name)
            if st == "ok" and rec:
                results.append(rec)
                _STATUS["processed"] += 1
    return results


def train_app_curriculum(app_or_topic: str, limit: int = 3) -> list[dict]:
    """Find YouTube coding + error-fixing tutorials for a specific app, framework, or playlist topic and feed all data into Atlas."""
    topic = str(app_or_topic or "").strip()
    if not topic:
        return []
    if extract_playlist_id(topic):
        return process_playlist(topic, skill_name="Coding", limit=limit)
    vid_id = extract_youtube_id(topic)
    if vid_id:
        rec, st = process_video_for_skill(vid_id, "Coding")
        return [rec] if st == "ok" and rec else []

    queries = [
        f"{topic} full tutorial build app programming",
        f"{topic} debugging common errors fix tutorial",
    ]
    seen_ids = set()
    ingested = []
    per_query = max(1, (limit + 1) // 2)
    for q in queries:
        for v in search_skill_videos(q, limit=per_query + 1):
            if v["id"] in seen_ids:
                continue
            seen_ids.add(v["id"])
            rec, st = process_video_for_skill(v["id"], f"Coding {topic}")
            if st == "ok" and rec:
                ingested.append(rec)
                _STATUS["processed"] += 1
            if len(ingested) >= limit:
                return ingested
    return ingested


def run_training_step():
    """Runs a single training step from the queue, or cycles to next creator."""
    global _STATUS
    with _LOCK:
        queue = load_queue()

    if queue:
        item = queue[0]
        ttype = item["type"]
        val = item["value"]
        lim = item.get("limit", 2)
        _STATUS["current_target"] = f"{ttype}:{val}"
        _STATUS["state"] = "training"
        _STATUS["last_updated"] = time.time()

        try:
            if ttype == "creator":
                _ensure_sys_path()
                import ingest
                # Ingest channel
                st = ingest.load_state()
                channels = load_channels()
                matched = next((c for c in channels if c["key"] == val or val.lower() in c["name"].lower()), None)
                if matched:
                    class Args:
                        channel = [matched["key"]]
                        limit = lim
                        sort = "popular"
                        pool = 1000
                        min_minutes = 3
                        no_distill = True
                        no_memory = False
                        retry_skipped = False
                        rebuild_index = False
                    ingest.process_channel(matched, st, Args())
                    ingest.rebuild_indexes(st)
                    _STATUS["processed"] += 1
            elif ttype == "playlist":
                process_playlist(val, skill_name=item.get("skill", "Coding"), limit=lim)
            elif ttype == "video":
                vid_id = extract_youtube_id(val)
                if vid_id:
                    rec, st = process_video_for_skill(vid_id, item.get("skill", "Coding"))
                    if st == "ok":
                        _STATUS["processed"] += 1
            elif ttype in ("app", "coding"):
                train_app_curriculum(val, limit=lim)
            elif ttype == "skill":
                vid_id = extract_youtube_id(val)
                if extract_playlist_id(val):
                    process_playlist(val, skill_name=val, limit=lim)
                elif vid_id:
                    rec, st = process_video_for_skill(vid_id, val)
                    if st == "ok":
                        _STATUS["processed"] += 1
                else:
                    vids = search_skill_videos(f"{val} tutorial framework", limit=lim)
                    for v in vids:
                        rec, status = process_video_for_skill(v["id"], val)
                        if status == "ok":
                            _STATUS["processed"] += 1
        except Exception:
            _STATUS["errors"] += 1

        with _LOCK:
            queue = load_queue()
            if queue:
                queue.pop(0)
                save_queue(queue)
        return True

    # Continuous creator progression when queue is empty
    channels = load_channels()
    if not channels:
        _STATUS["state"] = "idle"
        _STATUS["current_target"] = None
        return False

    _ensure_sys_path()
    import ingest
    st = ingest.load_state()

    # Pick the channel with the fewest done videos
    done_counts = {}
    for v in st.get("videos", {}).values():
        if v.get("status") == "done":
            done_counts[v.get("ckey")] = done_counts.get(v.get("ckey"), 0) + 1

    channels_sorted = sorted(channels, key=lambda c: done_counts.get(c["key"], 0))
    target = channels_sorted[0]
    _STATUS["current_target"] = target["name"]
    _STATUS["state"] = "training"
    _STATUS["last_updated"] = time.time()

    class AutoArgs:
        channel = [target["key"]]
        limit = 1
        sort = "popular"
        pool = 1000
        min_minutes = 3
        no_distill = True
        no_memory = False
        retry_skipped = False
        rebuild_index = False

    try:
        ingest.process_channel(target, st, AutoArgs())
        ingest.rebuild_indexes(st)
        _STATUS["processed"] += 1
    except Exception:
        _STATUS["errors"] += 1

    return True


def _trainer_loop(interval=10.0):
    global _RUNNING, _STATUS
    while _RUNNING:
        try:
            run_training_step()
        except Exception:
            pass
        time.sleep(interval)
    _STATUS["state"] = "idle"
    _STATUS["current_target"] = None


def start_training(interval=10.0):
    global _TRAINER_THREAD, _RUNNING, _STATUS
    with _LOCK:
        if _TRAINER_THREAD is not None and _TRAINER_THREAD.is_alive():
            return "Training is already running."
        _RUNNING = True
        _STATUS["state"] = "starting"
        _TRAINER_THREAD = threading.Thread(target=_trainer_loop, args=(interval,), daemon=True, name="AtlasVideoTrainer")
        _TRAINER_THREAD.start()
        return "Started continuous video training in the background."


def stop_training():
    global _RUNNING, _TRAINER_THREAD, _STATUS
    _RUNNING = False
    if _TRAINER_THREAD and _TRAINER_THREAD.is_alive():
        _TRAINER_THREAD.join(timeout=3.0)
    _TRAINER_THREAD = None
    _STATUS["state"] = "stopped"
    return "Training paused."


def get_status() -> dict:
    state_data = {}
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            done = [v for v in st.get("videos", {}).values() if v.get("status") == "done"]
            state_data["total_done"] = len(done)
            by_channel = {}
            for v in done:
                by_channel[v["channel"]] = by_channel.get(v["channel"], 0) + 1
            state_data["by_channel"] = by_channel
        except Exception:
            pass

    total_done = state_data.get("total_done", 0)
    return {
        "running": _RUNNING,
        "worker_state": _STATUS["state"],
        "current_target": _STATUS["current_target"],
        "session_processed": _STATUS["processed"],
        "completed_count": total_done + _STATUS["processed"],
        "total_distilled_videos": total_done,
        "channels_tracked": len(load_channels()),
        "top_channels": sorted(state_data.get("by_channel", {}).items(), key=lambda x: x[1], reverse=True)[:5],
        "queue_length": len(load_queue())
    }

