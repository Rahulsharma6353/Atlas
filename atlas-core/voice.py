"""Voicebox or Google speech recognition wake listener for Atlas."""
import json
import msvcrt
import os
import queue
import re
import sys
import threading
import time
import urllib.request
import api_security
from pathlib import Path

try:
    import pyaudiowpatch
    sys.modules["pyaudio"] = pyaudiowpatch
except ImportError:
    pyaudiowpatch = None
try:
    import speech_recognition as sr
except ImportError:
    sr = None
from collections import deque
from speech_output import Player, is_echo, is_stop, spoken_text
from voicebox_client import transcribe as voicebox_transcribe, warm_voice_engine

ROOT = Path(__file__).resolve().parent
CONTROL = ROOT / "data" / "voice-control.json"
STATUS = ROOT / "data" / "voice-status.json"
URL = "http://127.0.0.1:9120/api/chat"
STREAM_URL = "http://127.0.0.1:9120/api/chat/voice-stream"
FOLLOWUP_SECONDS = 180
DEFAULT_CONTROL = {"voice_enabled": True, "wake_enabled": True, "audio_enabled": True,
                   "tts_voice": "Google speech", "tts_volume": 90,
                   "speech_locale": "en-IN", "speech_engine": "whisper",
                   "whisper_model": "turbo", "tts_engine": "google"}
WHISPER_DIR = ROOT.parent / "models" / "whisper"
WHISPER_VOCAB_FILE = ROOT / "data" / "whisper-vocab.json"
_WHISPER_CACHE = {"key": None, "model": None, "device": None}
_WHISPER_PROMPT_CACHE = {"ts": 0.0, "prompt": ""}
_WHISPER_LOCK = threading.Lock()
_WHISPER_HALLUCINATIONS = frozenset({
    "thank you", "thank you.", "thanks for watching", "thanks for watching.",
    "thanks for listening", "thanks for listening.", "please subscribe", "subscribe.",
    "you", "you.", "bye", "bye.", "thank you very much", "thank you very much.",
    "subtitles by the amara.org community", "thanks.", "okay.", "hmm", "uh", "um",
    "...", "शुक्रिया", "शुक्रिया।", "धन्यवाद", "धन्यवाद।",
})

# Phonetic, Hindi & Indian-English STT variations of "Atlas" (e.g. "atla", "atlass", "एटलस", "अटलस", "jarvis")
_WAKE_ALIAS_RE = re.compile(
    r"(?:\b(?:atlas+|atla|atlus|atless|atlos|atlases|atlas's|adlas|addless|outlast|at\s+las|jarvis(?!\s+(?:report|status|diagnostics|briefing)\b))\b|एटलस|अटलस|ऐटलस|एटलास)",
    flags=re.IGNORECASE,
)
_WAKE_LEADING_HOMOPHONE_RE = re.compile(
    r"^(\s*(?:(?:hey|hi|hello|ok|okay|yo|sun|suno|arey|listen)\s+)*)"
    r"(?:at\s+last|at\s+list|at\s+least|a\s+plus|alice)"
    r"(?=\b[\s,.:;!?-]*|$)",
    flags=re.IGNORECASE,
)
_GREETING_ONLY_RE = re.compile(
    r"^(?:hey|hi|hello|ok|okay|yo|sun|suno|arey|listen|please)[\s,.:;!?-]*$",
    flags=re.IGNORECASE,
)
_DIRECT_COMMAND_RE = re.compile(
    r"^\s*(?:(?:hey|hi|hello|ok|okay|please|kindly)\s*[,.:;-]*\s*)*(?:(?:(?:can|could|would|will)\s+you(?:\s+please)?|kya\s+(?:tum|aap))\s+)?"
    r"(?:"
    r"(?:open|launch|start|visit|go\s+to|browse\s+to)\s+(?:(?:a|the|your|my|live|built[\s-]?in)\s+)?(?:youtube|google|chrome|browser|web\s+browser|computer|gmail|github|chatgpt|canva|notion|linkedin|discord|telegram|whatsapp(?:\s+web)?|drive|google\s+drive|maps|google\s+maps|notepad|calculator|calc|explorer|file\s+explorer|downloads(?:\s+folder)?|obsidian|vscode|terminal|task\s+manager|settings|docs|google\s+docs|calendar|google\s+calendar|slides|google\s+slides|slack|trello|figma)\b.*"
    r"|(?:youtube|google|chrome|browser|gmail|github|chatgpt|canva|notion|whatsapp|notepad|calculator|explorer|downloads)\s+(?:open\s+karo|kholo|chalu\s+karo|start\s+karo)\b.*"
    r"|(?:search\s+(?:youtube|google|the\s+web|web|for|on\s+this|in\s+this|here)\b|open\s+youtube\s+and\s+(?:play|search\s+for)|look\s+up\s+on\s+google|play\s+.+\s+(?:on|in)\s+youtube|youtube\s+(?:pe|par|mein)\s+.+\s+(?:chalao|baja\s*do|search\s+karo)|google\s+(?:pe|par|mein)\s+.+\s+search\s+karo)\b.*"
    r"|(?:in|on|inside)\s+(?:youtube|google|github|wikipedia|reddit|linkedin|amazon|gmail|drive|google\s+drive|canva|this(?:\s+(?:page|tab|site|section|browser))?|a\s+new\s+tab|new\s+tab)\b[\s,:-]*(?:open|search|play|find|look\s+up)\b.*"
    r"|(?:connect(?:\s+to)?|sign\s+in\s+to|log\s*in\s+to)\s+(?:my\s+)?(?:gmail|google(?:\s+(?:mail|calendar|drive|docs|slides))?|calendar|drive|docs|slides|github|notion|slack|discord|linkedin|whatsapp(?:\s+web)?|telegram|trello|canva|figma|x|twitter|instagram)\b.*"
    r"|(?:organize|clean\s+up|sort)\s+(?:my\s+|the\s+)?(?:downloads|desktop|documents|files)\b.*"
    r"|take\s+(?:a\s+)?screenshot\b.*"
    r"|what\s+time\s+is\s+it|what's\s+the\s+time|tell\s+me\s+the\s+time|current\s+time|time\s+kya\s+hua\s+hai|abhi\s+kitne\s+baje\s+hain"
    r"|what\s+(?:do\s+you\s+see|is)\s+on\s+my\s+screen|read\s+my\s+screen|describe\s+my\s+screen|screen\s+pe\s+kya\s+hai|meri\s+screen\s+dekho|ocr(?:\s+my)?\s+screen|show\s+screen\s+marks"
    r"|minimize\s+(?:all\s+)?windows|show\s+desktop|maximize\s+window|snap\s+window\s+(?:left|right)|brief\s+me|daily\s+briefing|morning\s+briefing"
    r"|volume\s+(?:up|down|badhao|kam\s+karo)|awaaz\s+(?:badhao|kam\s+karo)|mute|unmute|play\s+pause|next\s+track|previous\s+track"
    r"|(?:double\s+click|right\s+click|click)\s+(?:mark\s+\d+|#\d+|on\s+.+|(?:one\s+|the\s+)?(?:first|1st|second|2nd|third|3rd)\s+(?:result|video|song|link))"
    r"|play[\s,:-]+(?!pause\b).+"
    r"|search[\s,:-]+.+"
    r"|(?:pc\s+operator|computer\s+use|do\s+on\s+(?:my\s+)?(?:pc|computer))\s*[:\-]?\s*.+|stop\s+pc\s+operator|approve\s+pc\s+action"
    r"|atlas\s+status|system\s+status|system\s+health|jarvis\s+(?:status|report|diagnostics)"
    r"|remind\s+me\s+.+|set\s+a\s+reminder\s+.+"
    r")\s*[.!?]*$",
    flags=re.IGNORECASE,
)

_INCOMPLETE_SOLO_RE = re.compile(
    r"^\s*(?:"
    r"(?:(?:can|could|would|will)\s+you(?:\s+please)?|please|kindly|kya\s+(?:tum|aap))"
    r"|(?:(?:(?:can|could|would|will)\s+you(?:\s+please)?|please|kindly)\s+)?(?:open|launch|start|visit|go|go\s+to|browse|browse\s+to|search|search\s+for|look\s+up|play|click|type|organize|sort|find|check|create|make|send|remind|set)"
    r")\s*[.!?]*$",
    flags=re.IGNORECASE,
)
_INCOMPLETE_TAIL_RE = re.compile(
    r"(?:"
    r"\b(?:a|an|the|my|your|our|this|that|to|into|for|with|from|of|and|or)\s*"
    r"|\b(?:in|on|inside|using)\s+(?:a|an|the|my|your|this)\s*"
    r"|\b(?:open|browser|search|click|type|look|organize|play)\s+(?:in|on|at)\s*"
    r")[.!?]*$",
    flags=re.IGNORECASE,
)


def is_incomplete_command(text: str) -> bool:
    """Return True when a spoken chunk looks cut off mid-sentence (e.g. 'can you open a', 'click on', 'open,')."""
    cleaned = str(text or "").strip().rstrip(" ,;:-—–")
    if not cleaned:
        return False
    if _INCOMPLETE_SOLO_RE.fullmatch(cleaned):
        return True
    if len(cleaned.split()) <= 10 and _INCOMPLETE_TAIL_RE.search(cleaned):
        return True
    return False


def normalize_wake_text(text: str) -> str:
    """Normalize phonetic, Hindi, and user-trained STT transcriptions of the wake word to 'Atlas'."""
    if not text:
        return ""
    cleaned = _WAKE_LEADING_HOMOPHONE_RE.sub(r"\1Atlas", text.strip())
    cleaned = _WAKE_ALIAS_RE.sub("Atlas", cleaned)
    try:
        import voice_trainer
        aliases = voice_trainer.trainer(ROOT.parent).load_profile().get("wake_aliases") or []
        for alias in aliases:
            a = str(alias or "").strip()
            if 2 <= len(a) <= 20:
                cleaned = re.sub(r"(?i)\b" + re.escape(a) + r"\b", "Atlas", cleaned)
    except Exception:
        pass
    return cleaned.strip()


def read_control():
    try:
        return json.loads(CONTROL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DEFAULT_CONTROL.copy()


state = {"pid": os.getpid(), "voice_state": "starting", "wake_state": "standby",
         "last_user": "", "last_atlas": "Say Atlas, then your task.", "error": ""}


def update(**changes):
    state.update(changes)
    if "last_event" in changes:
        state["events"] = (state.get("events", []) + [changes["last_event"]])[-40:]
    state["updated_at"] = time.time()
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATUS.with_name(f"voice-status-{os.getpid()}.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    for _ in range(10):
        try:
            temporary.replace(STATUS)
            return
        except PermissionError:
            time.sleep(0.02)
    temporary.unlink(missing_ok=True)


def acquire_single_instance():
    lock_path = ROOT / "data" / "voice-worker.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = lock_path.open("a+b")
    if lock_path.stat().st_size == 0:
        lock.write(b"0")
        lock.flush()
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close()
        return None
    return lock


def accept(text, followup_until):
    normalized = normalize_wake_text(text)
    match = re.search(r"\batlas\b[\s,.:;!?-]*(.*)", normalized, flags=re.IGNORECASE)
    if match:
        after = match.group(1).strip()
        before = normalized[:match.start()].strip(" ,.:;!?-")
        if _GREETING_ONLY_RE.fullmatch(before):
            before = ""
        else:
            before = re.sub(
                r"^(?:(?:hey|hi|hello|ok|okay|yo|sun|suno|arey|listen)\s+)+",
                "",
                before,
                flags=re.IGNORECASE,
            ).strip(" ,.:;!?-")
        command = after if after else before
        command = re.sub(r"^do (?:this|the) task\b[\s,.:;-]*", "", command, flags=re.IGNORECASE).strip()
        if re.fullmatch(r"(?:do (?:this|the) task[,. ]*)?", command, flags=re.IGNORECASE):
            return "", time.time() + FOLLOWUP_SECONDS
        return command, time.time() + FOLLOWUP_SECONDS
    if time.time() < followup_until:
        return normalized.strip(), time.time() + FOLLOWUP_SECONDS
    if _DIRECT_COMMAND_RE.match(normalized):
        return normalized.strip(), time.time() + FOLLOWUP_SECONDS
    return None, followup_until


def dispatch(command):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(URL, data=json.dumps({"message": command, "source": "voice"}).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "X-Atlas-Token": api_security.get_token(),
                                              "Origin": "http://127.0.0.1:9120"}, method="POST")
    with opener.open(request, timeout=250) as response:
        result = json.load(response)
    return result.get("answer", "")


def dispatch_stream(command, on_done=None):
    """Stream spoken clauses from /api/chat/voice-stream line-by-line without urllib iterator buffering."""
    import http.client

    yielded = False
    final_ans = ""
    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", 9120, timeout=180)
        body = json.dumps({"message": command, "source": "voice"}).encode("utf-8")
        conn.request(
            "POST",
            "/api/chat/voice-stream",
            body=body,
            headers={
                "Content-Type": "application/json",
                "X-Atlas-Token": api_security.get_token(),
                "Origin": "http://127.0.0.1:9120",
            },
        )
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"voice-stream HTTP {response.status}")
        while True:
            raw_line = response.readline()
            if not raw_line:
                break
            try:
                ev = json.loads(raw_line.decode("utf-8", "replace"))
            except ValueError:
                continue
            etype = ev.get("type")
            if etype == "clause":
                cl = str(ev.get("text") or "").strip()
                if cl:
                    yielded = True
                    yield cl
            elif etype == "done":
                final_ans = str(ev.get("spoken") or ev.get("answer") or "").strip()
    except Exception:
        if not yielded:
            ans_fb = spoken_text(dispatch(command), command)
            final_ans = ans_fb
            if ans_fb:
                yield ans_fb
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    if callable(on_done):
        try:
            on_done(final_ans)
        except Exception:
            pass


def choose_microphone():
    names = sr.Microphone.list_microphone_names()
    preferred = os.environ.get("ATLAS_MIC_NAME", "").lower()
    if preferred:
        for index, name in enumerate(names):
            if preferred in name.lower():
                return index
    for index, name in enumerate(names):
        low = name.lower()
        if "microphone" in low and "iriun" not in low and "loopback" not in low:
            return index
    return None


def _resolve_whisper_source(model_name):
    name = str(model_name or "turbo").strip().lower()
    mapped = {"turbo": "turbo", "small": "small", "medium": "medium", "large": "large-v3"}.get(name, "turbo")
    local_dir = WHISPER_DIR / name
    if local_dir.is_dir() and (local_dir / "model.bin").is_file():
        return str(local_dir), True
    fallback_turbo = WHISPER_DIR / "turbo"
    if fallback_turbo.is_dir() and (fallback_turbo / "model.bin").is_file():
        return str(fallback_turbo), True
    return mapped, False


def _register_cuda_dlls():
    """Add bundled Atlas CUDA 12 / cuDNN DLL folders if present so faster-whisper runs on GPU."""
    candidates = [
        ROOT.parent / "models" / "atlas-voice" / "engine" / "_internal" / "torch" / "lib",
        ROOT.parent / "voice-live" / ".venv" / "Lib" / "site-packages" / "nvidia" / "cublas" / "bin",
        ROOT.parent / "voice-live" / ".venv" / "Lib" / "site-packages" / "nvidia" / "cudnn" / "bin",
        ROOT.parent / "image-engine" / ".venv" / "Lib" / "site-packages" / "torch" / "lib",
        ROOT.parent / "backups" / "frozen-20261006" / "files" / "image-engine" / ".venv" / "Lib" / "site-packages" / "torch" / "lib",
    ]
    path_parts = os.environ.get("PATH", "").split(os.pathsep)
    for folder in candidates:
        if folder.is_dir() and any(folder.glob("cublas64_12.dll")):
            s = str(folder)
            if hasattr(os, "add_dll_directory"):
                try:
                    os.add_dll_directory(s)
                except OSError:
                    pass
            if s not in path_parts:
                path_parts.insert(0, s)
    os.environ["PATH"] = os.pathsep.join(path_parts)


def _load_whisper(model_name="turbo", *, force_cpu=False):
    import numpy as np
    from faster_whisper import WhisperModel
    source, local_only = _resolve_whisper_source(model_name)
    with _WHISPER_LOCK:
        if (not force_cpu) and _WHISPER_CACHE["key"] == source and _WHISPER_CACHE["model"] is not None:
            return _WHISPER_CACHE["model"]
        if force_cpu and _WHISPER_CACHE["key"] == source and _WHISPER_CACHE["device"] == "cpu" and _WHISPER_CACHE["model"] is not None:
            return _WHISPER_CACHE["model"]
        WHISPER_DIR.mkdir(parents=True, exist_ok=True)
        if not force_cpu:
            _register_cuda_dlls()
        attempts = (("cpu", "int8", {"cpu_threads": 8}),) if force_cpu else (
            ("cuda", "int8_float16", {}),
            ("cpu", "int8", {"cpu_threads": 8}),
        )
        last_err = None
        for dev, ctype, extra in attempts:
            try:
                model = WhisperModel(source, device=dev, compute_type=ctype,
                                     download_root=str(WHISPER_DIR),
                                     local_files_only=local_only, **extra)
                # Warm up and verify runtime DLLs (e.g. cublas64_12.dll) actually execute
                warm_segs, _ = model.transcribe(np.zeros(4800, dtype=np.float32), beam_size=1, language="en")
                list(warm_segs)
                _WHISPER_CACHE.update(key=source, model=model, device=dev)
                return model
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"Offline Whisper load failed: {last_err}")


def build_whisper_prompt(force=False):
    """Build & cache concise Whisper hotwords (proper nouns only; never fake sentences that cause hallucinations)."""
    now = time.monotonic()
    if not force and _WHISPER_PROMPT_CACHE["prompt"] and now - _WHISPER_PROMPT_CACHE["ts"] < 300.0:
        return _WHISPER_PROMPT_CACHE["prompt"]
    terms = [
        "Atlas", "DeepSeek", "Qwen", "Whisper",
        "YouTube", "WhatsApp", "LinkedIn", "Chrome", "Antigravity",
    ]
    seen = {t.lower() for t in terms}

    def _add(item):
        cleaned = re.sub(r"[^A-Za-z0-9 .'-]+", " ", str(item or "")).strip()
        cleaned = re.sub(r"\s+", " ", cleaned)
        if 2 <= len(cleaned) <= 28 and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            terms.append(cleaned)

    try:
        if WHISPER_VOCAB_FILE.is_file():
            saved = json.loads(WHISPER_VOCAB_FILE.read_text(encoding="utf-8"))
            for t in (saved.get("terms") or [])[:25]:
                _add(t)
    except Exception:
        pass
    try:
        import voice_trainer
        vprof = voice_trainer.trainer(ROOT.parent).load_profile()
        for t in (vprof.get("custom_terms") or [])[:20]:
            _add(t)
    except Exception:
        pass
    hotwords = ", ".join(terms[:30])[:260]
    _WHISPER_PROMPT_CACHE.update(ts=now, prompt=hotwords)
    return hotwords


def _whisper_transcribe_pcm(pcm: bytes, model_name="turbo", *, skip_vad=False):
    import numpy as np
    if not pcm or len(pcm) < 5600:  # ignore < 0.175s clicks/pops
        return ""
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(samples * samples)))
    if peak < 0.006 or rms < 0.0012:
        return ""
    # Auto-gain quiet microphones so Whisper hears normal-level speech
    if peak < 0.35:
        samples = np.clip(samples * min(12.0, 0.5 / max(peak, 1e-4)), -1.0, 1.0)
    hotwords = build_whisper_prompt()
    for force_cpu in (False, True):
        model = _load_whisper(model_name or "turbo", force_cpu=force_cpu)
        try:
            kw = dict(
                beam_size=1,
                best_of=1,
                temperature=0.0,
                language=None,
                vad_filter=not skip_vad,
                condition_on_previous_text=False,
                no_speech_threshold=0.55,
                log_prob_threshold=-0.90,
                compression_ratio_threshold=2.2,
                hotwords=hotwords or None,
            )
            if not skip_vad:
                kw["vad_parameters"] = {"min_silence_duration_ms": 320, "speech_pad_ms": 180, "threshold": 0.48}
            segments, _ = model.transcribe(samples, **kw)
            parts = []
            for seg in segments:
                if getattr(seg, "no_speech_prob", 0.0) > 0.58:
                    continue
                if getattr(seg, "avg_logprob", 0.0) < -1.08:
                    continue
                piece = (seg.text or "").strip()
                if piece:
                    parts.append(piece)
            text = " ".join(parts).strip()
            if not text or text.lower() in _WHISPER_HALLUCINATIONS:
                return ""
            return text
        except Exception:
            if force_cpu or _WHISPER_CACHE.get("device") != "cuda":
                raise
            with _WHISPER_LOCK:
                _WHISPER_CACHE.update(key=None, model=None, device=None)
    return ""


def _whisper_transcribe(audio, model_name="turbo", locale="en-IN"):
    pcm = audio.get_raw_data(convert_rate=16000, convert_width=2)
    return _whisper_transcribe_pcm(pcm, model_name=model_name, skip_vad=False)


def _transcribe_pcm_or_audio(recognizer, pcm_bytes: bytes, control, *, pre_text: str = ""):
    if pre_text:
        return pre_text
    engine = control.get("speech_engine", "whisper")
    locale = control.get("speech_locale", "en-IN")
    model_name = control.get("whisper_model", "turbo")
    if engine == "whisper":
        return _whisper_transcribe_pcm(pcm_bytes, model_name=model_name, skip_vad=True)
    audio_obj = sr.AudioData(pcm_bytes, 16000, 2)
    if engine == "voicebox":
        try:
            return voicebox_transcribe(audio_obj, model_name)
        except Exception as exc:
            update(last_event={"id": time.time_ns(), "type": "status",
                               "message": f"Voicebox unavailable; using offline Whisper: {exc}"[:200]})
            return _whisper_transcribe_pcm(pcm_bytes, model_name=model_name, skip_vad=True)
    try:
        return recognizer.recognize_google(audio_obj, language=locale).strip()
    except (sr.RequestError, TimeoutError, OSError) as exc:
        try:
            return _whisper_transcribe_pcm(pcm_bytes, model_name=model_name, skip_vad=True)
        except Exception:
            raise sr.RequestError(str(exc)) from None


def listen():
    import numpy as np

    recognizer = sr.Recognizer()
    followup_until = 0.0
    last_wake_until = 0.0
    pending_cmd = ""
    pending_since = 0.0
    player = Player()
    try:
        init_ctrl = read_control()
        if init_ctrl.get("speech_engine", "whisper") == "whisper":
            update(voice_state="starting", error="")
            _load_whisper(init_ctrl.get("whisper_model", "turbo"))
        warm_voice_engine(background=True)
    except Exception as exc:
        update(last_event={"id": time.time_ns(), "type": "status", "message": f"Whisper warmup: {exc}"[:200]})

    FRAME_SAMPLES = 480          # 30ms @ 16 kHz
    SILENCE_END_FRAMES = 15      # 450ms natural human end-of-turn silence
    INCOMPLETE_END_FRAMES = 25   # 750ms extra patience when partial ends mid-clause ("can you open a")
    MIN_VOICED_FRAMES = 6        # 180ms minimum real speech
    MAX_UTTERANCE_FRAMES = 600   # 18s safety cap

    while True:
        utterance_queue: queue.Queue = queue.Queue(maxsize=8)
        capture_stop = threading.Event()
        capture_error = {"err": None}

        def _continuous_capture_worker(mic_source):
            pre_roll = deque(maxlen=10)  # 300ms pre-speech ring buffer so first consonant never clips
            frames: list[bytes] = []
            in_speech = False
            speech_onset = 0
            voiced_count = 0
            silence_frames = 0
            noise_rms = 0.0045

            partial_lock = threading.Lock()
            partial_state = {
                "busy": False,
                "text": "",
                "voiced_at": 0,
                "complete_tail": False,
                "spec_v": 0,
                "last_launched_frames": 0,
            }

            def _launch_rolling_preview(pcm_snap: bytes, v_at: int, m_name: str, *, has_tail: bool = False):
                def _job():
                    try:
                        txt = _whisper_transcribe_pcm(pcm_snap, model_name=m_name, skip_vad=True)
                        with partial_lock:
                            # Record while inside the same utterance (or right as silence finalization awaits this pass)
                            if v_at <= voiced_count or (has_tail and partial_state.get("spec_v") == v_at):
                                partial_state["text"] = txt
                                partial_state["voiced_at"] = v_at
                                partial_state["complete_tail"] = bool(has_tail and v_at == voiced_count)
                        if txt and in_speech:
                            update(live_partial=txt)
                    except Exception:
                        pass
                    finally:
                        with partial_lock:
                            partial_state["busy"] = False

                threading.Thread(target=_job, daemon=True, name="atlas-rolling-stt").start()

            ctrl_cache = {"ts": 0.0, "ctrl": read_control()}
            level_state = {"ts": time.monotonic(), "peak": 0.0}
            while not capture_stop.is_set():
                now_m = time.monotonic()
                if now_m - ctrl_cache["ts"] > 0.5:
                    ctrl_cache.update(ts=now_m, ctrl=read_control())
                ctrl = ctrl_cache["ctrl"]
                if not ctrl.get("voice_enabled", True):
                    in_speech = False
                    frames.clear()
                    pre_roll.clear()
                    time.sleep(0.25)
                    continue
                try:
                    raw = mic_source.stream.read(FRAME_SAMPLES)
                except Exception as exc:
                    capture_error["err"] = exc
                    break
                if not raw:
                    time.sleep(0.01)
                    continue

                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                f_rms = float(np.sqrt(np.mean(arr * arr)))
                speaking_out = player.playing()
                # Adaptive threshold: low floor for quiet USB condenser mics, higher while Atlas speaks to reject echo
                thresh = max(0.012, noise_rms * 3.4) if speaking_out else max(0.0042, noise_rms * 2.8)
                is_voiced = f_rms >= thresh
                level_state["peak"] = max(level_state["peak"], f_rms)
                if now_m - level_state["ts"] >= 1.5:
                    update(mic_level=round(level_state["peak"], 5), mic_threshold=round(thresh, 5))
                    level_state.update(ts=now_m, peak=0.0)

                if not in_speech:
                    pre_roll.append(raw)
                    if not is_voiced:
                        noise_rms = max(0.0012, min(0.025, noise_rms * 0.96 + f_rms * 0.04))
                        speech_onset = 0
                    else:
                        speech_onset += 1
                        if speech_onset >= (4 if speaking_out else 2):
                            in_speech = True
                            frames = list(pre_roll)
                            voiced_count = speech_onset
                            silence_frames = 0
                            speech_onset = 0
                            with partial_lock:
                                partial_state.update(
                                    text="",
                                    voiced_at=0,
                                    complete_tail=False,
                                    spec_v=0,
                                    last_launched_frames=0,
                                )
                else:
                    frames.append(raw)
                    if is_voiced:
                        voiced_count += 1
                        silence_frames = 0
                        with partial_lock:
                            partial_state["complete_tail"] = False
                    else:
                        silence_frames += 1

                    # 1) Mid-speech rolling preview every ~0.84s while user is actively talking
                    if (
                        ctrl.get("speech_engine", "whisper") == "whisper"
                        and len(frames) - partial_state["last_launched_frames"] >= 28
                        and silence_frames <= 2
                    ):
                        with partial_lock:
                            if not partial_state["busy"]:
                                partial_state["busy"] = True
                                partial_state["last_launched_frames"] = len(frames)
                                _launch_rolling_preview(
                                    b"".join(frames),
                                    voiced_count,
                                    ctrl.get("whisper_model", "turbo"),
                                    has_tail=False,
                                )

                    # 2) Speculative pause-onset pass at 120ms silence (runs DURING the 120ms->390ms window so post-silence STT = 0ms!)
                    if (
                        ctrl.get("speech_engine", "whisper") == "whisper"
                        and voiced_count >= MIN_VOICED_FRAMES
                        and silence_frames >= 4
                    ):
                        with partial_lock:
                            if not partial_state["busy"] and partial_state["spec_v"] != voiced_count:
                                partial_state["busy"] = True
                                partial_state["spec_v"] = voiced_count
                                partial_state["last_launched_frames"] = len(frames)
                                _launch_rolling_preview(
                                    b"".join(frames),
                                    voiced_count,
                                    ctrl.get("whisper_model", "turbo"),
                                    has_tail=True,
                                )

                    with partial_lock:
                        cur_partial = partial_state["text"]
                        part_v = partial_state["voiced_at"]
                        part_tail = partial_state["complete_tail"]
                        part_spec_v = partial_state["spec_v"]
                        part_busy = partial_state["busy"]

                    end_target = INCOMPLETE_END_FRAMES if (cur_partial and is_incomplete_command(cur_partial)) else SILENCE_END_FRAMES
                    if silence_frames >= end_target or len(frames) >= MAX_UTTERANCE_FRAMES:
                        pcm_utt = b"".join(frames)
                        v_total = voiced_count
                        in_speech = False
                        frames = []
                        pre_roll.clear()
                        voiced_count = 0
                        silence_frames = 0

                        if v_total >= MIN_VOICED_FRAMES:
                            # If our speculative full-utterance GPU pass is already in flight, wait up to 180ms for it instead of running twice
                            if part_busy and part_spec_v == v_total:
                                t_wait = time.monotonic() + 0.18
                                while time.monotonic() < t_wait:
                                    with partial_lock:
                                        if not partial_state["busy"]:
                                            cur_partial = partial_state["text"]
                                            part_v = partial_state["voiced_at"]
                                            part_tail = True
                                            break
                                    time.sleep(0.01)
                            exact_pre = cur_partial if (cur_partial and part_tail and part_v == v_total) else ""
                            try:
                                utterance_queue.put_nowait((pcm_utt, exact_pre))
                            except queue.Full:
                                try:
                                    utterance_queue.get_nowait()
                                except queue.Empty:
                                    pass
                                utterance_queue.put_nowait((pcm_utt, exact_pre))

        try:
            with sr.Microphone(device_index=choose_microphone(), sample_rate=16000, chunk_size=FRAME_SAMPLES) as source:
                update(voice_state="listening", live_partial="", error="")
                worker = threading.Thread(target=_continuous_capture_worker, args=(source,), daemon=True, name="atlas-mic-stream")
                worker.start()

                while not capture_stop.is_set():
                    if capture_error["err"] is not None:
                        raise capture_error["err"]
                    control = read_control()
                    if not control.get("voice_enabled", True):
                        while not utterance_queue.empty():
                            try:
                                utterance_queue.get_nowait()
                            except queue.Empty:
                                break
                        update(voice_state="off", wake_state="standby", live_partial="")
                        time.sleep(0.3)
                        continue
                    wake_until = float(control.get("wake_until") or 0.0)
                    if wake_until > time.time() and wake_until > last_wake_until:
                        last_wake_until = wake_until
                        followup_until = max(followup_until, wake_until)
                        update(voice_state="listening", wake_state="awake", error="",
                               last_atlas="Listening… speak your command.",
                               last_event={"id": time.time_ns(), "type": "heard", "text": "Atlas"})
                    if player.error:
                        update(voice_state="error", error=str(player.error)[:300])
                        player.error = None
                    try:
                        pcm_bytes, pre_text = utterance_queue.get(timeout=0.35)
                    except queue.Empty:
                        if pending_cmd and (time.monotonic() - pending_since) >= 2.4:
                            flushed = pending_cmd.strip()
                            pending_cmd = ""
                            pending_since = 0.0
                            if len(flushed.split()) >= 2 and not _INCOMPLETE_SOLO_RE.fullmatch(flushed):
                                _execute_voice_turn(flushed, control, player)
                                followup_until = time.time() + FOLLOWUP_SECONDS
                                continue
                        update(voice_state="speaking" if player.busy() else "listening", error="",
                               wake_state="awake" if (time.time() < followup_until or bool(pending_cmd)) else "standby")
                        continue

                    try:
                        # Optional offline Owner Voice Verification (WeSpeaker ResNet34 ONNX, ~15ms)
                        try:
                            import voice_trainer
                            vt = voice_trainer.trainer(ROOT.parent)
                            vprof = vt.load_profile()
                            if vprof.get("trained") and vprof.get("owner_only_mode") and len(pcm_bytes) >= 9600:
                                s_v = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                                ver = vt.verify_samples(s_v)
                                update(speaker_score=ver.get("score", 0.0), speaker_matched=bool(ver.get("matched", True)))
                                if not ver.get("matched", True):
                                    update(voice_state="speaking" if player.busy() else "listening", error="", live_partial="",
                                           last_event={"id": time.time_ns(), "type": "status",
                                                       "message": f"Ignored non-owner voice (match {int(ver.get('score', 0)*100)}% < {int(ver.get('threshold', 0.56)*100)}%)"})
                                    continue
                        except Exception:
                            pass
                        if not pre_text:
                            update(voice_state="recognizing")
                        raw_transcript = _transcribe_pcm_or_audio(recognizer, pcm_bytes, control, pre_text=pre_text)
                        update(live_partial="")
                    except sr.UnknownValueError:
                        update(voice_state="speaking" if player.busy() else "listening", error="", live_partial="",
                               wake_state="awake" if time.time() < followup_until else "standby")
                        continue
                    except (sr.RequestError, TimeoutError, OSError, RuntimeError) as exc:
                        update(voice_state="error", live_partial="", error=f"Speech recognition: {exc}"[:240])
                        time.sleep(0.6)
                        continue

                    if not raw_transcript:
                        update(voice_state="speaking" if player.busy() else "listening",
                               wake_state="awake" if time.time() < followup_until else "standby")
                        continue
                    transcript = normalize_wake_text(raw_transcript)
                    heard_event_text = transcript
                    if not re.search(r"\batlas\b", heard_event_text, flags=re.I) and _DIRECT_COMMAND_RE.match(transcript):
                        heard_event_text = "Atlas " + transcript
                    update(error="", last_heard=transcript,
                           last_event={"id": time.time_ns(), "type": "heard", "text": heard_event_text})

                    if player.busy():
                        if player.playing() and is_echo(transcript, player.answer):
                            update(voice_state="speaking")
                            continue
                        if player.playing() and not is_stop(transcript) and not re.search(r"\batlas\b", transcript, flags=re.I):
                            update(voice_state="speaking")
                            continue
                        player.stop()
                        update(last_event={"id": time.time_ns(), "type": "interrupt", "text": transcript})
                        if is_stop(transcript):
                            try:
                                dispatch("stop")
                            except Exception:
                                pass
                            update(voice_state="listening", wake_state="awake", last_atlas="")
                            followup_until = time.time() + FOLLOWUP_SECONDS
                            continue

                    if pending_cmd and (time.monotonic() - pending_since) < 5.0 and not is_stop(transcript):
                        tail_part = re.sub(r"^\s*(?:(?:hey|hi|hello|ok|okay)\s+)*atlas\b[\s,.:;!?-]*", "", transcript, flags=re.I).strip()
                        command = (pending_cmd.rstrip(" ,.;:-") + " " + tail_part).strip() if tail_part else pending_cmd
                        followup_until = time.time() + FOLLOWUP_SECONDS
                    elif control.get("wake_enabled", True):
                        pending_cmd = ""
                        command, followup_until = accept(transcript, followup_until)
                    else:
                        pending_cmd = ""
                        command = transcript
                        followup_until = time.time() + FOLLOWUP_SECONDS

                    if command is None:
                        update(voice_state="speaking" if player.busy() else "listening", error="",
                               wake_state="awake" if time.time() < followup_until else "standby")
                        continue
                    if not command:
                        wake_reply = "Atlas is here and listening."
                        update(voice_state="speaking", wake_state="awake", last_atlas=wake_reply, error="",
                               last_event={"id": time.time_ns(), "type": "assistant", "text": wake_reply})
                        try:
                            player.start(wake_reply, read_control(), block=False, question="Atlas")
                        except Exception:
                            pass
                        followup_until = time.time() + FOLLOWUP_SECONDS
                        continue
                    if is_stop(command):
                        pending_cmd = ""
                        pending_since = 0.0
                        player.stop()
                        try:
                            dispatch("stop")
                        except Exception:
                            pass
                        update(voice_state="listening", wake_state="awake", last_atlas="")
                        continue
                    if is_incomplete_command(command):
                        pending_cmd = command
                        pending_since = time.monotonic()
                        followup_until = max(followup_until, time.time() + FOLLOWUP_SECONDS)
                        update(voice_state="listening", wake_state="awake", last_atlas="Listening…")
                        continue

                    pending_cmd = ""
                    pending_since = 0.0
                    _execute_voice_turn(command, control, player)
                    followup_until = max(followup_until, time.time() + FOLLOWUP_SECONDS)
                capture_stop.set()
        except Exception as exc:
            capture_stop.set()
            update(voice_state="error", error=str(exc))
            time.sleep(2)


def _execute_voice_turn(command: str, control: dict, player: Player) -> None:
    """Stream clauses from /api/chat/voice-stream directly into Voicebox playback so first audio speaks immediately."""
    update(voice_state="thinking", wake_state="awake", last_user=command,
           last_event={"id": time.time_ns(), "type": "user", "text": command})
    try:
        live_ctrl = read_control()
        if not live_ctrl.get("audio_enabled", True):
            answer = spoken_text(dispatch(command), command)
            update(voice_state="listening", last_atlas=answer, error="",
                   last_event={"id": time.time_ns(), "type": "assistant", "text": answer})
            return

        def _on_done(final_text: str):
            shown = final_text or player.answer
            if shown:
                update(last_atlas=shown, error="",
                       last_event={"id": time.time_ns(), "type": "assistant", "text": shown})

        clause_gen = dispatch_stream(command, on_done=_on_done)
        player.start_stream(
            clause_gen,
            live_ctrl,
            block=False,
            question=command,
            on_first_audio=lambda: update(voice_state="speaking", error=""),
        )
    except Exception as exc:
        update(voice_state="error", error=str(exc),
               last_event={"id": time.time_ns(), "type": "error", "message": str(exc)})


if __name__ == "__main__":
    instance_lock = acquire_single_instance()
    if instance_lock is None:
        sys.exit(0)
    update()
    listen()
