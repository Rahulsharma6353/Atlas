"""Portable offline Voice Trainer, Multi-Speaker Profiles, Dictation & DPAPI Voice Vault Lock for Atlas.

All models, voice samples, speaker embeddings, and Hinglish/Hindi/English adaptation
data live strictly inside `<AtlasRoot>/models/voice-profile/` and `<AtlasRoot>/models/whisper/`
so copying or installing Atlas on any PC carries the trained voices automatically with zero API keys.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
import urllib.request
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np

_LOCK = threading.RLock()
_ORT_SESSION = None
_MEL_FBANK = None
_UNLOCK_TOKENS: dict[str, float] = {}
UNLOCK_TTL_SECONDS = 900.0
SAMPLE_RATE = 16000
MAX_UPLOAD_BYTES = 80 * 1024 * 1024
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v", ".wmv"}

DEFAULT_PROFILE = {
    "version": 2,
    "owner_name": "Primary Speaker",
    "owner_only_mode": False,
    "threshold": 0.56,
    "language_mode": "hinglish",  # hinglish | auto | en | hi
    "encoder": "wespeaker-resnet34-lm",
    "embedding_dim": 256,
    "trained": False,
    "trained_at": None,
    "sample_count": 0,
    "intra_similarity": 0.0,
    "active_speaker_id": "all",
    "speakers": [],
    "wake_aliases": [],
    "custom_terms": [],
    "samples": [],
}


def _profile_dir(atlas_root: Path | None = None) -> Path:
    root = Path(atlas_root) if atlas_root is not None else Path(__file__).resolve().parent.parent
    d = root / "models" / "voice-profile"
    (d / "samples").mkdir(parents=True, exist_ok=True)
    return d


def _slug_speaker_id(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower()).strip("-")[:28]
    return s or ("voice-" + uuid4().hex[:6])


def _mel_filterbank(sr: int = SAMPLE_RATE, n_fft: int = 512, n_mels: int = 80, fmin: float = 20.0, fmax: float = 7600.0) -> np.ndarray:
    global _MEL_FBANK
    if _MEL_FBANK is not None:
        return _MEL_FBANK

    def hz_to_mel(hz):
        return 1127.0 * np.log(1.0 + hz / 700.0)

    def mel_to_hz(mel):
        return 700.0 * (np.exp(mel / 1127.0) - 1.0)

    mels = np.linspace(hz_to_mel(fmin), hz_to_mel(fmax), n_mels + 2)
    hz = mel_to_hz(mels)
    bins = np.floor((n_fft + 1) * hz / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center <= left:
            center = left + 1
        if right <= center:
            right = center + 1
        for k in range(left, min(center, fb.shape[1])):
            fb[m - 1, k] = (k - left) / float(center - left)
        for k in range(center, min(right, fb.shape[1])):
            fb[m - 1, k] = (right - k) / float(right - center)
    _MEL_FBANK = fb
    return fb


def compute_fbank80(samples: np.ndarray, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Compute Kaldi-compatible 80-bin log-Mel filterbank with utterance CMVN."""
    sig = np.asarray(samples, dtype=np.float32).reshape(-1)
    if sig.size < 400:
        sig = np.pad(sig, (0, 400 - sig.size))
    win = 400
    hop = 160
    if sig.size > sr:
        n_f = 1 + (sig.size - win) // hop
        if n_f > 4:
            frames_e = np.lib.stride_tricks.as_strided(
                sig, shape=(n_f, win), strides=(sig.strides[0] * hop, sig.strides[0])
            )
            rms = np.sqrt(np.mean(frames_e * frames_e, axis=1) + 1e-12)
            thr = max(0.008, float(np.percentile(rms, 30)) * 1.1)
            voiced = np.where(rms >= thr)[0]
            if voiced.size >= 8:
                start = max(0, int(voiced[0]) * hop - hop)
                end = min(sig.size, int(voiced[-1]) * hop + win + hop)
                if end - start >= 1600:
                    sig = sig[start:end]

    sig = np.append(sig[0], sig[1:] - 0.97 * sig[:-1]).astype(np.float32)
    n_frames = max(1, 1 + (sig.size - win) // hop)
    pad_len = (n_frames - 1) * hop + win - sig.size
    if pad_len > 0:
        sig = np.pad(sig, (0, pad_len))
    frames = np.lib.stride_tricks.as_strided(
        sig, shape=(n_frames, win), strides=(sig.strides[0] * hop, sig.strides[0])
    ).copy()
    frames -= frames.mean(axis=1, keepdims=True)
    window = np.hanning(win).astype(np.float32)
    frames *= window[None, :]

    spec = np.fft.rfft(frames, n=512, axis=1)
    power = (spec.real ** 2 + spec.imag ** 2).astype(np.float32)
    mel = np.matmul(power, _mel_filterbank(sr).T)
    log_mel = np.log(np.maximum(mel, 1e-10)).astype(np.float32)
    log_mel -= log_mel.mean(axis=0, keepdims=True)
    return log_mel


def decode_audio_to_16k(raw_bytes: bytes, filename: str = "sample.wav") -> np.ndarray:
    """Decode Audio OR Video (WAV/MP3/M4A/OGG/WEBM/FLAC/MP4/MOV/MKV/AVI) into 16 kHz mono float32."""
    if not raw_bytes or len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("Audio or video sample must be between 1 byte and 80 MB")

    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(raw_bytes), "rb") as w:
                ch = w.getnchannels()
                sw = w.getsampwidth()
                rate = w.getframerate()
                pcm = w.readframes(w.getnframes())
            if sw == 2 and rate == SAMPLE_RATE:
                arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                if ch > 1:
                    arr = arr.reshape(-1, ch).mean(axis=1)
                return arr
        except Exception:
            pass

    try:
        import av
        resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        chunks = []
        with av.open(io.BytesIO(raw_bytes)) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is None:
                raise ValueError("No audio track found in uploaded file")
            for frame in container.decode(stream):
                for rf in resampler.resample(frame):
                    chunks.append(rf.to_ndarray().reshape(-1))
        if chunks:
            pcm = np.concatenate(chunks).astype(np.float32) / 32768.0
            if pcm.size >= 1600:
                return pcm
    except Exception:
        pass

    import glob
    import shutil
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        la = os.environ.get("LOCALAPPDATA", "")
        hits = glob.glob(str(Path(la) / "Microsoft" / "WinGet" / "Packages" / "Gyan.FFmpeg*" / "*" / "bin" / "ffmpeg.exe"))
        ffmpeg = hits[0] if hits else None
    if not ffmpeg:
        raise RuntimeError("Could not decode uploaded audio/video format")
    ext = Path(filename or "audio.webm").suffix or ".webm"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / ("in" + ext)
        dst = Path(tmp) / "out.wav"
        src.write_bytes(raw_bytes)
        res = subprocess.run(
            [ffmpeg, "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "wav", str(dst)],
            capture_output=True, timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode != 0 or not dst.is_file():
            raise RuntimeError("Audio/video conversion failed")
        with wave.open(str(dst), "rb") as w:
            pcm = w.readframes(w.getnframes())
        return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def save_wav_16k(path: Path, samples: np.ndarray) -> float:
    clipped = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype(np.int16).tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm16)
    return round(float(clipped.size) / SAMPLE_RATE, 2)


class VoiceTrainer:
    """Manages multi-speaker enrollment (audio + video), DPAPI password protection, and offline dictation."""

    def __init__(self, atlas_root: Path | None = None):
        self.atlas_root = Path(atlas_root) if atlas_root is not None else Path(__file__).resolve().parent.parent
        self.dir = _profile_dir(self.atlas_root)
        self.samples_dir = self.dir / "samples"
        self.model_path = self.dir / "speaker-encoder.onnx"
        self.profile_path = self.dir / "voice-profile.json"
        self.emb_path = self.dir / "speaker_embedding.npy"
        self.lock_path = self.atlas_root / "atlas-core" / "data" / "voice-vault-lock.dpapi"
        self._centroid_cache: tuple[float, np.ndarray | None] = (0.0, None)
        self._profile_cache: tuple[float, dict[str, Any] | None] = (0.0, None)

    # ---------- DPAPI Voice Vault Password Protection ----------
    def _load_lock_record(self) -> dict[str, str] | None:
        try:
            import secret_store
            raw = secret_store.load(self.lock_path)
            if not raw:
                return None
            rec = json.loads(raw)
            if isinstance(rec, dict) and rec.get("salt") and rec.get("hash"):
                return rec
        except Exception:
            pass
        return None

    def password_configured(self) -> bool:
        return self._load_lock_record() is not None

    def is_unlocked(self, auth_token: str = "") -> bool:
        if not self.password_configured():
            return True
        tok = str(auth_token or "").strip()
        if not tok:
            return False
        now = time.monotonic()
        with _LOCK:
            expired = [k for k, exp in _UNLOCK_TOKENS.items() if exp < now]
            for k in expired:
                _UNLOCK_TOKENS.pop(k, None)
            exp = _UNLOCK_TOKENS.get(tok, 0.0)
            if exp >= now:
                _UNLOCK_TOKENS[tok] = now + UNLOCK_TTL_SECONDS
                return True
        return False

    def unlock_remaining_seconds(self, auth_token: str = "") -> int:
        if not self.password_configured():
            return 0
        tok = str(auth_token or "").strip()
        with _LOCK:
            exp = _UNLOCK_TOKENS.get(tok, 0.0)
        rem = int(max(0.0, exp - time.monotonic()))
        return rem

    def _require_unlocked(self, auth_token: str = "") -> None:
        if not self.is_unlocked(auth_token):
            raise PermissionError("Voice Vault is locked. Enter your Voice Password to train or modify voices.")

    @staticmethod
    def _hash_pw(password: str, salt_hex: str) -> str:
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 200_000)
        return dk.hex()

    def set_password(self, new_password: str, current_password: str = "", auth_token: str = "") -> dict[str, Any]:
        import secret_store
        pw = str(new_password or "")
        if len(pw) < 4 or len(pw) > 128:
            raise ValueError("Voice password must be at least 4 characters")
        existing = self._load_lock_record()
        if existing is not None and not self.is_unlocked(auth_token):
            cur = str(current_password or "")
            if not cur or not hmac.compare_digest(self._hash_pw(cur, existing["salt"]), existing["hash"]):
                raise PermissionError("Enter your current Voice Password first")
        salt_hex = secrets.token_bytes(16).hex()
        rec = {"salt": salt_hex, "hash": self._hash_pw(pw, salt_hex), "updated_at": round(time.time(), 2)}
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        secret_store.save(self.lock_path, json.dumps(rec))
        tok = secrets.token_urlsafe(24)
        with _LOCK:
            _UNLOCK_TOKENS[tok] = time.monotonic() + UNLOCK_TTL_SECONDS
        return {"ok": True, "unlock_token": tok, "expires_in": int(UNLOCK_TTL_SECONDS), "profile": self.status(tok)}

    def unlock(self, password: str) -> dict[str, Any]:
        rec = self._load_lock_record()
        if rec is None:
            tok = secrets.token_urlsafe(24)
            return {"ok": True, "unlock_token": tok, "expires_in": int(UNLOCK_TTL_SECONDS), "profile": self.status(tok)}
        pw = str(password or "")
        if not pw or not hmac.compare_digest(self._hash_pw(pw, rec["salt"]), rec["hash"]):
            raise PermissionError("Incorrect Voice Password")
        tok = secrets.token_urlsafe(24)
        with _LOCK:
            _UNLOCK_TOKENS[tok] = time.monotonic() + UNLOCK_TTL_SECONDS
        return {"ok": True, "unlock_token": tok, "expires_in": int(UNLOCK_TTL_SECONDS), "profile": self.status(tok)}

    def lock(self, auth_token: str = "") -> dict[str, Any]:
        with _LOCK:
            if auth_token:
                _UNLOCK_TOKENS.pop(str(auth_token), None)
            else:
                _UNLOCK_TOKENS.clear()
        return {"ok": True, "profile": self.status("")}

    # ---------- Embeddings & Multi-Speaker Profiles ----------
    def _get_session(self):
        global _ORT_SESSION
        if _ORT_SESSION is not None:
            return _ORT_SESSION
        if not self.model_path.is_file():
            return None
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        _ORT_SESSION = ort.InferenceSession(str(self.model_path), sess_options=opts, providers=["CPUExecutionProvider"])
        return _ORT_SESSION

    def extract_embedding(self, samples: np.ndarray) -> np.ndarray:
        feats = compute_fbank80(samples)
        sess = self._get_session()
        if sess is not None:
            inp_name = sess.get_inputs()[0].name
            out = sess.run(None, {inp_name: feats[None, :, :].astype(np.float32)})[0]
            emb = np.asarray(out, dtype=np.float32).reshape(-1)
        else:
            emb = np.concatenate([feats.mean(axis=0), feats.std(axis=0)]).astype(np.float32)
        norm = float(np.linalg.norm(emb))
        if norm > 1e-8:
            emb = emb / norm
        return emb

    def _speaker_emb_path(self, speaker_id: str) -> Path:
        safe = re.sub(r"[^a-z0-9_-]+", "", str(speaker_id or "primary").lower()) or "primary"
        return self.dir / f"speaker_embedding_{safe}.npy"

    @staticmethod
    def _normalize_speakers(prof: dict[str, Any]) -> None:
        owner = str(prof.get("owner_name") or "Primary Speaker").strip() or "Primary Speaker"
        speakers = list(prof.get("speakers") or [])
        if not speakers:
            speakers = [{
                "id": "primary",
                "name": f"{owner} (Voice 1)",
                "sample_count": 0,
                "trained": False,
                "intra_similarity": 0.0,
            }]
        by_id = {str(s.get("id")): s for s in speakers if isinstance(s, dict) and s.get("id")}
        if not by_id:
            by_id = {"primary": {"id": "primary", "name": f"{owner} (Voice 1)", "sample_count": 0, "trained": False, "intra_similarity": 0.0}}
        first_id = next(iter(by_id.keys()))
        for samp in prof.get("samples") or []:
            if isinstance(samp, dict):
                sid = str(samp.get("speaker_id") or "").strip()
                if not sid or sid not in by_id:
                    samp["speaker_id"] = first_id
                    samp["speaker_name"] = by_id[first_id]["name"]
                else:
                    samp["speaker_name"] = by_id[sid]["name"]
        prof["speakers"] = list(by_id.values())
        act = str(prof.get("active_speaker_id") or "all").strip()
        if act != "all" and act not in by_id:
            prof["active_speaker_id"] = "all"

    def load_profile(self) -> dict[str, Any]:
        with _LOCK:
            try:
                mtime = self.profile_path.stat().st_mtime
                if self._profile_cache[1] is not None and self._profile_cache[0] == mtime:
                    return deepcopy_json(self._profile_cache[1])
                raw = json.loads(self.profile_path.read_text(encoding="utf-8"))
                merged = deepcopy_json(DEFAULT_PROFILE)
                if isinstance(raw, dict):
                    merged.update(raw)
                self._normalize_speakers(merged)
                self._profile_cache = (mtime, merged)
                return deepcopy_json(merged)
            except (OSError, ValueError):
                merged = deepcopy_json(DEFAULT_PROFILE)
                self._normalize_speakers(merged)
                return merged

    def _save_profile(self, prof: dict[str, Any]) -> None:
        self._normalize_speakers(prof)
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.profile_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(prof, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.profile_path)
        self._profile_cache = (self.profile_path.stat().st_mtime, deepcopy_json(prof))

    def _load_centroid(self, path: Path | None = None) -> np.ndarray | None:
        target = path or self.emb_path
        try:
            if target == self.emb_path:
                mtime = target.stat().st_mtime
                if self._centroid_cache[1] is not None and self._centroid_cache[0] == mtime:
                    return self._centroid_cache[1]
            arr = np.load(str(target)).astype(np.float32).reshape(-1)
            norm = float(np.linalg.norm(arr))
            if norm > 1e-8:
                arr = arr / norm
            if target == self.emb_path:
                self._centroid_cache = (target.stat().st_mtime, arr)
            return arr
        except Exception:
            return None

    def _transcribe_samples(self, samples: np.ndarray, language_mode: str = "hinglish") -> str:
        """Run local offline Whisper Large-v3-Turbo directly on float32 16 kHz samples."""
        if samples.size < 3200 or float(np.max(np.abs(samples))) < 0.006:
            return ""
        lm = str(language_mode or "hinglish").strip().lower()
        lang = None if lm in ("hinglish", "auto") else ("hi" if lm.startswith("hi") else "en")
        try:
            import voice
            model = voice._load_whisper("turbo")
            segs, _ = model.transcribe(
                samples.astype(np.float32),
                beam_size=1,
                best_of=1,
                language=lang,
                vad_filter=True,
                condition_on_previous_text=False,
                initial_prompt=voice.build_whisper_prompt(),
            )
            txt = " ".join((s.text or "").strip() for s in segs if getattr(s, "no_speech_prob", 0.0) <= 0.80).strip()
            if txt:
                return txt
        except Exception:
            pass
        # Fallback: local Voicebox server /transcribe endpoint if running
        try:
            buf = io.BytesIO()
            clipped = np.clip(samples, -1.0, 1.0)
            with wave.open(buf, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SAMPLE_RATE)
                w.writeframes((clipped * 32767.0).astype(np.int16).tobytes())
            wav_bytes = buf.getvalue()
            boundary = "atlas-" + uuid4().hex
            body = (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\nturbo\r\n"
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"speech.wav\"\r\n"
                "Content-Type: audio/wav\r\n\r\n"
            ).encode() + wav_bytes + f"\r\n--{boundary}--\r\n".encode()
            req = urllib.request.Request(
                "http://127.0.0.1:17493/transcribe",
                data=body,
                method="POST",
                headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                return str(json.loads(resp.read()).get("text") or "").strip()
        except Exception:
            return ""

    def transcribe_dictation(self, raw_bytes: bytes, filename: str = "dictation.webm", language_mode: str = "") -> dict[str, Any]:
        """Transcribe spoken chat dictation audio offline into text for the active chat input."""
        samples = decode_audio_to_16k(raw_bytes, filename)
        dur = round(float(samples.size) / SAMPLE_RATE, 2)
        if dur < 0.25:
            return {"ok": True, "text": "", "duration_s": dur}
        prof = self.load_profile()
        lm = language_mode or str(prof.get("language_mode") or "hinglish")
        text = self._transcribe_samples(samples, lm)
        return {"ok": True, "text": text, "duration_s": dur}

    @staticmethod
    def _learn_from_pair(transcript: str, expected: str, prof: dict[str, Any]) -> None:
        wake_aliases = list(prof.get("wake_aliases") or [])
        custom_terms = list(prof.get("custom_terms") or [])
        seen_a = {a.lower() for a in wake_aliases}
        seen_t = {t.lower() for t in custom_terms}

        if expected:
            for tok in re.findall(r"[^\W_]{3,28}", expected, re.UNICODE):
                if tok.lower() not in seen_t and tok.lower() not in ("the", "and", "for", "you", "this", "that", "atlas"):
                    seen_t.add(tok.lower())
                    custom_terms.append(tok)
            if re.search(r"\b(?:atlas|एटलस|अटलस)\b", expected, re.I) and transcript:
                first = re.split(r"[\s,.:;!?-]+", transcript.strip())[0]
                if 2 <= len(first) <= 16 and first.lower() not in ("atlas", "hey", "hi", "hello", "ok", "okay") and first.lower() not in seen_a:
                    seen_a.add(first.lower())
                    wake_aliases.append(first)
        if transcript:
            for tok in re.findall(r"[^\W_]{4,24}", transcript, re.UNICODE):
                if tok.lower() not in seen_t and len(custom_terms) < 60:
                    seen_t.add(tok.lower())
                    custom_terms.append(tok)
        prof["wake_aliases"] = wake_aliases[:24]
        prof["custom_terms"] = custom_terms[:60]

    def train_profile(self, *, auth_token: str = "", check_lock: bool = False) -> dict[str, Any]:
        """Recompute L2-normalized per-speaker and active centroids from enrolled samples."""
        if check_lock:
            self._require_unlocked(auth_token)
        with _LOCK:
            prof = self.load_profile()
            kept = []
            all_embs = []
            per_speaker: dict[str, list[np.ndarray]] = {}
            for item in prof.get("samples") or []:
                fpath = self.samples_dir / str(item.get("filename") or "")
                if not fpath.is_file():
                    continue
                try:
                    samples = decode_audio_to_16k(fpath.read_bytes(), fpath.name)
                    if samples.size < 4000:
                        continue
                    emb = self.extract_embedding(samples)
                    all_embs.append(emb)
                    sid = str(item.get("speaker_id") or "primary")
                    per_speaker.setdefault(sid, []).append(emb)
                    kept.append(item)
                except Exception:
                    continue
            prof["samples"] = kept
            prof["sample_count"] = len(kept)

            speakers = list(prof.get("speakers") or [])
            for sp in speakers:
                sid = str(sp.get("id") or "primary")
                sp_embs = per_speaker.get(sid) or []
                sp["sample_count"] = len(sp_embs)
                sp_path = self._speaker_emb_path(sid)
                if sp_embs:
                    mat = np.stack(sp_embs, axis=0)
                    c = mat.mean(axis=0).astype(np.float32)
                    nrm = float(np.linalg.norm(c))
                    if nrm > 1e-8:
                        c /= nrm
                    tmp_s = sp_path.with_suffix(".tmp.npy")
                    np.save(str(tmp_s), c)
                    os.replace(tmp_s, sp_path)
                    sp["trained"] = True
                    sp["intra_similarity"] = round(float(np.mean([float(np.dot(e, c)) for e in sp_embs])), 3)
                else:
                    sp_path.unlink(missing_ok=True)
                    sp["trained"] = False
                    sp["intra_similarity"] = 0.0
            prof["speakers"] = speakers

            active_id = str(prof.get("active_speaker_id") or "all")
            chosen_embs = per_speaker.get(active_id) if (active_id != "all" and per_speaker.get(active_id)) else all_embs
            if chosen_embs:
                mat = np.stack(chosen_embs, axis=0)
                centroid = mat.mean(axis=0).astype(np.float32)
                norm = float(np.linalg.norm(centroid))
                if norm > 1e-8:
                    centroid /= norm
                tmp = self.emb_path.with_suffix(".tmp.npy")
                np.save(str(tmp), centroid)
                os.replace(tmp, self.emb_path)
                self._centroid_cache = (self.emb_path.stat().st_mtime, centroid)
                sims = [float(np.dot(e, centroid)) for e in chosen_embs]
                prof["trained"] = True
                prof["trained_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                prof["embedding_dim"] = int(centroid.size)
                prof["encoder"] = "wespeaker-resnet34-lm" if self.model_path.is_file() else "mfcc-fallback"
                prof["intra_similarity"] = round(float(np.mean(sims)), 3)
            else:
                self.emb_path.unlink(missing_ok=True)
                self._centroid_cache = (0.0, None)
                prof["trained"] = False
                prof["trained_at"] = None
                prof["intra_similarity"] = 0.0
            self._save_profile(prof)
            return self.status(auth_token)

    def add_speaker(self, name: str, *, auth_token: str = "") -> dict[str, Any]:
        self._require_unlocked(auth_token)
        clean = str(name or "").strip()[:60]
        if not clean:
            raise ValueError("Enter a person or voice name (e.g. Speaker 2)")
        with _LOCK:
            prof = self.load_profile()
            speakers = list(prof.get("speakers") or [])
            base_id = _slug_speaker_id(clean)
            existing_ids = {str(s.get("id")) for s in speakers}
            sid = base_id if base_id not in existing_ids else f"{base_id}-{uuid4().hex[:4]}"
            rec = {"id": sid, "name": clean, "sample_count": 0, "trained": False, "intra_similarity": 0.0}
            speakers.append(rec)
            prof["speakers"] = speakers
            prof["active_speaker_id"] = sid
            self._save_profile(prof)
        return {"ok": True, "speaker": rec, "profile": self.status(auth_token)}

    def select_speaker(self, speaker_id: str, *, auth_token: str = "") -> dict[str, Any]:
        self._require_unlocked(auth_token)
        sid = str(speaker_id or "all").strip()
        with _LOCK:
            prof = self.load_profile()
            valid_ids = {str(s.get("id")) for s in (prof.get("speakers") or [])}
            if sid != "all" and sid not in valid_ids:
                raise ValueError("Unknown voice profile")
            prof["active_speaker_id"] = sid
            if sid != "all":
                sp = next((s for s in prof["speakers"] if s.get("id") == sid), None)
                if sp and sp.get("name"):
                    prof["owner_name"] = str(sp["name"]).split("(")[0].strip() or prof["owner_name"]
            self._save_profile(prof)
        return {"ok": True, "profile": self.train_profile(auth_token=auth_token)}

    def delete_speaker(self, speaker_id: str, *, auth_token: str = "") -> dict[str, Any]:
        self._require_unlocked(auth_token)
        sid = str(speaker_id or "").strip()
        with _LOCK:
            prof = self.load_profile()
            speakers = list(prof.get("speakers") or [])
            if len(speakers) <= 1:
                raise ValueError("Keep at least one voice profile")
            if not any(s.get("id") == sid for s in speakers):
                raise ValueError("Voice profile not found")
            prof["speakers"] = [s for s in speakers if s.get("id") != sid]
            kept_samples = []
            for item in prof.get("samples") or []:
                if item.get("speaker_id") == sid:
                    (self.samples_dir / str(item.get("filename") or "")).unlink(missing_ok=True)
                else:
                    kept_samples.append(item)
            prof["samples"] = kept_samples
            self._speaker_emb_path(sid).unlink(missing_ok=True)
            if prof.get("active_speaker_id") == sid:
                prof["active_speaker_id"] = "all"
            self._save_profile(prof)
        return {"ok": True, "profile": self.train_profile(auth_token=auth_token)}

    def add_sample(
        self,
        filename: str,
        raw_bytes: bytes,
        *,
        expected_text: str = "",
        transcribe: bool = True,
        speaker_id: str = "",
        speaker_name: str = "",
        auth_token: str = "",
    ) -> dict[str, Any]:
        """Upload or record an audio OR video voice sample for a selected person/voice and train immediately."""
        self._require_unlocked(auth_token)
        samples = decode_audio_to_16k(raw_bytes, filename)
        duration = round(float(samples.size) / SAMPLE_RATE, 2)
        if duration < 0.6:
            raise ValueError("Sample is too short (record or upload at least 1–3 seconds of speech)")
        if duration > 180.0:
            samples = samples[: SAMPLE_RATE * 180]
            duration = 180.0

        ext_low = (Path(filename or "").suffix or "").lower()
        media_kind = "video" if ext_low in VIDEO_EXTS else "audio"

        sid = uuid4().hex[:12]
        safe_base = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(filename or "voice").stem).strip("-")[:32] or "voice"
        wav_name = f"{safe_base}-{sid}.wav"
        wav_path = self.samples_dir / wav_name
        duration = save_wav_16k(wav_path, samples)

        with _LOCK:
            prof = self.load_profile()
            speakers = list(prof.get("speakers") or [])
            target_sp_id = str(speaker_id or "").strip()
            clean_sp_name = str(speaker_name or "").strip()[:60]
            if clean_sp_name and (not target_sp_id or target_sp_id == "__new__"):
                existing = next((s for s in speakers if str(s.get("name") or "").lower() == clean_sp_name.lower()), None)
                if existing:
                    target_sp_id = str(existing["id"])
                else:
                    new_id = _slug_speaker_id(clean_sp_name)
                    if any(s.get("id") == new_id for s in speakers):
                        new_id = f"{new_id}-{uuid4().hex[:4]}"
                    speakers.append({"id": new_id, "name": clean_sp_name, "sample_count": 0, "trained": False, "intra_similarity": 0.0})
                    prof["speakers"] = speakers
                    target_sp_id = new_id
            if not target_sp_id or target_sp_id == "all" or not any(s.get("id") == target_sp_id for s in speakers):
                act = str(prof.get("active_speaker_id") or "")
                target_sp_id = act if (act and act != "all" and any(s.get("id") == act for s in speakers)) else str(speakers[0]["id"])
            sp_obj = next((s for s in speakers if s.get("id") == target_sp_id), speakers[0])

            lang_mode = str(prof.get("language_mode") or "hinglish")
            transcript = self._transcribe_samples(samples, lang_mode) if transcribe else ""
            entry = {
                "id": sid,
                "filename": wav_name,
                "source_filename": Path(filename or wav_name).name[:80],
                "media_kind": media_kind,
                "speaker_id": target_sp_id,
                "speaker_name": sp_obj.get("name") or "Primary",
                "duration_s": duration,
                "expected_text": str(expected_text or "").strip()[:240],
                "transcript": transcript[:300],
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            prof.setdefault("samples", []).append(entry)
            self._learn_from_pair(transcript, entry["expected_text"], prof)
            self._save_profile(prof)

        st = self.train_profile(auth_token=auth_token)
        return {"ok": True, "sample": entry, "profile": st}

    def delete_sample(self, sample_id: str, *, auth_token: str = "") -> dict[str, Any]:
        self._require_unlocked(auth_token)
        sid = str(sample_id or "").strip()
        with _LOCK:
            prof = self.load_profile()
            kept = []
            removed = False
            for item in prof.get("samples") or []:
                if item.get("id") == sid:
                    removed = True
                    (self.samples_dir / str(item.get("filename") or "")).unlink(missing_ok=True)
                else:
                    kept.append(item)
            if not removed:
                raise ValueError("Voice sample not found")
            prof["samples"] = kept
            self._save_profile(prof)
        return {"ok": True, "profile": self.train_profile(auth_token=auth_token)}

    def update_config(self, payload: dict[str, Any], *, auth_token: str = "") -> dict[str, Any]:
        tok = str(auth_token or payload.get("auth_token") or "")
        self._require_unlocked(tok)
        with _LOCK:
            prof = self.load_profile()
            if "owner_name" in payload:
                name = str(payload["owner_name"] or "").strip()[:60]
                if name:
                    prof["owner_name"] = name
            if "owner_only_mode" in payload:
                prof["owner_only_mode"] = bool(payload["owner_only_mode"])
            if "threshold" in payload:
                thr = float(payload["threshold"])
                if not 0.30 <= thr <= 0.90:
                    raise ValueError("Threshold must be between 0.30 and 0.90")
                prof["threshold"] = round(thr, 2)
            if "language_mode" in payload:
                lm = str(payload["language_mode"] or "hinglish").strip().lower()
                if lm not in ("hinglish", "auto", "en", "hi"):
                    raise ValueError("Choose hinglish, auto, en, or hi")
                prof["language_mode"] = lm
            if "active_speaker_id" in payload:
                sid = str(payload["active_speaker_id"] or "all").strip()
                valid_ids = {str(s.get("id")) for s in (prof.get("speakers") or [])}
                if sid == "all" or sid in valid_ids:
                    prof["active_speaker_id"] = sid
            if "custom_terms" in payload and isinstance(payload["custom_terms"], list):
                prof["custom_terms"] = [str(t).strip()[:32] for t in payload["custom_terms"] if str(t).strip()][:60]
            self._save_profile(prof)
        return self.train_profile(auth_token=tok)

    def verify_samples(self, samples: np.ndarray) -> dict[str, Any]:
        """Score live speech against the selected speaker voiceprint (or all enrolled voices)."""
        prof = self.load_profile()
        thr = float(prof.get("threshold", 0.56))
        if not prof.get("trained"):
            return {"trained": False, "matched": True, "score": 1.0, "threshold": thr, "owner_name": prof.get("owner_name", "Owner")}
        if samples.size < 4000:
            return {"trained": True, "matched": True, "score": 0.0, "threshold": thr, "owner_name": prof.get("owner_name", "Owner"), "short": True}
        emb = self.extract_embedding(samples)
        active_id = str(prof.get("active_speaker_id") or "all")
        speakers = list(prof.get("speakers") or [])

        candidates: list[tuple[str, str, np.ndarray]] = []
        if active_id != "all":
            sp = next((s for s in speakers if s.get("id") == active_id), None)
            c = self._load_centroid(self._speaker_emb_path(active_id))
            if sp and c is not None and c.size == emb.size:
                candidates.append((active_id, str(sp.get("name") or prof.get("owner_name", "Owner")), c))
        else:
            for sp in speakers:
                sid = str(sp.get("id") or "")
                c = self._load_centroid(self._speaker_emb_path(sid))
                if c is not None and c.size == emb.size:
                    candidates.append((sid, str(sp.get("name") or prof.get("owner_name", "Owner")), c))

        if not candidates:
            c = self._load_centroid()
            if c is None or c.size != emb.size:
                return {"trained": False, "matched": True, "score": 1.0, "threshold": thr, "owner_name": prof.get("owner_name", "Owner")}
            candidates.append(("primary", str(prof.get("owner_name", "Owner")), c))

        best_sid, best_name, best_score = "", "", -1.0
        for sid, sname, c in candidates:
            sc = float(np.dot(emb, c))
            if sc > best_score:
                best_sid, best_name, best_score = sid, sname, sc

        return {
            "trained": True,
            "matched": best_score >= thr,
            "score": round(best_score, 3),
            "threshold": thr,
            "owner_name": best_name or prof.get("owner_name", "Owner"),
            "speaker_id": best_sid,
        }

    def verify_audio_bytes(self, raw_bytes: bytes, filename: str = "test.wav") -> dict[str, Any]:
        samples = decode_audio_to_16k(raw_bytes, filename)
        res = self.verify_samples(samples)
        prof = self.load_profile()
        res["transcript"] = self._transcribe_samples(samples, str(prof.get("language_mode") or "hinglish"))
        res["duration_s"] = round(float(samples.size) / SAMPLE_RATE, 2)
        return res

    def status(self, auth_token: str = "") -> dict[str, Any]:
        prof = self.load_profile()
        whisper_dir = self.atlas_root / "models" / "whisper" / "turbo"
        pw_set = self.password_configured()
        unlocked = self.is_unlocked(auth_token)
        return {
            **prof,
            "response_voice_locked": True,
            "response_voice_label": "Atlas Trained Custom Voice (Locked in Backend)",
            "password_configured": pw_set,
            "unlocked": unlocked,
            "unlock_remaining_seconds": self.unlock_remaining_seconds(auth_token),
            "portable_dir": str(self.dir),
            "whisper_ready": (whisper_dir / "model.bin").is_file(),
            "whisper_dir": str(whisper_dir),
            "speaker_model_ready": self.model_path.is_file(),
            "speaker_model_mb": round(self.model_path.stat().st_size / (1024 * 1024), 1) if self.model_path.is_file() else 0.0,
        }


def deepcopy_json(obj: Any) -> Any:
    return json.loads(json.dumps(obj))


_TRAINER: VoiceTrainer | None = None
_TRAINER_LOCK = threading.Lock()


def trainer(atlas_root: Path | None = None) -> VoiceTrainer:
    global _TRAINER
    with _TRAINER_LOCK:
        target = Path(atlas_root) if atlas_root is not None else Path(__file__).resolve().parent.parent
        if _TRAINER is None or _TRAINER.atlas_root.resolve() != target.resolve():
            _TRAINER = VoiceTrainer(target)
        return _TRAINER
