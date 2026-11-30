import asyncio
import json
import os
import re
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus

import httpx
import numpy as np
import pyaudiowpatch as pyaudio
import sounddevice as sd
import speech_recognition as sr
from PIL import Image, ImageGrab
from io import BytesIO
from dotenv import load_dotenv
from google import genai
from google.genai import types


# =========================================================
# LOAD CONFIG
# =========================================================

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

HERMES_API_URL = os.getenv(
    "HERMES_API_URL",
    "http://127.0.0.1:8642/v1/chat/completions",
)

HERMES_API_KEY = os.getenv(
    "HERMES_API_KEY",
    "atlas-voice-local-2026",
)

HERMES_MODEL = os.getenv(
    "HERMES_MODEL",
    "atlas",
)

HERMES_SESSION_KEY = os.getenv(
    "HERMES_SESSION_KEY",
    "atlas-main",
)

# Fresh transcript session per app start, stable long-term identity above.
HERMES_SESSION_ID = os.getenv(
    "HERMES_SESSION_ID",
    f"atlas-voice-{int(time.time())}",
)

HUD_WORKSPACE_API = os.getenv(
    "ATLAS_WORKSPACE_API",
    "http://127.0.0.1:4173/api/workspace",
)


# =========================================================
# HUD CONTROL / WAKE WORD
# =========================================================

WAKE_WORD = os.getenv("WAKE_WORD", "Atlas").strip() or "Atlas"
WAKE_ENABLED = (
    os.getenv("WAKE_ENABLED", "true").strip().lower()
    in {"1", "true", "yes", "on"}
)
WAKE_FOLLOWUP_SECONDS = float(
    os.getenv("WAKE_FOLLOWUP_SECONDS", "12")
)
VOICE_CONTROL_FILE = Path(
    os.getenv(
        "ATLAS_VOICE_CONTROL",
        r"D:\Atlas\voice-live\atlas_voice_control.json",
    )
)
EVENT_PREFIX = "ATLAS_EVENT "
VOICE_STATUS_FILE = Path(
    os.getenv(
        "ATLAS_VOICE_STATUS",
        r"D:\Atlas\voice-live\atlas_voice_status.json",
    )
)
VOICE_STATUS = {
    "updated_at": time.time(),
    "pid": os.getpid(),
    "voice_state": "starting",
    "wake_state": "standby",
    "microphone": "starting",
    "gemini": "connecting",
    "system_audio": "starting",
    "screen": "starting",
    "memory": "ready",
    "last_user": "",
    "last_atlas": "",
    "last_memory": "",
    "last_error": "",
    "events": [],
}


def _write_voice_status():
    try:
        VOICE_STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp = VOICE_STATUS_FILE.with_suffix(".tmp")
        temp.write_text(
            json.dumps(VOICE_STATUS, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(VOICE_STATUS_FILE)
    except Exception:
        pass


def emit_event(event_type: str, **data):
    payload = {
        "type": event_type,
        "ts": time.time(),
        **data,
    }

    VOICE_STATUS["updated_at"] = payload["ts"]
    VOICE_STATUS["pid"] = os.getpid()

    if event_type == "voice_state":
        VOICE_STATUS["voice_state"] = data.get("state", VOICE_STATUS["voice_state"])
    elif event_type == "wake":
        VOICE_STATUS["wake_state"] = data.get("state", VOICE_STATUS["wake_state"])
        if "word" in data:
            VOICE_STATUS["wake_word"] = data["word"]
    elif event_type == "user":
        VOICE_STATUS["last_user"] = data.get("text", "")
    elif event_type == "assistant":
        VOICE_STATUS["last_atlas"] = data.get("text", "")
    elif event_type == "system_audio":
        VOICE_STATUS["system_audio"] = data.get("state", VOICE_STATUS["system_audio"])
        if data.get("text"):
            VOICE_STATUS["last_system_audio"] = data["text"]
    elif event_type == "screen":
        VOICE_STATUS["screen"] = data.get("state", VOICE_STATUS["screen"])
    elif event_type == "memory":
        VOICE_STATUS["memory"] = data.get("state", VOICE_STATUS["memory"])
        if data.get("text"):
            VOICE_STATUS["last_memory"] = data["text"]
        if data.get("note"):
            VOICE_STATUS["last_memory_note"] = data["note"]
    elif event_type == "control":
        for key in ("output_volume", "wake_enabled", "wake_word", "privacy_mode"):
            if key in data:
                VOICE_STATUS[key] = data[key]
    elif event_type == "microphone":
        VOICE_STATUS["microphone"] = data.get("state", VOICE_STATUS["microphone"])
        if data.get("device"):
            VOICE_STATUS["microphone_device"] = data["device"]
    elif event_type == "gemini":
        VOICE_STATUS["gemini"] = data.get("state", VOICE_STATUS["gemini"])
    elif event_type == "error":
        VOICE_STATUS["last_error"] = data.get("message", "")
        VOICE_STATUS["last_error_source"] = data.get("source", "")

    events = VOICE_STATUS.setdefault("events", [])
    events.append(payload)
    if len(events) > 40:
        del events[:-40]

    _write_voice_status()

    print(
        EVENT_PREFIX + json.dumps(payload, ensure_ascii=False),
        flush=True,
    )


def default_runtime_control():
    return {
        "wake_enabled": WAKE_ENABLED,
        "wake_word": WAKE_WORD,
        "followup_seconds": WAKE_FOLLOWUP_SECONDS,
        "output_volume": 82,
        "privacy_mode": False,
    }


def read_runtime_control():
    data = default_runtime_control()
    try:
        if VOICE_CONTROL_FILE.exists():
            loaded = json.loads(
                VOICE_CONTROL_FILE.read_text(encoding="utf-8")
            )
            if isinstance(loaded, dict):
                data.update(loaded)
    except Exception:
        pass
    return data

# Obsidian direct-file memory sync.
OBSIDIAN_VAULT_PATH = Path(
    os.getenv(
        "OBSIDIAN_VAULT_PATH",
        r"D:\Atlas\Obsidian\Vault",
    )
)

ATLAS_MEMORY_DIR = OBSIDIAN_VAULT_PATH / "Atlas"

MEMORY_SYNC_ENABLED = (
    os.getenv("MEMORY_SYNC_ENABLED", "true").strip().lower()
    in {"1", "true", "yes", "on"}
)

# Use the fast local Antigravity bridge only for background classification.
# This never blocks the spoken response.
MEMORY_CLASSIFIER_URL = os.getenv(
    "MEMORY_CLASSIFIER_URL",
    "http://127.0.0.1:11435/v1/chat/completions",
)

MEMORY_CLASSIFIER_MODEL = os.getenv(
    "MEMORY_CLASSIFIER_MODEL",
    "antigravity-gemini-3.8-flash-low",
)

MEMORY_MIN_CONFIDENCE = float(
    os.getenv("MEMORY_MIN_CONFIDENCE", "0.90")
)

if not GEMINI_API_KEY:
    raise RuntimeError(
        "GEMINI_API_KEY missing from D:\\Atlas\\voice-live\\.env"
    )


# =========================================================
# MODELS
# =========================================================

TRANSCRIBE_MODEL = "gemini-3.5-transcribe-live"
VOICE_MODEL = "gemini-3.1-flash-live-preview"


# =========================================================
# AUDIO
# =========================================================

MIC_RATE = 16000
SPEAKER_RATE = 24000
CHANNELS = 1
BLOCK_SIZE = 512


MUTE_MIC_WHILE_ATLAS_SPEAKS = True

# =========================================================
# WINDOWS SYSTEM AUDIO LISTENING
# =========================================================

# This captures the audio currently playing through the default Windows
# speaker/headphone device using WASAPI loopback.
#
# IMPORTANT:
# - System audio NEVER triggers an Atlas reply by itself.
# - System audio is NOT sent to the durable-memory writer.
# - It is kept only in a short rolling transcript buffer.
# - Atlas uses that buffer only when you explicitly ask about what it heard.
SYSTEM_AUDIO_ENABLED = (
    os.getenv("SYSTEM_AUDIO_ENABLED", "true").strip().lower()
    in {"1", "true", "yes", "on"}
)

SYSTEM_AUDIO_CONTEXT_SECONDS = int(
    os.getenv("SYSTEM_AUDIO_CONTEXT_SECONDS", "180")
)

SYSTEM_AUDIO_MAX_TRANSCRIPTS = int(
    os.getenv("SYSTEM_AUDIO_MAX_TRANSCRIPTS", "100")
)

SYSTEM_AUDIO_CHUNK = int(
    os.getenv("SYSTEM_AUDIO_CHUNK", "2048")
)

# Gemini transcription still receives 16 kHz mono PCM.
SYSTEM_TRANSCRIBE_RATE = 16000


# =========================================================
# LIVE SCREEN CONTEXT
# =========================================================

SCREEN_ENABLED = (
    os.getenv("SCREEN_ENABLED", "true").strip().lower()
    in {"1", "true", "yes", "on"}
)

# Gemini Live accepts up to 1 video frame per second.
SCREEN_FPS = min(
    1.0,
    max(0.1, float(os.getenv("SCREEN_FPS", "1.0")))
)

# mss: 1 = primary monitor, 0 = combined virtual desktop.
SCREEN_MONITOR = int(
    os.getenv("SCREEN_MONITOR", "1")
)

SCREEN_MAX_WIDTH = int(
    os.getenv("SCREEN_MAX_WIDTH", "1280")
)

SCREEN_JPEG_QUALITY = int(
    os.getenv("SCREEN_JPEG_QUALITY", "72")
)

SCREEN_QUERY_TIMEOUT = float(
    os.getenv("SCREEN_QUERY_TIMEOUT", "12")
)

SCREEN_MODEL = os.getenv(
    "SCREEN_MODEL",
    "gemini-3.1-flash-live-preview",
)


# =========================================================
# VOICE RESPONSE RULES
# =========================================================

HERMES_VOICE_INSTRUCTION = """
You are Atlas.

This message came from the user's real-time voice interface.

Treat the transcript exactly as if the user typed the same message directly into the normal Hermes Agent chat.

IMPORTANT:
- You are the action agent.
- Actually execute requested actions using your normal Hermes tools.
- Do not output JSON action objects.
- Do not output hud_action.
- Do not send browser requests to the Atlas HUD workspace API.
- Do not call http://127.0.0.1:4173/api/workspace for browser commands.
- For websites, web searches, YouTube, maps, and other web requests, use the normal Hermes computer/browser/system tools just like normal Hermes chat.
- Open web content in the user's normal local Windows browser.
- If the user asks to open an application, file, folder, website, or perform another computer action, actually perform it.
- Never claim success unless the action actually succeeded.

After executing an action, reply with only a short natural confirmation suitable for speech.

For normal questions, answer normally and concisely.

Use relevant Atlas memory and context when useful.
Match Hindi, Hinglish, or English naturally.
""".strip()


VOICE_SYSTEM_PROMPT = """
You are only the speech renderer for Atlas.

Speak the supplied Atlas response naturally and immediately.

STRICT RULES:
- Speak only the supplied response.
- Do not answer the user's question yourself.
- Do not add facts, explanations, greetings, filler, summaries, or suggestions.
- Do not expand the response.
- Preserve names, numbers, amounts, and meaning.
- Match the supplied language naturally.
""".strip()


# =========================================================
# SELECTIVE MEMORY CLASSIFIER
# =========================================================

MEMORY_CLASSIFIER_PROMPT = r"""
You are the selective long-term memory gate for Atlas.

Your job is NOT to answer the user.
Your job is to decide whether the user's latest spoken statement contains
a durable, confirmed, user-originated fact that should be useful in future
conversations.

SAVE only genuine durable information such as:
- confirmed personal preference
- confirmed decision
- durable company/business fact
- pricing/commercial change
- project status change
- workflow/SOP change
- long-term instruction
- stable personal context
- important relationship/entity context
- explicit "remember/save this" instruction
- confirmed technical setup/configuration that will matter later

DO NOT SAVE:
- questions
- requests for rewriting/generation
- temporary commands
- small talk
- brainstorming
- hypotheticals
- uncertain ideas ("maybe", "might", "could", "thinking about")
- calculations
- generic knowledge
- web facts
- assistant/model-generated ideas
- repeated information
- one-off temporary details
- greetings/yes/no/okay/thanks
- secrets or credentials

IMPORTANT:
- Save only what the USER actually stated or confirmed.
- Do not infer a new fact from an assistant answer.
- If the statement is uncertain, do not save.
- If it contains a correction/update, store the NEW current value.
- Never include passwords, API keys, tokens, OTPs, private keys, or secret values.
- You may store a sanitized statement such as "Gemini API key is configured"
  but never the key itself.
- Keep the memory fact short and factual.
- Choose a stable memory_key so future updates replace the same fact.
- Prefer an existing canonical note name when obvious:
  Atlas, Profile, or a clearly named project.
- If no canonical note is obvious, use Memory Inbox.

Return ONLY valid JSON with this exact shape:
{
  "save": true,
  "confidence": 0.0,
  "category": "decision",
  "target_note": "Project Alpha",
  "memory_key": "project_alpha.launch_schedule",
  "fact": "Project Alpha launches on Friday."
}

If it should not be saved, return:
{
  "save": false,
  "confidence": 1.0,
  "category": "none",
  "target_note": "",
  "memory_key": "",
  "fact": ""
}
""".strip()


# =========================================================
# MEMORY HELPERS
# =========================================================

QUESTION_STARTERS = (
    "what ",
    "why ",
    "how ",
    "who ",
    "when ",
    "where ",
    "which ",
    "can ",
    "could ",
    "would ",
    "should ",
    "do ",
    "does ",
    "did ",
    "is ",
    "are ",
    "tell me ",
    "explain ",
    "give me ",
    "rewrite ",
    "translate ",
)

EXPLICIT_MEMORY_SIGNALS = (
    "remember",
    "save this",
    "from now on",
    "we decided",
    "i decided",
    "i prefer",
    "my preference",
    "is now",
    "changed to",
    "update this",
    "keep this in memory",
)

SKIP_UTTERANCES = {
    "yes",
    "yeah",
    "yep",
    "no",
    "nope",
    "ok",
    "okay",
    "thanks",
    "thank you",
    "great",
    "good",
    "nice",
    "sure",
    "done",
}


def compact_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def normalize_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def sanitize_key(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9._-]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("._-")
    return text[:120]


def contains_secret_value(text: str) -> bool:
    patterns = (
        r"\bsk-[A-Za-z0-9_-]{16,}\b",
        r"\bAIza[0-9A-Za-z_-]{20,}\b",
        r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}\b",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        r"\b(?:password|passwd)\s*[:=]\s*\S+",
        r"\botp\s*[:=]?\s*\d{4,8}\b",
    )

    return any(
        re.search(pattern, text, flags=re.IGNORECASE)
        for pattern in patterns
    )


def should_send_to_memory_gate(user_text: str) -> bool:
    """
    Cheap local pre-filter.

    The real save decision is still made by the background classifier.
    This just avoids wasting classifier calls on obvious non-memory turns.
    """
    text = compact_spaces(user_text)
    lower = text.lower()

    if not text:
        return False

    if lower in SKIP_UTTERANCES:
        return False

    if len(text) < 12 and not any(
        signal in lower for signal in EXPLICIT_MEMORY_SIGNALS
    ):
        return False

    if contains_secret_value(text):
        return False

    # Explicit memory/update language always gets classified.
    if any(signal in lower for signal in EXPLICIT_MEMORY_SIGNALS):
        return True

    # Pure questions/requests normally do not contain new durable facts.
    if text.endswith("?"):
        return False

    if any(lower.startswith(prefix) for prefix in QUESTION_STARTERS):
        return False

    # Declarative statements get classified in the background.
    return True


def extract_json_object(text: str):
    if not text:
        return None

    text = text.strip()

    # Remove common Markdown fences if a model ignores JSON-only instruction.
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)

    try:
        return json.loads(text)
    except Exception:
        pass

    match = re.search(r"\{.*\}", text, flags=re.DOTALL)

    if not match:
        return None

    try:
        return json.loads(match.group(0))
    except Exception:
        return None


def resolve_target_note(target_note: str, fact: str) -> Path:
    """
    Resolve only inside the Atlas Obsidian vault folder.

    Unknown targets go to Memory Inbox instead of inventing paths.
    """
    target = normalize_name(target_note)

    fixed = {
        "atlas": ATLAS_MEMORY_DIR / "Atlas.md",
        "profile": ATLAS_MEMORY_DIR / "Profile.md",
        "memory inbox": ATLAS_MEMORY_DIR / "Memory Inbox.md",
        "inbox": ATLAS_MEMORY_DIR / "Memory Inbox.md",
    }

    if target in fixed:
        return fixed[target]

    # Match an existing top-level note by name.
    try:
        for note in ATLAS_MEMORY_DIR.glob("*.md"):
            if normalize_name(note.stem) == target:
                return note
    except Exception:
        pass

    # If classifier target was vague, see if a known filename is explicitly
    # present in the saved fact.
    fact_norm = normalize_name(fact)

    try:
        matches = []

        for note in ATLAS_MEMORY_DIR.glob("*.md"):
            stem = normalize_name(note.stem)

            if len(stem) >= 3 and stem in fact_norm:
                matches.append((len(stem), note))

        if matches:
            matches.sort(reverse=True, key=lambda x: x[0])
            return matches[0][1]
    except Exception:
        pass

    return ATLAS_MEMORY_DIR / "Memory Inbox.md"


AUTO_BEGIN = "<!-- ATLAS-AUTO-MEMORY-BEGIN -->"
AUTO_END = "<!-- ATLAS-AUTO-MEMORY-END -->"


def update_managed_memory_block(
    note_path: Path,
    memory_key: str,
    fact: str,
):
    """
    Safely update one managed fact line inside the canonical Markdown note.

    Same memory_key = replace old fact.
    New memory_key = append new fact.

    This avoids rewriting unrelated human-written content.
    """
    ATLAS_MEMORY_DIR.mkdir(parents=True, exist_ok=True)

    memory_key = sanitize_key(memory_key)
    fact = compact_spaces(fact)

    if not memory_key or not fact:
        return False, "invalid memory"

    # Keep individual memories compact.
    fact = fact[:500]

    if note_path.exists():
        original = note_path.read_text(
            encoding="utf-8",
            errors="ignore",
        )
    else:
        original = f"# {note_path.stem}\n"

    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    new_line = f"- [{memory_key}] {fact} _(updated {now})_"

    if AUTO_BEGIN not in original or AUTO_END not in original:
        if not original.endswith("\n"):
            original += "\n"

        updated = (
            original
            + "\n## Atlas Auto Memory\n\n"
            + AUTO_BEGIN
            + "\n"
            + new_line
            + "\n"
            + AUTO_END
            + "\n"
        )
    else:
        before, rest = original.split(AUTO_BEGIN, 1)
        block, after = rest.split(AUTO_END, 1)

        lines = [
            line
            for line in block.strip("\n").splitlines()
            if line.strip()
        ]

        prefix = f"- [{memory_key}] "
        replaced = False
        new_lines = []

        for line in lines:
            if line.startswith(prefix):
                new_lines.append(new_line)
                replaced = True
            else:
                new_lines.append(line)

        # Exact fact already present under another key? Avoid duplicate content.
        normalized_fact = normalize_name(fact)

        if not replaced:
            duplicate = any(
                normalized_fact
                and normalized_fact in normalize_name(line)
                for line in new_lines
            )

            if not duplicate:
                new_lines.append(new_line)

        updated = (
            before
            + AUTO_BEGIN
            + "\n"
            + "\n".join(new_lines)
            + "\n"
            + AUTO_END
            + after
        )

    note_path.write_text(
        updated,
        encoding="utf-8",
    )

    # Verify disk write.
    verify = note_path.read_text(
        encoding="utf-8",
        errors="ignore",
    )

    if new_line in verify:
        return True, "saved"

    # A duplicate fact may have prevented a new line from being added.
    if memory_key in verify and fact in verify:
        return True, "already current"

    return False, "verification failed"



# =========================================================
# SYSTEM AUDIO HELPERS
# =========================================================

SYSTEM_AUDIO_QUERY_TRIGGERS = (
    "what did they say",
    "what did he say",
    "what did she say",
    "what are they saying",
    "what is he saying",
    "what is she saying",
    "what was said",
    "what were they talking about",
    "what is playing",
    "what's playing",
    "what did you hear",
    "what have you heard",
    "summarize what you heard",
    "summarise what you heard",
    "summarize the audio",
    "summarise the audio",
    "summarize the video",
    "summarise the video",
    "system audio",
    "computer audio",
    "speaker audio",
    "meeting audio",
    "call audio",
)

SILENT_LISTEN_COMMANDS = (
    "listen to this",
    "just listen",
    "listen only",
    "listen to the system audio",
    "listen to system audio",
    "start listening",
)


def resample_system_pcm16(
    raw: bytes,
    input_rate: int,
    channels: int,
    output_rate: int = SYSTEM_TRANSCRIBE_RATE,
) -> bytes:
    """Convert native WASAPI PCM16 to mono 16 kHz PCM16."""
    if not raw:
        return b""

    samples = np.frombuffer(raw, dtype=np.int16)

    if channels > 1:
        usable = (samples.size // channels) * channels
        if usable <= 0:
            return b""
        samples = samples[:usable].reshape(-1, channels)
        mono = samples.astype(np.float32).mean(axis=1)
    else:
        mono = samples.astype(np.float32)

    if mono.size == 0:
        return b""

    if input_rate != output_rate:
        out_len = max(
            1,
            int(round(mono.size * output_rate / input_rate)),
        )

        old_x = np.arange(mono.size, dtype=np.float32)
        new_x = np.linspace(
            0,
            mono.size - 1,
            out_len,
            dtype=np.float32,
        )

        mono = np.interp(
            new_x,
            old_x,
            mono,
        )

    mono = np.clip(
        mono,
        -32768,
        32767,
    ).astype(np.int16)

    return mono.tobytes()


def is_silent_listen_command(text: str) -> bool:
    value = compact_spaces(text).lower().rstrip(".!?")
    return any(
        value == command
        or value.startswith(command + " ")
        for command in SILENT_LISTEN_COMMANDS
    )


def asks_about_system_audio(text: str) -> bool:
    value = compact_spaces(text).lower()
    return any(
        trigger in value
        for trigger in SYSTEM_AUDIO_QUERY_TRIGGERS
    )



# =========================================================
# SCREEN HELPERS
# =========================================================

SCREEN_QUERY_TRIGGERS = (
    "what is on my screen",
    "what's on my screen",
    "whats on my screen",
    "what do you see",
    "can you see my screen",
    "look at my screen",
    "look at this",
    "check my screen",
    "read this error",
    "read the error",
    "what does this error say",
    "what button should i click",
    "where should i click",
    "what should i click",
    "what am i looking at",
    "what is this on screen",
    "what's this on screen",
    "summarize my screen",
    "summarise my screen",
    "explain what is on my screen",
    "help me with this screen",
)

SILENT_SCREEN_COMMANDS = (
    "watch my screen",
    "just watch my screen",
    "look at my screen and wait",
    "watch this",
)


def asks_about_screen(text: str) -> bool:
    value = compact_spaces(text).lower()
    return any(
        trigger in value
        for trigger in SCREEN_QUERY_TRIGGERS
    )


def is_silent_screen_command(text: str) -> bool:
    value = compact_spaces(text).lower().rstrip(".!?")
    return any(
        value == command
        or value.startswith(command + " ")
        for command in SILENT_SCREEN_COMMANDS
    )


def capture_screen_jpeg(
    monitor_index: int,
    max_width: int,
    quality: int,
) -> bytes:
    """
    Stable Windows screen capture for the live observer.

    PIL ImageGrab avoids repeatedly creating MSS native capture handles from
    asyncio worker threads, which can cause Windows access-violation crashes.
    SCREEN_MONITOR=0 captures the full virtual desktop; otherwise the primary
    screen is captured.
    """
    all_screens = monitor_index == 0

    image = ImageGrab.grab(
        all_screens=all_screens,
        include_layered_windows=True,
    ).convert("RGB")

    if max_width > 0 and image.width > max_width:
        ratio = max_width / image.width
        image = image.resize(
            (
                max_width,
                max(1, int(image.height * ratio)),
            ),
            Image.Resampling.LANCZOS,
        )

    buffer = BytesIO()
    image.save(
        buffer,
        format="JPEG",
        quality=max(40, min(95, quality)),
        optimize=True,
    )
    return buffer.getvalue()



# =========================================================
# WAKE WORD HELPERS
# =========================================================


def extract_wake_command(text: str, wake_word: str):
    """Return (heard_wake_word, command_after_wake_word)."""
    if not text:
        return False, ""

    pattern = re.compile(
        r"\b" + re.escape(wake_word) + r"\b",
        flags=re.IGNORECASE,
    )
    match = pattern.search(text)

    if not match:
        return False, ""

    command = text[match.end():].strip(" ,.!?:;-\t\n")
    return True, command


# =========================================================
# ADAPTIVE HUD BROWSER COMMANDS
# =========================================================

_BROWSER_CLOSE_PHRASES = {
    "close", "closed", "close it", "close browser", "close the browser",
    "close workspace", "close the workspace", "browser band karo",
    "browser bandh karo", "window band karo", "window bandh karo",
    "video band karo", "video bandh karo", "youtube band karo",
    "youtube bandh karo",
}

_SITE_ALIASES = {
    "google": "https://www.google.com/",
    "youtube": "https://www.youtube.com/",
    "gmail": "https://mail.google.com/",
    "google drive": "https://drive.google.com/",
    "drive": "https://drive.google.com/",
    "google docs": "https://docs.google.com/",
    "docs": "https://docs.google.com/",
    "google calendar": "https://calendar.google.com/",
    "calendar": "https://calendar.google.com/",
    "github": "https://github.com/",
    "reddit": "https://www.reddit.com/",
    "instagram": "https://www.instagram.com/",
    "facebook": "https://www.facebook.com/",
    "linkedin": "https://www.linkedin.com/",
    "twitter": "https://x.com/",
    "x": "https://x.com/",
    "canva": "https://www.canva.com/",
    "chatgpt": "https://chatgpt.com/",
}


def _looks_like_domain(value: str) -> bool:
    return bool(re.match(
        r"^(?:www\.)?[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:[/:?#].*)?$",
        value.strip(),
        flags=re.IGNORECASE,
    ))


def _browser_url_for_target(target: str):
    raw = compact_spaces(target or "").strip(" .!?,:;\t\n")
    lower = raw.lower()
    if not raw:
        return "https://www.google.com/", "browser", "Browser"
    if lower in _SITE_ALIASES:
        mode = "docs" if lower in {"google docs", "docs", "google drive", "drive"} else "browser"
        return _SITE_ALIASES[lower], mode, raw
    if re.match(r"^https?://", raw, flags=re.IGNORECASE):
        return raw, "browser", raw
    if _looks_like_domain(raw):
        return "https://" + raw, "browser", raw
    return "https://www.google.com/search?q=" + quote_plus(raw), "search", raw


def parse_browser_command(text: str):
    """Map direct voice commands to the adaptive HUD browser."""
    value = compact_spaces(text or "").strip(" .!?,:;-\t\n")
    lower = value.lower()
    if not value:
        return None

    if lower in _BROWSER_CLOSE_PHRASES:
        return {"action": "close"}
    if lower in {"back", "go back", "browser back", "previous page"}:
        return {"action": "back"}
    if lower in {"forward", "go forward", "browser forward", "next page"}:
        return {"action": "forward"}
    if lower in {"refresh", "reload", "refresh page", "reload page"}:
        return {"action": "reload"}
    if lower in {"stop loading", "stop page"}:
        return {"action": "stop"}

    # YouTube playback gets a real media workspace and resolves the first result.
    yt_patterns = (
        r"^(?:play|start)\s+(.+?)\s+(?:on\s+)?youtube$",
        r"^(?:play|start)\s+youtube\s+(.+)$",
        r"^youtube\s+(?:play\s+)?(.+)$",
        r"^(.+?)\s+youtube\s+(?:pe|par)\s+(?:play|chalao|chala do)$",
        r"^youtube\s+(?:pe|par)\s+(.+?)\s+(?:play|chalao|chala do)$",
    )
    for pattern in yt_patterns:
        match = re.match(pattern, value, flags=re.IGNORECASE)
        if match:
            query = compact_spaces(match.group(1))
            return {"action": "open", "youtube_query": query, "mode": "media", "title": query}

    map_patterns = (
        r"^(?:show|open|find)\s+(.+?)\s+(?:on|in)\s+(?:google\s+)?maps?$",
        r"^(?:map|maps)\s+(.+)$",
    )
    for pattern in map_patterns:
        match = re.match(pattern, value, flags=re.IGNORECASE)
        if match:
            query = compact_spaces(match.group(1))
            return {
                "action": "open",
                "url": "https://www.google.com/maps/search/" + quote_plus(query),
                "mode": "map",
                "title": query,
            }

    search_patterns = (
        r"^(?:search|google|look up|lookup|find on web|search the web for)\s+(.+)$",
        r"^(?:search|find)\s+(.+?)\s+(?:on|in)\s+(?:google|the web|browser)$",
    )
    for pattern in search_patterns:
        match = re.match(pattern, value, flags=re.IGNORECASE)
        if match:
            query = compact_spaces(match.group(1))
            return {
                "action": "open",
                "url": "https://www.google.com/search?q=" + quote_plus(query),
                "mode": "search",
                "title": query,
            }

    if lower in {"open browser", "open the browser", "browser", "show browser"}:
        return {"action": "open", "url": "https://www.google.com/", "mode": "browser", "title": "Browser"}

    open_match = re.match(
        r"^(?:open|go to|visit|browse|browse to|show me)\s+(.+)$",
        value,
        flags=re.IGNORECASE,
    )
    if open_match:
        target = compact_spaces(open_match.group(1))
        url, mode, title = _browser_url_for_target(target)
        return {"action": "open", "url": url, "mode": mode, "title": title}

    # A spoken literal URL/domain is also treated as a browser request.
    if re.match(r"^https?://", value, flags=re.IGNORECASE) or _looks_like_domain(value):
        url, mode, title = _browser_url_for_target(value)
        return {"action": "open", "url": url, "mode": mode, "title": title}

    return None


def _youtube_search_sync(query: str):
    """Resolve first YouTube result. Falls back cleanly when yt-dlp is unavailable."""
    try:
        import yt_dlp
        options = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": "in_playlist",
            "playlistend": 1,
            "noplaylist": True,
            "socket_timeout": 8,
        }
        with yt_dlp.YoutubeDL(options) as ydl:
            result = ydl.extract_info(f"ytsearch1:{query}", download=False)
        entries = (result or {}).get("entries") or []
        item = entries[0] if entries else None
        video_id = str((item or {}).get("id") or "").strip()
        title = compact_spaces(str((item or {}).get("title") or query))
        if video_id:
            return {
                "url": f"https://www.youtube.com/watch?v={video_id}&autoplay=1",
                "title": title[:180],
            }
    except Exception:
        pass
    return {
        "url": "https://www.youtube.com/results?search_query=" + quote_plus(query),
        "title": query[:180],
    }


# =========================================================
# MAIN
# =========================================================

class AtlasVoice:
    def __init__(self):
        self.loop = None

        self.transcribe_session = None
        self.system_transcribe_session = None
        self.screen_session = None
        self.voice_session = None

        self.mic_queue = asyncio.Queue(maxsize=30)
        self.system_audio_queue = asyncio.Queue(maxsize=30)
        self.user_turn_queue = asyncio.Queue(maxsize=10)
        self.speech_request_queue = asyncio.Queue(maxsize=10)

        # Selective memory runs independently after the answer path.
        self.memory_queue = asyncio.Queue(maxsize=30)

        self.speaker_queue = asyncio.Queue(maxsize=200)

        self.voice_turn_complete = asyncio.Event()
        self.assistant_speaking = False

        self.last_transcript = ""
        self.last_transcript_time = 0.0

        self.last_system_transcript = ""
        self.last_system_transcript_time = 0.0
        self.system_audio_history = deque(
            maxlen=SYSTEM_AUDIO_MAX_TRANSCRIPTS
        )

        self.screen_query_lock = asyncio.Lock()
        self.screen_query_active = False
        self.screen_query_text_parts = []
        self.screen_query_complete = asyncio.Event()
        self.latest_screen_frame_time = 0.0

        self.runtime_control = read_runtime_control()
        self.wake_active_until = 0.0
        self.last_control_mtime = 0.0

        self.http = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=5.0,
                read=120.0,
                write=15.0,
                pool=5.0,
            ),
            limits=httpx.Limits(
                max_keepalive_connections=5,
                max_connections=10,
            ),
        )

        self.memory_http = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=3.0,
                read=30.0,
                write=10.0,
                pool=3.0,
            ),
            limits=httpx.Limits(
                max_keepalive_connections=3,
                max_connections=5,
            ),
        )

    # =====================================================
    # HUD CONTROL
    # =====================================================

    def control_value(self, key, default=None):
        return self.runtime_control.get(key, default)

    async def control_watcher_loop(self):
        emit_event(
            "control",
            wake_enabled=bool(self.control_value("wake_enabled", True)),
            wake_word=str(self.control_value("wake_word", WAKE_WORD)),
            output_volume=int(self.control_value("output_volume", 82)),
            privacy_mode=bool(self.control_value("privacy_mode", False)),
        )

        while True:
            try:
                if VOICE_CONTROL_FILE.exists():
                    mtime = VOICE_CONTROL_FILE.stat().st_mtime
                    if mtime != self.last_control_mtime:
                        self.last_control_mtime = mtime
                        self.runtime_control = read_runtime_control()
                        emit_event(
                            "control",
                            wake_enabled=bool(self.control_value("wake_enabled", True)),
                            wake_word=str(self.control_value("wake_word", WAKE_WORD)),
                            output_volume=int(self.control_value("output_volume", 82)),
                            privacy_mode=bool(self.control_value("privacy_mode", False)),
                        )
            except Exception as error:
                emit_event("error", source="control", message=str(error))

            await asyncio.sleep(0.35)

    # =====================================================
    # MICROPHONE
    # =====================================================

    def microphone_callback(self, indata, frames, time_info, status):
        if status:
            print(f"[MIC] {status}")

        if MUTE_MIC_WHILE_ATLAS_SPEAKS and self.assistant_speaking:
            return

        audio = bytes(indata)

        if self.loop:
            self.loop.call_soon_threadsafe(
                self.queue_microphone_audio,
                audio,
            )

    def queue_microphone_audio(self, audio):
        if not self.mic_queue.full():
            self.mic_queue.put_nowait(audio)

    async def microphone_loop(self):
        recognizer = sr.Recognizer()
        recognizer.energy_threshold = 300
        recognizer.dynamic_energy_threshold = True
        recognizer.pause_threshold = 0.8

        device_index = None
        try:
            target_name = PREFERRED_MIC.lower()
            for i, name in enumerate(sr.Microphone.list_microphone_names()):
                if target_name and target_name in name.lower():
                    device_index = i
                    break
        except Exception:
            device_index = None

        print(f"Microphone: Google Voice API ready on device #{device_index}")
        emit_event("microphone", state="ready")

        loop = asyncio.get_running_loop()

        def _listen_sync():
            with sr.Microphone(device_index=device_index, sample_rate=16000) as source:
                recognizer.adjust_for_ambient_noise(source, duration=0.5)
                while True:
                    try:
                        audio = recognizer.listen(source, phrase_time_limit=10, timeout=5)
                        text = recognizer.recognize_google(audio, language="en-IN")
                        if text:
                            asyncio.run_coroutine_threadsafe(self.user_turn_queue.put(text), loop)
                    except sr.WaitTimeoutError:
                        continue
                    except sr.UnknownValueError:
                        continue
                    except Exception:
                        time.sleep(0.5)

        await asyncio.to_thread(_listen_sync)

    async def old_microphone_loop(self):
        pass

    # =====================================================
    # LIVE TRANSCRIPTION
    # =====================================================

    async def transcription_receive_loop(self):
        emit_event(
            "wake",
            state="standby",
            word=str(self.control_value("wake_word", WAKE_WORD)),
        )

        while True:
            async for response in self.transcribe_session.receive():
                content = response.server_content

                if not content:
                    continue

                interim = getattr(
                    content,
                    "interim_input_transcription",
                    None,
                )

                if interim and interim.text:
                    print(
                        "\\rYOU ... " + interim.text[:120],
                        end="",
                        flush=True,
                    )

                final = content.input_transcription

                if not final or not final.text:
                    continue

                transcript = final.text.strip()

                if not transcript:
                    continue

                now = time.time()

                if (
                    transcript == self.last_transcript
                    and now - self.last_transcript_time < 2.0
                ):
                    continue

                self.last_transcript = transcript
                self.last_transcript_time = now

                print()
                print(f"\\nYOU: {transcript}")

                wake_enabled = bool(
                    self.control_value("wake_enabled", True)
                )
                wake_word = str(
                    self.control_value("wake_word", WAKE_WORD)
                ).strip() or WAKE_WORD
                followup_seconds = float(
                    self.control_value(
                        "followup_seconds",
                        WAKE_FOLLOWUP_SECONDS,
                    )
                )

                accepted = transcript

                if wake_enabled:
                    heard_wake, after = extract_wake_command(
                        transcript,
                        wake_word,
                    )

                    if heard_wake:
                        self.wake_active_until = now + followup_seconds
                        emit_event(
                            "wake",
                            state="awake",
                            word=wake_word,
                        )

                        # Saying only "Atlas" opens the follow-up window.
                        if not after:
                            emit_event(
                                "voice_state",
                                state="listening",
                            )
                            continue

                        accepted = after

                    elif now < self.wake_active_until:
                        accepted = transcript

                    else:
                        emit_event(
                            "wake",
                            state="standby",
                            word=wake_word,
                        )
                        continue

                # Explicit sleep phrase closes the follow-up window.
                lowered = accepted.lower().strip(" .!?")
                if lowered in {
                    "stop listening",
                    "go to sleep",
                    "sleep",
                    "stand by",
                    "standby",
                }:
                    self.wake_active_until = 0.0
                    emit_event(
                        "wake",
                        state="standby",
                        word=wake_word,
                    )
                    continue

                self.wake_active_until = now + followup_seconds
                emit_event("user", text=accepted)
                emit_event("voice_state", state="thinking")

                await self.user_turn_queue.put(accepted)

    # =====================================================
    # SYSTEM AUDIO: WINDOWS WASAPI LOOPBACK
    # =====================================================

    async def system_audio_capture_loop(self):
        if not SYSTEM_AUDIO_ENABLED:
            print("System audio: OFF")
            emit_event("system_audio", state="off")
            while True:
                await asyncio.sleep(3600)

        try:
            with pyaudio.PyAudio() as audio:
                device = audio.get_default_wasapi_loopback()

                device_index = int(device["index"])
                input_rate = int(device["defaultSampleRate"])
                channels = int(device["maxInputChannels"])

                if channels < 1:
                    channels = 2

                print(
                    "System audio: READY "
                    f"({device.get('name', 'default output')}, "
                    f"{input_rate} Hz, {channels} ch)"
                )
                emit_event("system_audio", state="ready")

                with audio.open(
                    format=pyaudio.paInt16,
                    channels=channels,
                    rate=input_rate,
                    input=True,
                    input_device_index=device_index,
                    frames_per_buffer=SYSTEM_AUDIO_CHUNK,
                ) as stream:

                    while True:
                        if bool(self.control_value("privacy_mode", False)):
                            await asyncio.sleep(0.25)
                            continue

                        raw = await asyncio.to_thread(
                            stream.read,
                            SYSTEM_AUDIO_CHUNK,
                            exception_on_overflow=False,
                        )

                        # Do not transcribe Atlas's own spoken output.
                        if self.assistant_speaking:
                            continue

                        pcm = await asyncio.to_thread(
                            resample_system_pcm16,
                            raw,
                            input_rate,
                            channels,
                            SYSTEM_TRANSCRIBE_RATE,
                        )

                        if pcm and not self.system_audio_queue.full():
                            await self.system_audio_queue.put(pcm)

        except Exception as error:
            print(f"System audio: ERROR: {error}")
            emit_event("system_audio", state="error")
            emit_event("error", source="system_audio", message=str(error))
            print(
                "System audio listening is disabled for this run. "
                "Microphone voice still works."
            )

            while True:
                await asyncio.sleep(3600)

    async def system_audio_send_loop(self):
        if not SYSTEM_AUDIO_ENABLED:
            while True:
                await asyncio.sleep(3600)

        while True:
            audio = await self.system_audio_queue.get()

            await self.system_transcribe_session.send_realtime_input(
                audio=types.Blob(
                    data=audio,
                    mime_type=(
                        f"audio/pcm;rate={SYSTEM_TRANSCRIBE_RATE}"
                    ),
                )
            )

    async def system_transcription_receive_loop(self):
        if not SYSTEM_AUDIO_ENABLED:
            while True:
                await asyncio.sleep(3600)

        while True:
            async for response in self.system_transcribe_session.receive():
                content = response.server_content

                if not content:
                    continue

                final = content.input_transcription

                if not final or not final.text:
                    continue

                transcript = compact_spaces(final.text)

                if not transcript:
                    continue

                now = time.time()

                if (
                    transcript == self.last_system_transcript
                    and now - self.last_system_transcript_time < 2.0
                ):
                    continue

                self.last_system_transcript = transcript
                self.last_system_transcript_time = now

                # IMPORTANT:
                # This does not trigger Hermes, does not trigger speech,
                # and does not enter the durable-memory queue.
                self.system_audio_history.append(
                    (now, transcript)
                )

                print(f"\n[SYSTEM HEARD]: {transcript}")
                emit_event(
                    "system_audio",
                    state="hearing",
                    text=transcript,
                )

    def recent_system_audio_context(self) -> str:
        cutoff = time.time() - SYSTEM_AUDIO_CONTEXT_SECONDS

        lines = [
            transcript
            for timestamp, transcript in self.system_audio_history
            if timestamp >= cutoff
        ]

        if not lines:
            return ""

        # Avoid sending an unbounded transcript into Hermes.
        text = "\n".join(lines)

        if len(text) > 6000:
            text = text[-6000:]

        return text

    # =====================================================
    # LIVE SCREEN: SILENT VISUAL CONTEXT
    # =====================================================

    async def screen_capture_loop(self):
        if not SCREEN_ENABLED:
            print("Screen: OFF")
            emit_event("screen", state="off")
            while True:
                await asyncio.sleep(3600)

        interval = 1.0 / SCREEN_FPS

        print(
            f"Screen: READY (silent live view, {SCREEN_FPS:.1f} FPS)"
        )
        emit_event("screen", state="ready")

        while True:
            started = time.perf_counter()

            if bool(self.control_value("privacy_mode", False)):
                await asyncio.sleep(0.5)
                continue

            try:
                frame = await asyncio.to_thread(
                    capture_screen_jpeg,
                    SCREEN_MONITOR,
                    SCREEN_MAX_WIDTH,
                    SCREEN_JPEG_QUALITY,
                )

                if frame:
                    await self.screen_session.send_realtime_input(
                        video=types.Blob(
                            data=frame,
                            mime_type="image/jpeg",
                        )
                    )

                    self.latest_screen_frame_time = time.time()

            except Exception as error:
                print(f"Screen capture error: {error}")
                emit_event("screen", state="error")
                emit_event("error", source="screen", message=str(error))
                await asyncio.sleep(2.0)

            elapsed = time.perf_counter() - started

            await asyncio.sleep(
                max(0.01, interval - elapsed)
            )

    async def screen_receive_loop(self):
        if not SCREEN_ENABLED:
            while True:
                await asyncio.sleep(3600)

        while True:
            async for response in self.screen_session.receive():
                content = response.server_content

                if not content:
                    continue

                transcript = content.output_transcription

                if (
                    self.screen_query_active
                    and transcript
                    and transcript.text
                ):
                    self.screen_query_text_parts.append(
                        transcript.text
                    )

                if (
                    self.screen_query_active
                    and content.turn_complete
                ):
                    self.screen_query_complete.set()

    async def query_screen(self, user_question: str) -> str:
        if not SCREEN_ENABLED or not self.screen_session:
            return "Live screen access is not enabled."

        async with self.screen_query_lock:
            self.screen_query_text_parts.clear()
            self.screen_query_complete.clear()
            self.screen_query_active = True

            prompt = (
                "Use the live screen frames you are currently seeing. "
                "Answer only from visible information. Be concise and "
                "accurate. If something is not clearly visible, say so. "
                "Do not infer hidden UI state.\\n\\nQuestion: "
                + user_question
            )

            try:
                await self.screen_session.send_realtime_input(
                    text=prompt
                )

                await asyncio.wait_for(
                    self.screen_query_complete.wait(),
                    timeout=SCREEN_QUERY_TIMEOUT,
                )

            except asyncio.TimeoutError:
                return "The live screen observer did not answer in time."

            except Exception as error:
                return f"Live screen observer error: {error}"

            finally:
                self.screen_query_active = False

            result = compact_spaces(
                "".join(self.screen_query_text_parts)
            )

            if not result:
                return "I could not read enough from the current screen."

            return result[:5000]

    # =====================================================
    # HERMES / ATLAS ANSWER PATH
    # =====================================================

    async def ask_hermes(self, user_text, screen_context=None):
        started = time.perf_counter()
        print("ATLAS: thinking...")

        headers = {
            "Authorization": f"Bearer {HERMES_API_KEY}",
            "Content-Type": "application/json",
            "X-Hermes-Session-Id": HERMES_SESSION_ID,
            "X-Hermes-Session-Key": HERMES_SESSION_KEY,
        }

        effective_user_text = user_text

        if asks_about_system_audio(user_text):
            heard = self.recent_system_audio_context()

            if heard:
                effective_user_text = (
                    user_text
                    + "\n\nRECENT SYSTEM AUDIO TRANSCRIPT "
                    + "(silent listening context only):\n"
                    + heard
                )
            else:
                effective_user_text = (
                    user_text
                    + "\n\nNo recent system-audio speech "
                    + "has been captured."
                )

        if screen_context:
            effective_user_text += (
                "\n\nCURRENT LIVE SCREEN OBSERVATION "
                "(visual context only):\n"
                + screen_context
            )

        payload = {
            "model": HERMES_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": HERMES_VOICE_INSTRUCTION,
                },
                {
                    "role": "user",
                    "content": effective_user_text,
                },
            ],
            "stream": False,
        }

        try:
            response = await self.http.post(
                HERMES_API_URL,
                headers=headers,
                json=payload,
            )

            response.raise_for_status()
            data = response.json()

            answer = data["choices"][0]["message"]["content"]

            if not answer:
                answer = "I didn't get a usable response."

            elapsed = time.perf_counter() - started
            print(f"ATLAS: ready in {elapsed:.2f}s")
            emit_event(
                "voice_state",
                state="responding",
                latency_s=round(elapsed, 2),
            )

            return str(answer).strip()

        except httpx.HTTPStatusError as error:
            elapsed = time.perf_counter() - started

            print(
                f"HERMES HTTP ERROR after {elapsed:.2f}s: "
                f"{error.response.status_code}"
            )
            print(error.response.text[:500])

            return "My Atlas backend returned an error."

        except Exception as error:
            elapsed = time.perf_counter() - started

            print(
                f"HERMES ERROR after {elapsed:.2f}s: {error}"
            )

            return "My Atlas backend connection failed."

    def parse_hermes_envelope(self, raw_answer):
        """Parse Hermes' final JSON envelope. Plain text remains a safe fallback."""
        text = str(raw_answer or "").strip()
        if not text:
            return "", None

        cleaned = text
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
            cleaned = re.sub(r"\s*```$", "", cleaned)
            cleaned = cleaned.strip()

        candidates = [cleaned]
        first = cleaned.find("{")
        last = cleaned.rfind("}")
        if first >= 0 and last > first:
            candidates.append(cleaned[first:last + 1])

        for candidate in candidates:
            try:
                obj = json.loads(candidate)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            speech = compact_spaces(str(obj.get("speech") or ""))
            action = obj.get("hud_action")
            if action is not None and not isinstance(action, dict):
                action = None
            return speech, action

        # Compatibility fallback if Hermes ever returns ordinary prose.
        return compact_spaces(text), None

    async def execute_hermes_hud_action(self, action):
        """Execute only the HUD action that Hermes explicitly selected."""
        if not isinstance(action, dict):
            return True

        command = dict(action)
        verb = str(command.get("action") or "").strip().lower()
        allowed = {"open", "close", "back", "forward", "reload", "stop", "home"}
        if verb not in allowed:
            raise ValueError(f"Unsupported Hermes HUD action: {verb!r}")

        command["action"] = verb

        if verb == "open":
            youtube_query = compact_spaces(str(command.get("youtube_query") or ""))
            web_query = compact_spaces(str(command.get("query") or ""))
            target = compact_spaces(str(command.get("target") or ""))
            url = str(command.get("url") or "").strip()

            if youtube_query:
                result = await asyncio.wait_for(
                    asyncio.to_thread(_youtube_search_sync, youtube_query),
                    timeout=15.0,
                )
                command["url"] = result["url"]
                command["title"] = command.get("title") or result["title"]
                command["mode"] = command.get("mode") or "media"
            elif web_query:
                command["url"] = "https://www.google.com/search?q=" + quote_plus(web_query)
                command["title"] = command.get("title") or web_query[:180]
                command["mode"] = command.get("mode") or "search"
            elif not url and target:
                resolved_url, resolved_mode, resolved_title = _browser_url_for_target(target)
                command["url"] = resolved_url
                command["mode"] = command.get("mode") or resolved_mode
                command["title"] = command.get("title") or resolved_title
            elif not url:
                command["url"] = "https://www.google.com/"
                command["mode"] = command.get("mode") or "browser"
                command["title"] = command.get("title") or "Browser"

            command.pop("youtube_query", None)
            command.pop("query", None)
            command.pop("target", None)

        response = await self.http.post(
            HUD_WORKSPACE_API,
            json=command,
            timeout=8.0,
        )
        response.raise_for_status()
        emit_event(
            "hud_action",
            action=verb,
            mode=command.get("mode", ""),
            title=command.get("title", ""),
        )
        return True

    async def hermes_worker(self):
        while True:
            transcript = await self.user_turn_queue.get()

            # Fast Laya action routing
            browser_action = parse_browser_command(transcript)
            if browser_action:
                try:
                    await self.execute_hermes_hud_action(browser_action)
                    action_name = browser_action.get('action', 'action')
                    title = browser_action.get('title', '')
                    speech = f"Executing {action_name} {title}".strip()
                except Exception as error:
                    speech = "Action failed to execute."
                print(f"LAYA: {speech}\n")
                emit_event("assistant", text=speech)
                await self.speech_request_queue.put(speech)
                continue

            # Informational / complex query routes to LLM
            screen_context = None
            if asks_about_screen(transcript):
                print("SCREEN: analyzing current live view...")
                screen_context = await self.query_screen(transcript)
                print("SCREEN: context ready")

            raw_answer = await self.ask_hermes(
                transcript,
                screen_context=screen_context,
            )
            speech, hud_action = self.parse_hermes_envelope(raw_answer)

            if hud_action:
                try:
                    await self.execute_hermes_hud_action(hud_action)
                except Exception as error:
                    emit_event("error", source="hermes_hud_action", message=str(error))
                    print(f"HUD ACTION ERROR: {error}")
                    speech = "I understood the command, but the HUD action failed."

            if speech:
                print(f"ATLAS: {speech}\n")
                emit_event("assistant", text=speech)
                await self.speech_request_queue.put(speech)
            else:
                emit_event("assistant", text="")

            # Only the user's microphone statement is eligible for durable memory.
            # Screen/system-audio context and Hermes action JSON are never auto-saved.
            if MEMORY_SYNC_ENABLED and should_send_to_memory_gate(transcript):
                if not self.memory_queue.full():
                    self.memory_queue.put_nowait(transcript)

    # =====================================================
    # BACKGROUND SELECTIVE MEMORY
    # =====================================================

    async def classify_memory(self, user_text: str):
        payload = {
            "model": MEMORY_CLASSIFIER_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": MEMORY_CLASSIFIER_PROMPT,
                },
                {
                    "role": "user",
                    "content": (
                        "Latest user statement:\n"
                        + user_text
                    ),
                },
            ],
            "temperature": 0,
            "stream": False,
        }

        response = await self.memory_http.post(
            MEMORY_CLASSIFIER_URL,
            json=payload,
            headers={"Content-Type": "application/json"},
        )

        response.raise_for_status()

        data = response.json()
        content = data["choices"][0]["message"]["content"]

        return extract_json_object(str(content))

    async def memory_worker(self):
        if not MEMORY_SYNC_ENABLED:
            print("Memory sync: OFF")
            emit_event("memory", state="off")
            while True:
                await asyncio.sleep(3600)

        print("Memory sync: READY (selective background mode)")
        emit_event("memory", state="ready")

        while True:
            user_text = await self.memory_queue.get()

            try:
                decision = await self.classify_memory(user_text)

                if not isinstance(decision, dict):
                    print("MEMORY: classifier returned invalid JSON")
                    continue

                save = bool(decision.get("save", False))
                confidence = float(
                    decision.get("confidence", 0.0) or 0.0
                )

                if not save or confidence < MEMORY_MIN_CONFIDENCE:
                    print("MEMORY: not durable, skipped")
                    continue

                fact = compact_spaces(
                    str(decision.get("fact", ""))
                )

                memory_key = sanitize_key(
                    str(decision.get("memory_key", ""))
                )

                target_note = str(
                    decision.get("target_note", "")
                ).strip()

                if not fact or not memory_key:
                    print("MEMORY: incomplete memory decision, skipped")
                    continue

                # Never persist detected credential values.
                if contains_secret_value(fact):
                    print("MEMORY: sensitive value detected, skipped")
                    continue

                note_path = resolve_target_note(
                    target_note,
                    fact,
                )

                ok, status = await asyncio.to_thread(
                    update_managed_memory_block,
                    note_path,
                    memory_key,
                    fact,
                )

                if ok:
                    print(
                        f"MEMORY: {status} -> "
                        f"{note_path.name} [{memory_key}]"
                    )
                    emit_event(
                        "memory",
                        state="saved",
                        text=fact,
                        note=note_path.name,
                        key=memory_key,
                    )
                else:
                    print(
                        f"MEMORY: write failed -> "
                        f"{note_path.name}: {status}"
                    )

            except Exception as error:
                # Memory must never interrupt the voice assistant.
                print(f"MEMORY: background sync error: {error}")

            finally:
                self.memory_queue.task_done()

    # =====================================================
    # GEMINI LIVE VOICE OUTPUT
    # =====================================================

    async def voice_sender_loop(self):
        while True:
            answer = await self.speech_request_queue.get()

            self.voice_turn_complete.clear()
            self.assistant_speaking = True
            emit_event("voice_state", state="speaking")

            prompt = (
                "Speak the following Atlas response exactly and naturally. "
                "Do not add anything:\n\n"
                + answer
            )

            await self.voice_session.send_realtime_input(
                text=prompt
            )

            try:
                await asyncio.wait_for(
                    self.voice_turn_complete.wait(),
                    timeout=60,
                )
            except asyncio.TimeoutError:
                print("[VOICE] Timed out waiting for voice turn.")
            finally:
                self.assistant_speaking = False
                emit_event("voice_state", state="listening")

    async def voice_receive_loop(self):
        while True:
            async for response in self.voice_session.receive():
                content = response.server_content

                if response.data:
                    if not self.speaker_queue.full():
                        await self.speaker_queue.put(response.data)

                elif content and content.model_turn:
                    for part in content.model_turn.parts:
                        inline_data = getattr(
                            part,
                            "inline_data",
                            None,
                        )

                        if inline_data and inline_data.data:
                            if not self.speaker_queue.full():
                                await self.speaker_queue.put(
                                    inline_data.data
                                )

                if not content:
                    continue

                transcript = content.output_transcription

                if transcript and transcript.text:
                    print(
                        "\rSPEAKING: " + transcript.text[:120],
                        end="",
                        flush=True,
                    )

                if content.turn_complete:
                    print()
                    self.voice_turn_complete.set()

    # =====================================================
    # SPEAKER
    # =====================================================

    async def speaker_loop(self):
        print("Speaker: READY")

        with sd.RawOutputStream(
            samplerate=SPEAKER_RATE,
            channels=CHANNELS,
            dtype="int16",
        ) as output:
            while True:
                audio = await self.speaker_queue.get()

                volume = max(
                    0.0,
                    min(
                        1.0,
                        float(self.control_value("output_volume", 82)) / 100.0,
                    ),
                )

                if volume < 0.999:
                    samples = np.frombuffer(
                        audio,
                        dtype=np.int16,
                    ).astype(np.float32)
                    samples *= volume
                    audio = np.clip(
                        samples,
                        -32768,
                        32767,
                    ).astype(np.int16).tobytes()

                await asyncio.to_thread(
                    output.write,
                    audio,
                )

    # =====================================================
    # START
    # =====================================================

    async def run(self):
        self.loop = asyncio.get_running_loop()

        try:
            client = genai.Client(
                api_key=GEMINI_API_KEY
            )
        except Exception:
            client = FakeGeminiClient()

        transcribe_config = types.LiveConnectConfig(
            response_modalities=[
                types.Modality.TEXT
            ],
            input_audio_transcription=
                types.AudioTranscriptionConfig(
                    mode="SMART"
                ),
        )

        system_transcribe_config = types.LiveConnectConfig(
            response_modalities=[
                types.Modality.TEXT
            ],
            input_audio_transcription=
                types.AudioTranscriptionConfig(
                    mode="SMART"
                ),
        )

        screen_config = types.LiveConnectConfig(
            response_modalities=[
                types.Modality.AUDIO
            ],
            system_instruction=(
                "You are Atlas's silent live-screen observer. "
                "Continuously observe incoming screen frames. "
                "Do not volunteer responses merely because frames arrive. "
                "When a text question arrives, answer only from what is "
                "visibly present in the current/recent screen frames. "
                "Be concise and factual."
            ),
            output_audio_transcription=
                types.AudioTranscriptionConfig(),
            media_resolution=
                types.MediaResolution.MEDIA_RESOLUTION_LOW,
        )

        voice_config = types.LiveConnectConfig(
            response_modalities=[
                types.Modality.AUDIO
            ],
            system_instruction=VOICE_SYSTEM_PROMPT,
            speech_config=
                types.SpeechConfig(
                    voice_config=
                        types.VoiceConfig(
                            prebuilt_voice_config=
                                types.PrebuiltVoiceConfig(
                                    voice_name="Kore"
                                )
                        )
                ),
            output_audio_transcription=
                types.AudioTranscriptionConfig(),
        )

        print()
        print("==========================================")
        print("              ATLAS VOICE")
        print("==========================================")
        print("Gemini Live -> Atlas/Hermes -> Gemini Live voice")
        print("Fast Obsidian + memory + system audio + live screen")
        print("Connecting...")

        try:
            await self._run_workers()
        except Exception as err:
            print(f"Audio loop error: {err}")

    async def _run_workers(self):
        emit_event("voice_state", state="listening")
        emit_event(
            "wake",
            state="standby",
            word=str(self.control_value("wake_word", WAKE_WORD)),
        )
        print("Microphone: READY (Google Voice API)")
        print("Atlas Voice ready. Listening...")
        async with asyncio.TaskGroup() as tg:
            tg.create_task(self.control_watcher_loop())
            tg.create_task(self.microphone_loop())
            tg.create_task(self.hermes_worker())
            tg.create_task(self.memory_worker())
            tg.create_task(self.speaker_loop())

    async def close(self):
        emit_event("voice_state", state="offline")
        await self.http.aclose()
        await self.memory_http.aclose()


class FakeGeminiClient:
    def __init__(self, *args, **kwargs):
        pass

    @property
    def aio(self):
        return self

    @property
    def live(self):
        return self

    def connect(self, *args, **kwargs):
        class _DummyContext:
            async def __aenter__(self):
                return self
            async def __aexit__(self, exc_type, exc_val, exc_tb):
                pass
            async def receive(self):
                if False:
                    yield None
        return _DummyContext()


async def main():
    emit_event("voice_state", state="starting")
    atlas = AtlasVoice()

    try:
        await atlas.run()
    finally:
        await atlas.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nAtlas Voice stopped.")
