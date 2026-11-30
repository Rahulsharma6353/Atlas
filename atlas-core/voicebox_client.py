"""Portable local Atlas Voice Cloning & Voicebox speech API (offline CUDA/CPU)."""

import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path

BASE = "http://127.0.0.1:17493"
ATLAS_ROOT = Path(__file__).resolve().parent.parent
VOICE_ROOT = ATLAS_ROOT / "models" / "atlas-voice"
ENGINE_EXE = VOICE_ROOT / "engine" / "voicebox-server-cuda.exe"
DATA_DIR = VOICE_ROOT / "data"
HF_CACHE = VOICE_ROOT / "hf_cache"
CLIPS_DIR = VOICE_ROOT / "clips"
SOURCE_DIR = VOICE_ROOT / "source"
LOGS_DIR = VOICE_ROOT / "logs"

_START_LOCK = threading.Lock()
_LAST_START_ATTEMPT = 0.0
_PROFILE_CACHE = {"ts": 0.0, "items": []}


def health(timeout=1.5):
    """Return engine health JSON if running, else None."""
    try:
        with urllib.request.urlopen(BASE + "/health", timeout=timeout) as response:
            return json.load(response)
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
    with urllib.request.urlopen(BASE + "/profiles", timeout=2) as response:
        items = [{"id": item["id"], "name": item["name"], "language": item.get("language", "")} for item in json.load(response)]
    _PROFILE_CACHE["ts"] = time.monotonic()
    _PROFILE_CACHE["items"] = items
    return items


def _cached_profiles():
    if time.monotonic() - _PROFILE_CACHE["ts"] < 30.0 and _PROFILE_CACHE["items"]:
        return _PROFILE_CACHE["items"]
    try:
        return profiles()
    except Exception:
        return _PROFILE_CACHE["items"]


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
    if health(timeout=1.2) is None:
        if not ensure_voice_engine(wait_seconds=25):
            raise RuntimeError("Portable Atlas voice engine is offline")
    profile_id, target_profile, lang = _select_voice_situation(text, question=question, profile=profile)
    # Fast path: single-request /generate/stream returns WAV directly without /speak + /history polling delay
    if profile_id:
        try:
            stream_payload = {
                "profile_id": profile_id,
                "text": text[:6000],
                "language": lang,
                "engine": "chatterbox",
                "personality": False,
            }
            req = urllib.request.Request(
                BASE + "/generate/stream",
                data=json.dumps(stream_payload).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json", "X-Voicebox-Client-Id": "atlas"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as response:
                wav = response.read()
            if len(wav) > 1000:
                return wav
        except Exception:
            pass

    # Fallback path: /speak + poll /history
    payload = {
        "text": text[:10000],
        "profile": target_profile,
        "engine": "chatterbox",
        "language": lang,
        "personality": False,
    }
    request = urllib.request.Request(
        BASE + "/speak", data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "X-Voicebox-Client-Id": "atlas"})
    with urllib.request.urlopen(request, timeout=15) as response:
        generation = json.load(response)
    generation_id = generation.get("id")
    if not generation_id or not re.fullmatch(r"[a-f0-9-]{36}", generation_id):
        raise RuntimeError("Voice engine did not return a valid generation ID")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with urllib.request.urlopen(BASE + "/history/" + generation_id, timeout=5) as response:
            result = json.load(response)
        if result.get("status") == "completed":
            with urllib.request.urlopen(BASE + "/audio/" + generation_id, timeout=20) as response:
                return response.read()
        if result.get("status") == "failed":
            raise RuntimeError(result.get("error") or "Voice generation failed")
        time.sleep(0.2)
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
