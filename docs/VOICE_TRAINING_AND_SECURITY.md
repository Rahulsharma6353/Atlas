# Voice Training, Multi-Speaker Profiles & Voice Vault Security

Atlas separates **how Atlas speaks back to you** (permanently locked in the backend) from **how Atlas hears, dictates, and recognizes your speakers** (configurable, multi-speaker, and password-protected).

---

## 1. Pre-Bundled & Permanently Locked Response Voice

Atlas ships with its **already-trained speaking voice** right inside the repository and GitHub Releases so anyone who installs Atlas can talk to it immediately without training a TTS model first:

- **Included Directly in Git (`models/atlas-voice/`):**
  - All 17 trained Hindi, Hinglish, English, and Expressive reference `.wav` clips (`models/atlas-voice/clips/` + `transcripts.json`).
  - Pre-built Voicebox profile samples (`models/atlas-voice/data/profiles/` + `data/cache/`) and `data/voicebox.seed.sql` defining the 3 situation-aware voices: **`Atlas`**, **`Atlas English`**, and **`Atlas Expressive`**.
  - Portable **WeSpeaker ResNet34-LM** speaker encoder (`models/voice-profile/speaker-encoder.onnx`).
- **Auto-Downloaded on Install (`Setup-Atlas.bat` / GitHub Release `v2.0.0`):**
  - Fine-tuned 2.0 GB Chatterbox T3 checkpoint (`atlas-voice-t3-finetuned.safetensors.part0` + `.part1` from GitHub Release `v2.0.0`), Voicebox CUDA server, **Faster-Whisper Large-v3-Turbo** (`models/whisper/turbo`), and **GLM-5.1 Distill 9B** (`atlas-agent:latest`).
- **Hard-Locked in Backend:**
  - **`atlas-core/voicebox_client.py`:** Sets `LOCKED_RESPONSE_VOICE = True` and blocks `enroll_clone_clip()` so nobody can overwrite Atlas's trained reply voice.
  - **`atlas-core/speech_output.py` & `server.py`:** Forces `tts_engine = "voicebox"` and returns `HTTP 403` (`locked: true`) on `/api/voice/clone/upload`.

---

## 2. Live In-Chat Mic Dictation (Speech-to-Text into Active Chat)

Every individual agent chat and multi-agent group room includes a **Microphone button** (`#micBtn`) right inside the typing bar:

1. Open any chat (e.g., **Atlas**, **AXL**, or a **Group Chat**) and click the **Mic icon** in the composer.
2. Speak naturally — the button pulses while recording ~2.8-second WebM/Opus chunks from your microphone.
3. Each chunk streams to `POST /api/voice/dictate`, which runs **100% offline** through **Faster-Whisper Large-v3-Turbo** (`VoiceTrainer.transcribe_dictation`, with automatic Voicebox `/transcribe` fallback).
4. Transcribed text is inserted directly at your cursor inside `#chatInput` of that exact open chat so you can review, keep speaking, or press **Enter** to send.

---

## 3. Multi-Speaker Audio & Video Training

Atlas's **Speaker Voice Vault** (`atlas-core/voice_trainer.py`, schema `version: 2`) supports training and refining **multiple named speaker voices** from both **audio** and **video** recordings.

### Supported Upload Formats (Up to 80 MB per file)
- **Audio:** `.wav`, `.mp3`, `.m4a`, `.aac`, `.ogg`, `.flac`, `.webm`
- **Video (automatic audio track extraction via PyAV / FFmpeg):** `.mp4`, `.mov`, `.mkv`, `.avi`, `.webm`

### How Multi-Speaker Training Works
1. Open **Settings → Voice** and scroll to **Speaker Voice Vault & Multi-Voice Training**.
2. **Add People / Voices:** Type a person's name (e.g., *Primary Voice*, *Studio Mic*, or a second speaker) in **Add new person / voice** and click **+ Add Voice**.
3. **Select Who Is Speaking Before Upload:** In **Upload Audio or Video to Train**, choose the target speaker from the **Which voice is in this audio/video?** dropdown, then select one or more audio/video files.
4. **Offline Embedding & Refinement:**
   - Audio is decoded and resampled to `16 kHz` mono PCM, trimmed for silence, and transcribed via **Whisper Large-v3-Turbo** to adapt vocabulary prompts.
   - **WeSpeaker ResNet34-LM** (`models/voice-profile/speaker-encoder.onnx`) extracts a normalized `256-D` speaker voiceprint embedding.
   - Multiple clips for the same speaker are fused into a normalized centroid vector (`speaker_embedding_<id>.npy`), steadily improving recognition accuracy over time.
5. **Switch Active Voice Anytime:** Use the **Active Voice Profile** selector (`POST /api/voice/train/speaker/select`) to choose which trained speaker Atlas actively tracks, and toggle **Speaker Lock** (`POST /api/voice/train/verify-toggle`) to ignore background voices below your similarity threshold.

---

## 4. Password-Protected Voice Vault (DPAPI Encryption)

Just like **Settings → Passwords**, your trained speaker profiles and voice settings can be locked behind a local password (`data/voice-vault-lock.dpapi`):

- **Key Derivation:** `PBKDF2-HMAC-SHA256` with `240,000` iterations and a 16-byte cryptographic random salt (`os.urandom(16)`), verified in constant time via `hmac.compare_digest`.
- **OS-Level At-Rest Protection:** The salt + hash payload is encrypted with Windows **DPAPI (`CryptProtectData`)** bound to your local Windows user account.
- **Session Expiry & Instant Lock:** Unlocking issues an in-memory session valid for 30 minutes (`VOICE_UNLOCK_TTL = 1800s`), or you can click **Lock** immediately.
- **Protected Mutations:** While locked, all mutating endpoints (`/api/voice/train/upload`, `/speaker/add`, `/speaker/select`, `/speaker/delete`, `/verify-toggle`, `/reset`) return `HTTP 423 Locked` until unlocked with your password.

---

## 5. Voice & Vault API Summary

| Endpoint | Method | Auth | Purpose |
| :--- | :--- | :--- | :--- |
| `/api/voice/dictate` | `POST` | Open (Local) | Transcribes live chat mic audio into text for the active chat composer. |
| `/api/voice/train/status` | `GET` | Open (Local) | Returns lock state, fixed-response-voice flag, speakers list, and active speaker. |
| `/api/voice/train/password` | `POST` | Current PW (if set) | Sets or updates the DPAPI Voice Vault password. |
| `/api/voice/train/unlock` / `lock` | `POST` | Password | Unlocks (30m TTL) or immediately locks the Voice Vault. |
| `/api/voice/train/speaker/add` | `POST` | Unlocked | Creates a new named speaker profile. |
| `/api/voice/train/speaker/select` | `POST` | Unlocked | Switches the active speaker profile (`speaker_id`). |
| `/api/voice/train/speaker/delete` | `POST` | Unlocked | Removes a secondary speaker profile and its clips. |
| `/api/voice/train/upload` | `POST` | Unlocked | Uploads audio or video for a chosen `speaker_id` and updates its centroid voiceprint. |
