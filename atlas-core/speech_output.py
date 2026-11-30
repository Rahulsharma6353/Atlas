"""Spoken replies for Atlas, with local Voicebox and Google options."""
import base64
import glob
import json
import os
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


class Player:
    """Play one reply and stop it the moment the person talks or says stop."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._temp = None
        self._gen = 0
        self._preparing = False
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
            self.answer = ""
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        if temp:
            shutil.rmtree(temp, ignore_errors=True)

    def playing(self):
        with self._lock:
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
        return preparing or self.playing()

    def start(self, text, control, block=False, question=""):
        self.stop()
        text = (text or "").strip()
        if not control.get("audio_enabled", True) or not text:
            return ""
        with self._lock:
            gen = self._gen
            self.answer = text
            self.error = None
            self.engine = ""
            self._preparing = True

        def run():
            temp = None
            try:
                tmp_root = Path(__file__).resolve().parent / "data" / "tmp"
                tmp_root.mkdir(parents=True, exist_ok=True)
                temp = tempfile.mkdtemp(prefix="atlas-speech-", dir=str(tmp_root))
                path, engine = _synthesize(text, control, Path(temp), question=question)
                player = _find_ffplay()
                if not player:
                    raise RuntimeError("Audio player is unavailable")
                volume = max(0, min(100, int(control.get("tts_volume", 90))))
                with self._lock:
                    if self._gen != gen:
                        return
                    proc = subprocess.Popen(
                        [player, "-nodisp", "-autoexit", "-loglevel", "error", "-volume", str(volume), str(path)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    self._proc = proc
                    self._temp = temp
                    self.engine = engine
                    temp = None
                    self._preparing = False
                if block:
                    proc.wait(timeout=180)
            except Exception as exc:
                with self._lock:
                    if self._gen == gen:
                        self.error = exc
            finally:
                with self._lock:
                    if self._gen == gen:
                        self._preparing = False
                if temp:
                    shutil.rmtree(temp, ignore_errors=True)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        if block:
            thread.join(timeout=200)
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
    tts_engine = "voicebox"
    if tts_engine == "voicebox":
        try:
            audio = folder / "reply.wav"
            audio.write_bytes(voicebox_generate(text, "", question=question))
            _status({"engine": "voicebox", "locked": True, "fallback_error": ""})
            return audio, "voicebox"
        except Exception as exc:
            fallback_error = f"Voicebox unavailable: {type(exc).__name__}: {exc}"[:300]
            audio, engine = _synthesize(text, {**control, "tts_engine": "google"}, folder, question=question)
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
