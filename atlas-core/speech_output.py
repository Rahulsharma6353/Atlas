"""Spoken replies for Atlas, with local Voicebox and Google options."""
import base64
import glob
import io
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
import wave
from pathlib import Path
from secret_store import load as load_secret
from voicebox_client import generate as voicebox_generate

try:
    import pyaudiowpatch as _pa_mod
except ImportError:
    try:
        import pyaudio as _pa_mod
    except ImportError:
        _pa_mod = None

_GEMINI_TTS_BACKOFF_UNTIL = 0.0


def _find_ffplay():
    found = shutil.which("ffplay")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        matches = glob.glob(str(Path(local_app) / "Microsoft" / "WinGet" / "Packages" / "Gyan.FFmpeg*" / "*" / "bin" / "ffplay.exe"))
        if matches:
            return matches[0]
    return None


def _sapi_tts(text, audio_path):
    """Offline Windows SAPI speech synthesis fallback when cloud TTS is unavailable."""
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.Rate = 0; "
        "$s.SetOutputToWaveFile($env:ATLAS_TTS_OUT); "
        "$s.Speak([Console]::In.ReadToEnd()); "
        "$s.Dispose()"
    )
    env = dict(os.environ, ATLAS_TTS_OUT=str(audio_path))
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        input=text[:4000], text=True, encoding="utf-8", errors="replace",
        capture_output=True, timeout=25, env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if res.returncode or not Path(audio_path).is_file() or Path(audio_path).stat().st_size < 100:
        raise RuntimeError((res.stderr or "Windows offline speech synthesis failed")[-400:])


def prefer_ipv4():
    """Prefer IPv4 addresses first so blackholed IPv6 routes don't stall STT/TTS for 60-170s."""
    if getattr(socket.getaddrinfo, "_atlas_ipv4_first", False):
        return
    orig = socket.getaddrinfo

    def _ipv4_first(host, port, family=0, type=0, proto=0, flags=0):
        res = orig(host, port, family, type, proto, flags)
        if family in (0, socket.AF_UNSPEC):
            v4 = [r for r in res if r[0] == socket.AF_INET]
            if v4:
                return v4 + [r for r in res if r[0] != socket.AF_INET]
        return res

    _ipv4_first._atlas_ipv4_first = True
    socket.getaddrinfo = _ipv4_first


prefer_ipv4()

_FILLER = re.compile(
    r"^(?:sure thing|sure|of course|certainly|absolutely|great question|good question|"
    r"happy to help|i'd be happy to help|i would be happy to help|"
    r"here(?:'| i)s(?: the answer| what i found)?|let me explain|the answer is)\b[,:\- ]*",
    re.I)
_JUNK = re.compile(r"^(?:the answer|there you go|that is it)[.!]?$", re.I)
_OFFER = re.compile(
    r"(?:let me know(?: if[^.]*)?|if you (?:want|need|would like)[^.]{0,80}|"
    r"i can also[^.]{0,80}|feel free to[^.]{0,60}|hope (?:that|this) helps|"
    r"(?:is there )?anything else i can[^.]*)[.!]?",
    re.I)
_STOP = re.compile(
    r"^(?:please[, ]+)?(?:stop(?:\s+(?:talking|speaking|it|now|task|this|the task|current task))?|"
    r"be quiet|quiet|shut up|enough|wait|hold on|pause)[.!]*$",
    re.I)
_DETAIL = re.compile(r"\b(?:why|how|explain|list|steps|detail|compare|difference)\b", re.I)


def spoken_text(answer, question=""):
    """Keep only the words worth saying. Drop greetings, memory tags, offers, and markdown."""
    text = re.sub(r"^\s*\[(?:Local Memory|Profile Memory)\]\s*", "", answer or "", flags=re.I)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[#*`>_•]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = _OFFER.sub("", text).strip()
    parts = [part.strip() for part in re.findall(r"[^.!?।]+[.!?।]?", text) if part.strip()]
    kept = []
    for part in parts:
        cleaned = part
        for _ in range(3):
            nxt = _FILLER.sub("", cleaned).strip(" ,")
            if nxt == cleaned:
                break
            cleaned = nxt
        if not re.search(r"[A-Za-z0-9\u0900-\u097f]", cleaned) or _JUNK.match(cleaned):
            continue
        kept.append(cleaned)
    if not kept:
        return ""
    limit = 4 if _DETAIL.search(question or "") else 2
    cap = 420 if limit == 4 else 200
    return " ".join(kept[:limit]).strip()[:cap]


def is_stop(text):
    """True when the person wants Atlas to stop talking or stop the current action."""
    cleaned = re.sub(r"^(?:hey[, ]+)?atlas[, ]+", "", (text or "").strip(), flags=re.I)
    return bool(_STOP.fullmatch(cleaned.strip()))


def is_echo(heard, spoken):
    """True when the microphone is hearing Atlas's own sentence."""
    if is_stop(heard):
        return False
    heard_words = re.findall(r"[a-z0-9']+", (heard or "").lower())
    spoken_words = set(re.findall(r"[a-z0-9']+", (spoken or "").lower()))
    if len(heard_words) < 3 or not spoken_words:
        return False
    overlap = sum(1 for word in heard_words if word in spoken_words) / len(heard_words)
    return overlap >= 0.6


def split_speech_clauses(text: str) -> list[str]:
    """Split spoken text into natural breath-sized clauses so Clause 1 plays sub-second while Clause 2 synthesizes."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    sentences = [s.strip() for s in re.findall(r"[^.!?।]+[.!?।]?", cleaned) if s.strip()]
    if not sentences:
        return [cleaned]
    clauses: list[str] = []
    for idx, sent in enumerate(sentences):
        # Micro-split the very first sentence at a crisp phrase so first audio starts ~2-3x faster
        if idx == 0 and len(sent) > 28:
            m = re.match(r"^(.{4,38}?[,;:—–])\s+(.+)$", sent)
            if not m:
                m = re.match(
                    r"^(.{12,48}?)\s+((?:by|to|for|with|at|into|and|but|so|because|while|when|which|that|or|from|using|through|via)\s+.+)$",
                    sent,
                    flags=re.I,
                )
            if not m:
                m = re.match(r"^(.{4,66}?[,;:—–])\s+(.+)$", sent)
            if m and len(m.group(2).strip()) >= 8:
                clauses.append(m.group(1).strip())
                clauses.append(m.group(2).strip())
                continue
        clauses.append(sent)
    return clauses


def _close_pa_holder(pa_holder: dict) -> None:
    stream = pa_holder.pop("stream", None)
    pa = pa_holder.pop("pa", None)
    pa_holder.pop("fmt", None)
    if stream is not None:
        try:
            stream.stop_stream()
            stream.close()
        except Exception:
            pass
    if pa is not None:
        try:
            pa.terminate()
        except Exception:
            pass


def _play_wav_bytes_direct(wav_bytes: bytes, volume: int, should_abort, pa_holder: dict | None = None) -> bool:
    """Zero-spawn-latency in-memory WAV playback via PyAudio in 35ms chunks with instant barge-in abort."""
    if _pa_mod is None or not wav_bytes or len(wav_bytes) < 64:
        return False
    own_holder = pa_holder is None
    holder = {} if pa_holder is None else pa_holder
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            if sampwidth != 2 or channels not in (1, 2):
                return False
            fmt_key = (channels, sampwidth, framerate)
            pa = holder.get("pa")
            if pa is None:
                pa = _pa_mod.PyAudio()
                holder["pa"] = pa
            stream = holder.get("stream")
            if stream is None or holder.get("fmt") != fmt_key:
                if stream is not None:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except Exception:
                        pass
                stream = pa.open(
                    format=pa.get_format_from_width(sampwidth),
                    channels=channels,
                    rate=framerate,
                    output=True,
                )
                holder["stream"] = stream
                holder["fmt"] = fmt_key
            chunk_frames = max(256, int(framerate * 0.035))
            gain = max(0.0, min(1.0, float(volume) / 100.0))
            use_np = gain < 0.99
            np_mod = None
            if use_np:
                try:
                    import numpy as _np
                    np_mod = _np
                except ImportError:
                    use_np = False
            while not should_abort():
                pcm = wf.readframes(chunk_frames)
                if not pcm:
                    break
                if use_np and np_mod is not None:
                    arr = (np_mod.frombuffer(pcm, dtype=np_mod.int16).astype(np_mod.float32) * gain).clip(-32768, 32767).astype(np_mod.int16)
                    pcm = arr.tobytes()
                stream.write(pcm)
        return True
    except Exception:
        return False
    finally:
        if own_holder:
            _close_pa_holder(holder)


class Player:
    """Play streamed or full replies clause-by-clause and stop within <40ms the moment the person barges in."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._temp = None
        self._gen = 0
        self._preparing = False
        self._playing_direct = False
        self.answer = ""
        self.engine = ""
        self.error = None

    def stop(self):
        with self._lock:
            self._gen += 1
            proc = self._proc
            temp = self._temp
            self._proc = None
            self._temp = None
            self._preparing = False
            self._playing_direct = False
            self.answer = ""
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        if temp:
            shutil.rmtree(temp, ignore_errors=True)

    def playing(self):
        with self._lock:
            if self._playing_direct:
                return True
            proc = self._proc
            temp = self._temp
        if proc is None:
            return False
        if proc.poll() is None:
            return True
        with self._lock:
            if self._proc is proc:
                self._proc = None
                self._temp = None
                self.answer = ""
        if temp:
            shutil.rmtree(temp, ignore_errors=True)
        return False

    def busy(self):
        with self._lock:
            preparing = self._preparing
            direct = self._playing_direct
        return preparing or direct or self.playing()

    def start(self, text, control, block=False, question="", on_first_audio=None):
        cleaned = (text or "").strip()
        if not control.get("audio_enabled", True) or not cleaned:
            self.stop()
            return ""
        clauses = split_speech_clauses(cleaned)
        return self.start_stream(clauses, control, block=block, question=question, initial_text=cleaned, on_first_audio=on_first_audio)

    def start_stream(self, clauses_iter, control, block=False, question="", initial_text="", on_first_audio=None):
        self.stop()
        if not control.get("audio_enabled", True):
            return ""
        with self._lock:
            gen = self._gen
            self.answer = (initial_text or "").strip()
            self.error = None
            self.engine = ""
            self._preparing = True

        audio_q: queue.Queue = queue.Queue(maxsize=3)
        volume = max(0, min(100, int(control.get("tts_volume", 90))))

        def _aborted() -> bool:
            with self._lock:
                return self._gen != gen

        def _producer():
            tmp_root = Path(__file__).resolve().parent / "data" / "tmp"
            tmp_root.mkdir(parents=True, exist_ok=True)
            temp_dir = Path(tempfile.mkdtemp(prefix="atlas-speech-", dir=str(tmp_root)))
            try:
                idx = 0
                for raw_clause in clauses_iter:
                    if _aborted():
                        break
                    clause = spoken_text(raw_clause, question) if not initial_text else str(raw_clause or "").strip()
                    if not clause:
                        continue
                    idx += 1
                    with self._lock:
                        if self._gen != gen:
                            break
                        if not initial_text:
                            self.answer = (self.answer + " " + clause).strip()
                    clause_folder = temp_dir / f"c{idx}"
                    clause_folder.mkdir(parents=True, exist_ok=True)
                    path, engine = _synthesize(clause, control, clause_folder, question=question)
                    wav_bytes = path.read_bytes() if path.suffix.lower() == ".wav" and path.is_file() else b""
                    audio_q.put((path, wav_bytes, engine))
            except Exception as exc:
                with self._lock:
                    if self._gen == gen:
                        self.error = exc
            finally:
                audio_q.put((None, b"", str(temp_dir)))

        def _consumer():
            cleanup_dir = ""
            first_fired = False
            pa_holder: dict = {}
            try:
                while not _aborted():
                    item = audio_q.get()
                    path, wav_bytes, meta = item
                    if path is None:
                        cleanup_dir = meta
                        break
                    engine = meta
                    with self._lock:
                        if self._gen != gen:
                            continue
                        self.engine = engine
                        self._playing_direct = True
                        self._preparing = False
                    if not first_fired and callable(on_first_audio):
                        first_fired = True
                        try:
                            on_first_audio()
                        except Exception:
                            pass
                    played_ok = False
                    if wav_bytes:
                        played_ok = _play_wav_bytes_direct(wav_bytes, volume, _aborted, pa_holder)
                    if not played_ok and not _aborted() and path.is_file():
                        ffplay = _find_ffplay()
                        if not ffplay:
                            raise RuntimeError("Audio player is unavailable")
                        with self._lock:
                            if self._gen != gen:
                                continue
                            proc = subprocess.Popen(
                                [ffplay, "-nodisp", "-autoexit", "-loglevel", "error", "-volume", str(volume), str(path)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            )
                            self._proc = proc
                        proc.wait(timeout=180)
                        with self._lock:
                            if self._proc is proc:
                                self._proc = None
            except Exception as exc:
                with self._lock:
                    if self._gen == gen:
                        self.error = exc
            finally:
                _close_pa_holder(pa_holder)
                # Drain producer if aborted early so temp folder cleans up cleanly
                while not cleanup_dir:
                    try:
                        p_item, _, m_item = audio_q.get(timeout=0.5)
                        if p_item is None:
                            cleanup_dir = m_item
                            break
                    except queue.Empty:
                        break
                with self._lock:
                    if self._gen == gen:
                        self._playing_direct = False
                        self._preparing = False
                        self.answer = ""
                if cleanup_dir:
                    shutil.rmtree(cleanup_dir, ignore_errors=True)

        prod_t = threading.Thread(target=_producer, daemon=True, name="atlas-tts-producer")
        cons_t = threading.Thread(target=_consumer, daemon=True, name="atlas-tts-player")
        prod_t.start()
        cons_t.start()
        if block:
            cons_t.join(timeout=200)
        return self.engine


def speak(answer, control, question=""):
    player = Player()
    player.start(spoken_text(answer, question), control, block=True, question=question)
    player.playing()
    if player.error:
        raise player.error
    return player.engine


def _status(payload):
    path = Path(__file__).resolve().parent / "data" / "speech-status.json"
    path.write_text(json.dumps(payload), encoding="utf-8")


def _synthesize(text, control, folder, question=""):
    """Write one audio file into folder and return its path and engine name."""
    global _GEMINI_TTS_BACKOFF_UNTIL
    text = (text or "").strip()
    if not text:
        raise RuntimeError("Nothing to say")
    # Atlas's responding voice is permanently locked in the backend to the trained Voicebox model.
    tts_engine = "voicebox" if not control.get("_internal_fallback") else "fallback"
    if tts_engine == "voicebox":
        try:
            audio = folder / "reply.wav"
            audio.write_bytes(voicebox_generate(text, "", question=question))
            _status({"engine": "voicebox", "locked": True, "fallback_error": ""})
            return audio, "voicebox"
        except Exception as exc:
            fallback_error = f"Voicebox unavailable: {type(exc).__name__}: {exc}"[:300]
            # Respect 100% Local-Only privacy mode on fallback: use offline Windows SAPI directly without touching Google/Gemini
            strict_local = False
            try:
                s_path = Path(__file__).resolve().parent / "data" / "settings.json"
                if s_path.is_file():
                    strict_local = str(json.loads(s_path.read_text(encoding="utf-8")).get("privacy_mode") or "").lower() == "local_only"
            except Exception:
                pass
            if strict_local:
                audio = folder / "reply.wav"
                _sapi_tts(text, audio)
                _status({"engine": "windows-sapi", "fallback_error": fallback_error})
                return audio, "windows-sapi"
            audio, engine = _synthesize(text, {**control, "tts_engine": "google", "_internal_fallback": "cloud"}, folder, question=question)
            _status({"engine": engine, "fallback_error": fallback_error})
            return audio, engine
    python = Path(__file__).resolve().parent.parent / "voice-live" / ".venv" / "Scripts" / "python.exe"
    if not python.exists():
        audio = folder / "reply.wav"
        _sapi_tts(text, audio)
        _status({"engine": "windows-sapi", "google_error": "Python voice venv missing"})
        return audio, "windows-sapi"
    audio = folder / "reply.wav"
    google_key = load_secret(Path(__file__).resolve().parent / "data" / "google-key.dpapi")
    engine = "google-translate"
    cloud_error = ""
    if google_key and time.monotonic() >= _GEMINI_TTS_BACKOFF_UNTIL:
        payload = {"contents": [{"parts": [{"text": "Say this the way a calm person would, sitting next to someone. Natural pace, warm, not an announcer, and no words beyond this: " + text[:4000]}]}],
                   "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                       "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}}}}
        request = urllib.request.Request(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-tts-preview:generateContent",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": google_key}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                result = json.load(response)
            pcm = base64.b64decode(result["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
            with wave.open(str(audio), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(24000)
                wav.writeframes(pcm)
            engine = "gemini-kore"
        except Exception as exc:
            _GEMINI_TTS_BACKOFF_UNTIL = time.monotonic() + 900.0
            cloud_error = f"Gemini female voice unavailable (bypassed 15m): {type(exc).__name__} {getattr(exc, 'code', '')}".strip()
    if engine != "gemini-kore":
        audio = folder / "reply.mp3"
        code = (
            "import socket, sys; _o = socket.getaddrinfo; "
            "socket.getaddrinfo = lambda h, p, f=0, t=0, pr=0, fl=0: "
            "(lambda r: [x for x in r if x[0] == socket.AF_INET] + [x for x in r if x[0] != socket.AF_INET])(_o(h, p, f, t, pr, fl)); "
            "from gtts import gTTS; gTTS(sys.stdin.read(), lang='en', tld='co.in').save(sys.argv[1])"
        )
        try:
            result = subprocess.run([str(python), "-c", code, str(audio)], input=text[:4000],
                                    text=True, encoding="utf-8", errors="replace", capture_output=True,
                                    timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                raise RuntimeError((result.stderr or "Google speech synthesis failed")[-500:])
        except Exception as gtts_exc:
            audio = folder / "reply.wav"
            _sapi_tts(text, audio)
            engine = "windows-sapi"
            cloud_error = (cloud_error + f" | gTTS fallback failed: {gtts_exc}").strip(" |")
    _status({"engine": engine, "google_error": cloud_error})
    return audio, engine
