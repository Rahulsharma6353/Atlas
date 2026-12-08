"""Portable local Atlas Voice Cloning & Voicebox speech API (offline CUDA/CPU)."""

import contextlib
import glob
import hashlib
import http.client
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path

try:
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None

BASE = "http://127.0.0.1:17493"
VOICEBOX_HOST = "127.0.0.1"
VOICEBOX_PORT = 17493
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_HTTP_POOL: "queue.LifoQueue[http.client.HTTPConnection]" = queue.LifoQueue(maxsize=6)
_LAST_HEALTHY_TS = 0.0
ATLAS_ROOT = Path(__file__).resolve().parent.parent
VOICE_ROOT = ATLAS_ROOT / "models" / "atlas-voice"
ENGINE_EXE = VOICE_ROOT / "engine" / "voicebox-server-cuda.exe"
DATA_DIR = VOICE_ROOT / "data"
FAST_CACHE_DIR = DATA_DIR / "fast_phrase_cache"
HF_CACHE = VOICE_ROOT / "hf_cache"
CLIPS_DIR = VOICE_ROOT / "clips"
SOURCE_DIR = VOICE_ROOT / "source"
LOGS_DIR = VOICE_ROOT / "logs"

_START_LOCK = threading.Lock()
_WARM_LOCK = threading.Lock()
_INFER_LOCK = threading.Lock()
_WARMED = False
_LAST_START_ATTEMPT = 0.0
_PROFILE_CACHE = {"ts": 0.0, "items": []}


@contextlib.contextmanager
def _voicebox_gpu_mutex():
    """Serialize all TTS generation calls across processes so Chatterbox AlignmentStreamAnalyzer forward hooks never collide."""
    with _INFER_LOCK:
        if _msvcrt is None:
            yield
            return
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        lock_file = DATA_DIR / "voicebox-gpu.lock"
        fh = open(lock_file, "a+b")
        try:
            if lock_file.stat().st_size == 0:
                fh.write(b"0")
                fh.flush()
            deadline = time.monotonic() + 90.0
            locked = False
            while time.monotonic() < deadline:
                try:
                    fh.seek(0)
                    _msvcrt.locking(fh.fileno(), _msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    time.sleep(0.025)
            yield
        finally:
            if locked:
                try:
                    fh.seek(0)
                    _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            fh.close()


def _http_request(method: str, path: str, body: bytes | None = None, headers: dict | None = None, timeout: float = 15.0) -> tuple[int, bytes]:
    """Reuse persistent keep-alive loopback connections to 127.0.0.1:17493 with zero proxy/socket churn."""
    global _LAST_HEALTHY_TS
    hdrs = {"Connection": "keep-alive"}
    if headers:
        hdrs.update(headers)
    if body is not None:
        hdrs["Content-Length"] = str(len(body))
    for attempt in range(2):
        conn = None
        if attempt == 0:
            try:
                conn = _HTTP_POOL.get_nowait()
            except queue.Empty:
                conn = None
        if conn is None:
            conn = http.client.HTTPConnection(VOICEBOX_HOST, VOICEBOX_PORT, timeout=timeout)
        else:
            conn.timeout = timeout
        try:
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            status = resp.status
            if status < 500:
                _LAST_HEALTHY_TS = time.monotonic()
            if resp.will_close:
                conn.close()
            else:
                try:
                    _HTTP_POOL.put_nowait(conn)
                except queue.Full:
                    conn.close()
            return status, data
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            if attempt == 1:
                raise
    raise RuntimeError("Voicebox loopback request failed")


def health(timeout=1.2):
    """Return engine health JSON if running, else None (bypasses Windows proxy lookup)."""
    try:
        status, raw = _http_request("GET", "/health", timeout=timeout)
        if status == 200:
            return json.loads(raw.decode("utf-8"))
        return None
    except Exception:
        return None


def ensure_voice_engine(wait_seconds=0):
    """Ensure the portable offline voice-cloning server inside <Atlas>/models/atlas-voice is running."""
    global _LAST_START_ATTEMPT
    if health(timeout=1.2) is not None:
        return True
    if not ENGINE_EXE.is_file():
        return False
    with _START_LOCK:
        if health(timeout=1.0) is not None:
            return True
        now = time.monotonic()
        if now - _LAST_START_ATTEMPT > 12.0:
            _LAST_START_ATTEMPT = now
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            db_file = DATA_DIR / "voicebox.db"
            seed_sql = DATA_DIR / "voicebox.seed.sql"
            if not db_file.is_file() and seed_sql.is_file():
                import sqlite3
                con = sqlite3.connect(str(db_file))
                try:
                    con.executescript(seed_sql.read_text(encoding="utf-8"))
                    con.commit()
                finally:
                    con.close()
            env = dict(os.environ)
            env["HF_HOME"] = str(HF_CACHE)
            env["HUGGINGFACE_HUB_CACHE"] = str(HF_CACHE / "hub")
            env["TRANSFORMERS_CACHE"] = str(HF_CACHE / "hub")
            env["TORCH_HOME"] = str(VOICE_ROOT / "torch_cache")
            env["HF_HUB_OFFLINE"] = "1" if (HF_CACHE / "hub" / "models--ResembleAI--chatterbox").is_dir() else "0"
            log_file = open(LOGS_DIR / "voice-engine.log", "ab")
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
            try:
                subprocess.Popen(
                    [str(ENGINE_EXE), "--host", "127.0.0.1", "--port", "17493", "--data-dir", str(DATA_DIR)],
                    cwd=str(VOICE_ROOT),
                    env=env,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    creationflags=flags,
                    close_fds=True,
                )
            finally:
                log_file.close()
    if wait_seconds <= 0:
        return False
    deadline = time.monotonic() + float(wait_seconds)
    while time.monotonic() < deadline:
        if health(timeout=1.5) is not None:
            return True
        time.sleep(0.5)
    return False


def profiles():
    status, raw = _http_request("GET", "/profiles", timeout=2.0)
    if status != 200:
        raise RuntimeError(f"Voicebox /profiles HTTP {status}")
    items = [{"id": item["id"], "name": item["name"], "language": item.get("language", "")} for item in json.loads(raw.decode("utf-8"))]
    _PROFILE_CACHE["ts"] = time.monotonic()
    _PROFILE_CACHE["items"] = items
    return items


def _cached_profiles():
    if time.monotonic() - _PROFILE_CACHE["ts"] < 120.0 and _PROFILE_CACHE["items"]:
        return _PROFILE_CACHE["items"]
    try:
        return profiles()
    except Exception:
        return _PROFILE_CACHE["items"]


def _phrase_cache_path(profile_id: str, lang: str, text: str) -> Path | None:
    norm = re.sub(r"\s+", " ", (text or "").strip())
    if not norm or len(norm) > 160:
        return None
    digest = hashlib.sha256(f"{profile_id}|{lang}|{norm}".encode("utf-8")).hexdigest()[:28]
    return FAST_CACHE_DIR / f"{digest}.wav"


_DEVA_CACHE: dict[str, str] = {}
_DEVA_LOCK = threading.Lock()
_ROMAN_HINDI_WORDS = re.compile(
    r"\b(?:kya|hai|hain|nahi|nahin|mera|meri|mere|mujhe|aap|aapka|aapki|aapke|aapko|tum|tumhe|kaise|kyun|kyunki|"
    r"karo|karna|kar|raha|rahi|rahe|gaya|gayi|sakta|sakti|sakte|hoon|hun|ho|tha|thi|the|bhi|abhi|aaj|kal|"
    r"woh|wo|yeh|ye|accha|acha|theek|thik|bilkul|chalo|batao|bolo|dekho|kuch|sab|bahut|bohot|aur|lekin|"
    r"par|pe|mein|ko|ka|ki|ke|se|wala|wali|hamesha|kabhi|matlab|pata|samajh|zaroor|haan|na)\b",
    re.I,
)


def is_roman_hinglish(text: str) -> bool:
    """True for Hindi written in English letters ('Kya aapko pata hai...') that the TTS mispronounces."""
    t = str(text or "")
    if re.search(r"[\u0900-\u097f]", t):
        return False
    words = re.findall(r"[A-Za-z']+", t)
    if len(words) < 2:
        return False
    hits = len(_ROMAN_HINDI_WORDS.findall(t))
    return hits >= 2 and hits / len(words) >= 0.2


def to_devanagari_for_speech(text: str, timeout: float = 4.0) -> str:
    """Convert romanized Hindi/Hinglish to Devanagari for pronunciation (English/tech words stay in English letters)."""
    src = re.sub(r"\s+", " ", str(text or "").strip())
    if not src or not is_roman_hinglish(src):
        return src
    with _DEVA_LOCK:
        if src in _DEVA_CACHE:
            return _DEVA_CACHE[src]
    try:
        body = json.dumps({
            "model": os.environ.get("ATLAS_TRANSLIT_MODEL", "atlas-agent:latest"),
            "messages": [
                {"role": "system", "content": (
                    "Transliterate the user's Hinglish (Hindi written in English letters) into Devanagari script for a text-to-speech engine. "
                    "Keep English words, brand names and technical terms (AI, YouTube, browser, app, agent) in English letters. "
                    "Do not translate, do not add or remove words, keep punctuation. Output ONLY the converted sentence."
                )},
                {"role": "user", "content": "Kya aapko pata hai, main YouTube khol sakta hoon."},
                {"role": "assistant", "content": "क्या आपको पता है, मैं YouTube खोल सकता हूँ।"},
                {"role": "user", "content": src},
            ],
            "think": False,
            "stream": False,
            "keep_alive": "24h",
            "options": {"temperature": 0.0, "num_predict": max(48, min(220, len(src) * 2)), "num_ctx": 8192},
        }).encode("utf-8")
        req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            out = str((json.load(resp).get("message") or {}).get("content") or "").strip()
        out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip().strip("\"'`").splitlines()[0].strip() if out else ""
        deva_chars = len(re.findall(r"[\u0900-\u097f]", out))
        # Accept only a plausible transliteration (mostly Devanagari, similar length)
        if out and deva_chars >= 4 and 0.5 <= len(out) / max(len(src), 1) <= 1.6:
            with _DEVA_LOCK:
                if len(_DEVA_CACHE) > 500:
                    _DEVA_CACHE.clear()
                _DEVA_CACHE[src] = out
            return out
    except Exception:
        pass
    return src


_COMMON_WARM_PHRASES = (
    "Ready.",
    "Listening.",
    "Stopped.",
    "Yes, I can hear you.",
    "Yes, I heard you.",
    "Atlas is here and listening.",
    "Opened YouTube.",
    "Opened Google.",
    "Opened Chrome.",
    "Music is playing now.",
    "Minimized all windows.",
    "Volume increased.",
    "Volume decreased.",
    "Muted.",
    "Unmuted.",
)


def _chatterbox_loaded() -> bool:
    try:
        st, raw = _http_request("GET", "/models/status", timeout=1.5)
        if st == 200:
            models = json.loads(raw.decode("utf-8")).get("models") or []
            return any(m.get("model_name") == "chatterbox-tts" and m.get("loaded") for m in models)
    except Exception:
        pass
    return False


def warm_voice_engine(background: bool = True) -> None:
    """Pre-load the locked Chatterbox T3 CUDA weights into VRAM at startup and pre-populate common fast-cache WAVs."""
    def _worker():
        global _WARMED
        with _WARM_LOCK:
            if _WARMED:
                return
            try:
                if not ensure_voice_engine(wait_seconds=25):
                    return
                _cached_profiles()
                # Force CUDA model weights into VRAM ONLY if chatterbox-tts is not already loaded
                if not _chatterbox_loaded():
                    p_id, _, p_lang = _select_voice_situation("Ready.", question="status")
                    if p_id:
                        with _voicebox_gpu_mutex():
                            if not _chatterbox_loaded():
                                _http_request(
                                    "POST",
                                    "/generate/stream",
                                    body=json.dumps({
                                        "profile_id": p_id,
                                        "text": "Ready.",
                                        "language": p_lang,
                                        "engine": "chatterbox",
                                        "personality": False,
                                        "normalize": False,
                                        "crossfade_ms": 0,
                                    }).encode("utf-8"),
                                    headers={"Content-Type": "application/json", "X-Voicebox-Client-Id": "atlas"},
                                    timeout=45.0,
                                )
                for phrase in _COMMON_WARM_PHRASES:
                    try:
                        generate(phrase, timeout=30, question="status")
                    except Exception:
                        break
                _WARMED = True
            except Exception:
                pass

    if background:
        threading.Thread(target=_worker, daemon=True, name="atlas-voicebox-warmup").start()
    else:
        _worker()


def transcribe(audio, model="turbo"):
    boundary = "atlas-" + uuid.uuid4().hex
    wav = audio.get_wav_data(convert_rate=16000, convert_width=2)
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{model}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"speech.wav\"\r\n"
        "Content-Type: audio/wav\r\n\r\n"
    ).encode() + wav + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(
        BASE + "/transcribe", data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.load(response)["text"].strip()


def language_for(text):
    if re.search(r"[\u0900-\u097f]", text):
        return "hi"
    if re.search(
        r"\b(?:namaste|aap|aapka|aapki|aapke|kaise|kya|hai|hain|nahi|nahin|mera|meri|mere|mujhe|"
        r"karo|karna|karenge|theek|thik|batao|bataiye|bolo|shukriya|dhanyavaad|aaj|kal|abhi|"
        r"hoon|hun|raha|rahi|gaya|gayi|sakta|sakti|dekho|samajh|bilkul|chalo|zaroor)\b",
        text, re.I,
    ):
        return "hi"
    return "en"


_EXPRESSIVE_RE = re.compile(
    r"(?:!|\b(?:wow|awesome|brilliant|amazing|fantastic|congratulations|congrats|extraordinary|"
    r"interesting|welcome back|insane|haha|hey|funny|joke|excited|casual|expressive|energetic|"
    r"shabaash|badhiya|kamaal|zabardast|wah|josh|maza)\b)",
    re.I,
)
_FORCE_HINDI_RE = re.compile(r"\b(?:in hindi|hindi me|hindi mein|hinglish|हिंदी में)\b", re.I)
_FORCE_ENGLISH_RE = re.compile(r"\b(?:in english|english me|english mein)\b", re.I)
_FORCE_CALM_RE = re.compile(r"\b(?:calm|formal|serious|jarvis|professional|brief|short)\b", re.I)
_FORCE_EXPRESSIVE_RE = re.compile(r"\b(?:expressive|energetic|excited|casual|funny|friendly|enthusiastic)\b", re.I)


def _select_voice_situation(text, question="", profile=""):
    """Automatically choose (profile_id, profile_name, language) from the user's request and reply situation."""
    items = _cached_profiles()
    by_lower = {item["name"].lower(): item for item in items}
    by_id = {item["id"]: item for item in items}

    q = (question or "").strip()
    reply = (text or "").strip()

    # Determine language from explicit user request first, then reply text
    if _FORCE_HINDI_RE.search(q):
        lang = "hi"
    elif _FORCE_ENGLISH_RE.search(q):
        lang = "en"
    else:
        lang = language_for(reply)

    # Always auto-adapt unless an explicit non-default UUID was passed directly
    chosen = (profile or "").strip()
    if chosen and chosen.lower() != "auto" and chosen in by_id:
        item = by_id[chosen]
        return item["id"], item["name"], lang
    if chosen and chosen.lower() != "auto" and chosen.lower() in by_lower:
        item = by_lower[chosen.lower()]
        return item["id"], item["name"], lang

    # Situation-aware automatic voice profile selection
    want_expressive = bool(_FORCE_EXPRESSIVE_RE.search(q)) or (
        not _FORCE_CALM_RE.search(q) and bool(_EXPRESSIVE_RE.search(reply))
    )
    if want_expressive and "atlas expressive" in by_lower:
        item = by_lower["atlas expressive"]
        return item["id"], item["name"], lang
    if lang == "en" and "atlas english" in by_lower:
        item = by_lower["atlas english"]
        return item["id"], item["name"], "en"
    if "atlas" in by_lower:
        item = by_lower["atlas"]
        return item["id"], item["name"], lang
    if items:
        return items[0]["id"], items[0]["name"], lang
    return "", "Atlas", lang


def _resolve_profile(profile, lang, text="", question=""):
    """Return resolved profile name for tests and auto-routing."""
    _, name, _ = _select_voice_situation(text, question=question, profile=profile if profile else "")
    if not text and not question and not profile:
        items = _cached_profiles()
        by_lower = {item["name"].lower(): item["name"] for item in items}
        if lang == "en" and "atlas english" in by_lower:
            return by_lower["atlas english"]
        if "atlas" in by_lower:
            return by_lower["atlas"]
    return name


def generate(text, profile="", timeout=120, question=""):
    clean_text = re.sub(r"\s+", " ", (text or "").strip())
    if not clean_text:
        raise ValueError("Empty speech text")
    # Romanized Hinglish is mispronounced by the TTS; speak it from Devanagari (same locked trained voice)
    clean_text = to_devanagari_for_speech(clean_text)
    profile_id, target_profile, lang = _select_voice_situation(clean_text, question=question, profile=profile)
    cache_file = _phrase_cache_path(profile_id or target_profile, lang, clean_text)
    if cache_file is not None and cache_file.is_file():
        try:
            cached_wav = cache_file.read_bytes()
            if len(cached_wav) > 1000:
                return cached_wav
        except OSError:
            pass

    if (time.monotonic() - _LAST_HEALTHY_TS > 30.0) and health(timeout=0.8) is None:
        if not ensure_voice_engine(wait_seconds=25):
            raise RuntimeError("Portable Atlas voice engine is offline")
        profile_id, target_profile, lang = _select_voice_situation(clean_text, question=question, profile=profile)
        cache_file = _phrase_cache_path(profile_id or target_profile, lang, clean_text)

    def _store_cache(wav_bytes: bytes) -> bytes:
        if cache_file is not None and len(wav_bytes) > 1000:
            try:
                FAST_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                existing = sorted(FAST_CACHE_DIR.glob("*.wav"), key=lambda p: p.stat().st_mtime)
                for old in existing[:-400]:
                    old.unlink(missing_ok=True)
                tmp = cache_file.with_suffix(".tmp")
                tmp.write_bytes(wav_bytes)
                tmp.replace(cache_file)
            except OSError:
                pass
        return wav_bytes

    # Fast path: single serialized keep-alive /generate/stream request without normalization/crossfade buffer overhead
    if profile_id:
        stream_body = json.dumps({
            "profile_id": profile_id,
            "text": clean_text[:6000],
            "language": lang,
            "engine": "chatterbox",
            "personality": False,
            "normalize": False,
            "crossfade_ms": 0,
        }).encode("utf-8")
        for attempt in range(2):
            try:
                with _voicebox_gpu_mutex():
                    if cache_file is not None and cache_file.is_file():
                        cached_now = cache_file.read_bytes()
                        if len(cached_now) > 1000:
                            return cached_now
                    status, wav = _http_request(
                        "POST",
                        "/generate/stream",
                        body=stream_body,
                        headers={"Content-Type": "application/json", "X-Voicebox-Client-Id": "atlas"},
                        timeout=float(timeout),
                    )
                if status == 200 and len(wav) > 1000:
                    return _store_cache(wav)
                break
            except Exception:
                if attempt == 0 and ensure_voice_engine(wait_seconds=25):
                    continue
                break

    # Fallback path: /speak + poll /history (also serialized)
    with _voicebox_gpu_mutex():
        payload = {
            "text": clean_text[:10000],
            "profile": target_profile,
            "engine": "chatterbox",
            "language": lang,
            "personality": False,
        }
        request = urllib.request.Request(
            BASE + "/speak", data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-Voicebox-Client-Id": "atlas"})
        with _NO_PROXY_OPENER.open(request, timeout=15) as response:
            generation = json.load(response)
        generation_id = generation.get("id")
        if not generation_id or not re.fullmatch(r"[a-f0-9-]{36}", generation_id):
            raise RuntimeError("Voice engine did not return a valid generation ID")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with _NO_PROXY_OPENER.open(BASE + "/history/" + generation_id, timeout=5) as response:
                result = json.load(response)
            if result.get("status") == "completed":
                with _NO_PROXY_OPENER.open(BASE + "/audio/" + generation_id, timeout=20) as response:
                    return _store_cache(response.read())
            if result.get("status") == "failed":
                raise RuntimeError(result.get("error") or "Voice generation failed")
            time.sleep(0.08)
    raise TimeoutError("Atlas voice engine took too long to generate speech")


def _find_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        matches = glob.glob(str(Path(local_app) / "Microsoft" / "WinGet" / "Packages" / "Gyan.FFmpeg*" / "*" / "bin" / "ffmpeg.exe"))
        if matches:
            return matches[0]
    return None


LOCKED_RESPONSE_VOICE = True


def enroll_clone_clip(audio_bytes, filename="voice_sample.wav", profile_name="Atlas", language="hi", reference_text=""):
    """Atlas's responding TTS voice is permanently locked in the backend."""
    if LOCKED_RESPONSE_VOICE:
        raise PermissionError("Atlas's responding voice is permanently fixed in the backend and cannot be changed.")
    if not ensure_voice_engine(wait_seconds=25):
        raise RuntimeError("Portable Atlas voice engine is not running")
    if not audio_bytes or len(audio_bytes) < 512:
        raise ValueError("Uploaded audio clip is empty")
    SOURCE_DIR.mkdir(parents=True, exist_ok=True)
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename or "sample.wav").stem)[:48] or "sample"
    ext = (Path(filename or "sample.wav").suffix or ".wav").lower()
    if ext not in (".wav", ".mp3", ".m4a", ".ogg", ".flac", ".webm"):
        ext = ".wav"
    saved_src = SOURCE_DIR / f"{safe_stem}_{int(time.time())}{ext}"
    saved_src.write_bytes(audio_bytes)
    wav_path = CLIPS_DIR / f"{safe_stem}_{int(time.time())}.wav"
    ffmpeg = _find_ffmpeg()
    if ffmpeg:
        res = subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-i", str(saved_src), "-t", "20",
             "-af", "loudnorm=I=-18:TP=-1.5:LRA=11", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(wav_path)],
            capture_output=True, timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode != 0 or not wav_path.is_file():
            raise RuntimeError("Could not convert uploaded audio to WAV")
    elif ext == ".wav":
        wav_path.write_bytes(audio_bytes)
    else:
        raise RuntimeError("ffmpeg is required to convert non-WAV audio clips")

    ref = (reference_text or "").strip()
    if not ref:
        ref = "Atlas custom trained speaking voice sample."

    profile_name = (profile_name or "Atlas").strip()[:60] or "Atlas"
    lang = "hi" if str(language or "").lower().startswith("hi") else "en"
    existing = {p["name"].lower(): p for p in profiles()}
    if profile_name.lower() in existing:
        pid = existing[profile_name.lower()]["id"]
    else:
        req = urllib.request.Request(
            BASE + "/profiles",
            data=json.dumps({
                "name": profile_name,
                "description": f"Atlas offline cloned voice ({lang})",
                "language": lang,
                "default_engine": "chatterbox",
            }).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            pid = json.load(r)["id"]

    boundary = "atlas-" + uuid.uuid4().hex
    raw_wav = wav_path.read_bytes()
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="reference_text"\r\n\r\n'
        f"{ref}\r\n"
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{wav_path.name}"\r\n'
        f"Content-Type: audio/wav\r\n\r\n"
    ).encode("utf-8") + raw_wav + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        f"{BASE}/profiles/{pid}/samples",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        sample = json.load(r)
    _PROFILE_CACHE["ts"] = 0.0
    return {
        "ok": True,
        "profile_id": pid,
        "profile_name": profile_name,
        "language": lang,
        "sample_id": sample.get("id", ""),
        "saved_wav": str(wav_path),
    }
