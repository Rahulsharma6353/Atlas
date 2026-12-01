# Atlas — The AI That Learns How You Work

> **Your computer. Your memory. Your models. Your intelligence.**

Atlas is a local-first, model-independent **AI Desktop Operator** for Windows built around three signature capabilities:
1. **Atlas Missions (`atlas-core/mission_engine.py` + `mission-control.mjs`):** Outcome-based Mission Control with measurable targets, milestones, approved tools, resource budgets, verified `ExecutionResult` tracking, automatic outbound draft approval queuing, **Atlas Presence** signals, and **Night Shift** overnight research.
2. **Watch & Learn (`atlas-core/computer_use.py`):** Demonstrate a desktop workflow once, edit individual steps cleanly in the visual workflow editor, and replay with verified step-by-step completion.
3. **Portable Living Memory (`supermemory_engine.py` + `memory-vault/`):** Model-independent knowledge graph and plain-Markdown Obsidian vault that stays 100% yours whether you run local Ollama (`atlas-agent:latest`) or connected cloud models under explicit **Local-Only / Hybrid / Cloud-Enabled** privacy controls.

---

## One-Step Installation (`Setup-Atlas.bat`)

Anyone can download or clone Atlas and install the entire stack (Python runtime packages, Electron desktop shell, offline WeSpeaker ONNX voiceprint encoder, Supermemory SQLite Knowledge Graph, and default settings) in **one step**:

```powershell
git clone https://github.com/Rahulsharma6353/Atlas.git
cd Atlas
.\Setup-Atlas.bat
```

### What `Setup-Atlas.bat` Does Automatically
1. **Runtime Prerequisites:** Checks for Python 3.12+, Node.js LTS, FFmpeg, and **Ollama** (auto-installs any missing runtime via `winget`).
2. **Workspace & Settings Bootstrap:** Creates `atlas-core/data/settings.json` (defaulting to `atlas-agent:latest`), initializes `memory-vault/` folders, and seeds a starter guide note.
3. **Pre-Trained Atlas Voice Included Out of the Box:** Ships the 3 trained Atlas voice profiles (**`Atlas`**, **`Atlas English`**, **`Atlas Expressive`**), all 17 `.wav` reference voice clips (`models/atlas-voice/clips/`), and the portable **WeSpeaker ResNet34-LM** encoder (`models/voice-profile/speaker-encoder.onnx`) directly in the repository, plus automatically downloads the **Voicebox CUDA engine** and the **2.0 GB Fine-Tuned Atlas T3 Voice neural checkpoint** from [GitHub Release `v2.0.0`](https://github.com/Rahulsharma6353/Atlas/releases/tag/v2.0.0) so anyone can talk to Atlas in its trained voice immediately.
4. **Automatic Whisper Speech-to-Text Download:** Downloads offline **Faster-Whisper Large-v3-Turbo** (`Systran/faster-whisper-large-v3-turbo`) into `models/whisper/turbo` for instant voice commands and live chat mic dictation.
5. **Automatic Default LLM Download (`atlas-agent:latest`):** Downloads the **GLM-5.1 Distill 9B** multimodal GGUF weights (`Qwen3.5-9B-GLM5.1-Distill-v1-Q4_K_M` + `mmproj-F32`) and builds `glm5:9b` + `atlas-agent:latest` locally in Ollama.
6. **Native Desktop Shell & Supermemory Graph:** Installs the frameless Electron workspace (`atlas-dashboard/desktop-app/`), initializes `supermemory.sqlite3`, and launches **Atlas Dashboard** (`http://127.0.0.1:9120`).

> **Subsequent Launches:** Double-click `Start-Atlas-Dashboard.cmd` (native Electron app) or run `.\Start-Atlas.ps1` (headless backend + browser tab).
>
> **Optional Local LLM (Ollama):** Install [Ollama](https://ollama.com) and run `ollama create atlas -f Modelfile.atlas` (or connect OpenAI / Gemini / Anthropic / Grok inside **Settings → AI accounts**).

---

## System Architecture

```mermaid
flowchart TB
    subgraph UI["Atlas Native Desktop App (Electron + Nod-Inspired Dashboard)"]
        SIDE["Clean Primary Nav\n(Chat & Tasks + Agents + Group Chats)"]
        CHAT["Chat & Group Rooms\n(+ Structured Menu · Live Mic Dictation · Agent Side Panel)"]
        BROW["Per-Agent Isolated Live Browser\n(Tab Reuse unless 'new tab' requested)"]
        SET["Settings Hub\n(General · Connected Apps · AI Accounts · Voice Vault · Passwords · Memories)"]
    end

    subgraph CORE["Atlas Core Backend (atlas-core/server.py · Port 9120)"]
        ROUTER["Multi-Agent & Group Router\n(bot_api.py · bot_planner.py · Single-Target Persona Selection)"]
        VISION["Backend Screen & PC Operator\n(screen_context.py · computer_use.py · Continuous Desktop Context)"]
        OAUTH["Connected Apps & OAuth Tracker\n(oauth_apps.py + Electron Cookie Sync + GitHub CLI Sync)"]
        VOICE["Voice Engine & Locked Vault\n(voice_trainer.py · speech_output.py · Whisper Turbo + WeSpeaker + DPAPI)"]
        MEM["Supermemory Living Knowledge Graph\n(supermemory_engine.py · SQLite Facts/Relations + Obsidian Vault)"]
        PASS["DPAPI Password Vault\n(password_vault.py · PBKDF2-HMAC-SHA256 + Windows CryptProtectData)"]
    end

    SIDE --> ROUTER
    CHAT --> ROUTER
    CHAT --> VOICE
    BROW --> OAUTH
    SET --> OAUTH
    SET --> VOICE
    SET --> MEM
    SET --> PASS
    ROUTER --> VISION
    ROUTER --> MEM
```

---

## Key Features & UI/UX Design

### 1. Clean Workspace Navigation & Chat UX
- **Focused Left Sidebar:** Keeps primary navigation uncluttered with only **Chat** and **Tasks**, followed by **Agents** and **Group Chats**, while all configuration lives cleanly inside **Settings**.
- **Top `Atlas ›` Agent Inspector Panel:** Clicking the agent pill at the top of chat slides open a 392px right-hand inspector showing live status, model routing, skills, and memory stats.
- **Structured `+` Quick Actions Menu:** Organized into three clear groups (*Create & Attach*, *Browser & Computer*, *Memory & Chat*) with 6 focused actions instead of a cluttered list.
- **Live Mic Dictation in Chat:** Click the microphone icon inside any individual or group chat composer to stream live speech-to-text directly into that chat's input box via offline **Whisper Large-v3-Turbo**.
- **Continuous Backend Screen Context:** The composer stays clean (no cluttering eye toggle in the typing bar) while Atlas continuously maintains live desktop/window awareness in the backend (`screen_context.py`) whenever permitted in Settings.

### 2. Multi-Agent & Group Chat Intelligence
- **Targeted Group Replies:** Addressing a specific bot in a multi-agent room (e.g., *"AXL, what can you do?"* or `@axl`) routes execution **exclusively** to that agent using its own persona (`BotApi.select_room_responders` + `persona_override`), preventing duplicate echoes from other bots.
- **1-Click Group Deletion:** Delete any group chat cleanly via the trash icon in the sidebar or the **Delete group** action in the top header with a simple confirmation modal.

### 3. Live Isolated Browser & Real-Time Connected Apps
- **Smart Tab Reuse:** When a site (e.g., YouTube or GitHub) is already open in an agent's browser, follow-up commands (*"search ordinary music on YouTube"*) execute inside the **existing open tab** unless you explicitly ask to open a new tab.
- **Real-Time Connected Apps Tracking:** Connecting an app inside **Settings → Connected apps** opens an authenticated browser popup, monitors live session cookies (`logged_in`, `dotcom_user`, Google `SID`, etc.) plus local CLI sessions (`gh auth`), auto-closes on sign-in, and marks the app **Connected** with your active handle.

### 4. Locked Response Voice & Multi-Speaker Voice Vault
- **Permanently Fixed Response Voice:** Atlas's spoken reply voice is locked in the backend (`LOCKED_RESPONSE_VOICE = True` in `voicebox_client.py` / `speech_output.py`) so nobody can overwrite or switch the assistant's reply voice.
- **Multi-Speaker Audio & Video Training:** Upload audio (`.wav`, `.mp3`, `.m4a`, `.flac`, `.ogg`) or video clips (`.mp4`, `.mov`, `.mkv`, `.webm` up to 80 MB), select **which person/speaker** is speaking, and switch your active speaker recognition profile anytime.
- **DPAPI Password Lock:** Protect your voice profiles with a local password (`voice-vault-lock.dpapi`), identical in security to the Passwords Vault.

### 5. Supermemory Knowledge Graph & Decluttered Memory Views
- **Graph Map:** Sector-clustered interactive canvas separating source **Documents** and extracted **Atomic Facts** with `updates`, `extends`, and `derives` semantic edges and zero overlapping labels.
- **Structured View:** Clean category filter pills, sort selector, human-readable titles, and concise key-fact cards.
- **User Profile:** Deduplicated 4-card personal overview (*About You & Work*, *Preferences & Style*, *Projects, Tools & Stack*, *Current Focus*) with collapsible history.
- **Vault Explorer:** Sorted Markdown folders synced bidirectionally with portable `.md` files and collapsible note connection maps.

---

## Repository Structure

```text
Atlas/
├── Setup-Atlas.bat                  # Unified 1-click Windows installer & launcher
├── Start-Atlas-Dashboard.cmd        # Native Electron desktop launcher (any install path)
├── Start-Atlas.ps1                  # PowerShell backend + browser launcher
├── Check-Atlas.ps1                  # Health & service diagnostic script
├── Modelfile.atlas                  # Ollama local model definition for Atlas
├── agents/                          # Declarative agent registry & role definitions
├── app/                             # Desktop launcher & Windows sign-in startup tools
├── atlas-core/                      # Python HTTP/API backend (Port 9120)
│   ├── server.py                    # Core REST router & service orchestrator
│   ├── bot_api.py / bot_planner.py  # Multi-agent & group chat targeting engine
│   ├── bot_computer.py              # Per-bot live browser & tab-reuse controller
│   ├── computer_use.py              # Autonomous desktop operator & action loop
│   ├── screen_context.py            # Continuous backend screen & window vision
│   ├── oauth_apps.py                # Connected apps OAuth popup & live cookie sync
│   ├── supermemory_engine.py        # Living Knowledge Graph & Dream synthesis engine
│   ├── voice_trainer.py             # Multi-speaker audio/video voiceprint & dictation
│   ├── speech_output.py             # Locked backend TTS output pipeline
│   ├── password_vault.py            # DPAPI + PBKDF2 encrypted password vault
│   └── data/settings.example.json   # Clean default settings template
├── atlas-dashboard/                 # Frontend UI & Native Electron Shell
│   ├── index.html                   # Nod-inspired single-page workspace & settings UI
│   ├── memory-vault.mjs             # Graph Map, Structured View, Profile & Vault UI
│   └── desktop-app/                 # Electron main process, OAuth watcher & Island Bar
├── docs/                            # Detailed setup, architecture & security guides
│   ├── ARCHITECTURE.md              # End-to-end engineering walkthrough
│   ├── MEMORY_GRAPH_INSTALL_AND_GUIDE.md
│   └── VOICE_TRAINING_AND_SECURITY.md
├── guardian/                        # Self-healing process watchdog & snapshot recovery
├── installer/                       # C# native Windows Setup/Launcher source
├── knowledge-ingest/                # YouTube & web curriculum ingestion pipeline
├── models/                          # QLoRA fine-tuning & GLM-5 distillation configs
├── scripts/                         # install_atlas.ps1, repo validator & sync tools
├── skills/                          # Modular agent skill definitions
└── voice-live/                      # Continuous wake-word & full-duplex voice daemon
```

---

## Detailed Documentation

- **[How Atlas Works — Full Architecture Guide](docs/ARCHITECTURE.md)**
- **[How to Install & Use the Supermemory Graph Map](docs/MEMORY_GRAPH_INSTALL_AND_GUIDE.md)**
- **[Voice Training, Multi-Speaker Profiles & Voice Vault Security](docs/VOICE_TRAINING_AND_SECURITY.md)**

---

## Security & Privacy Guarantees

- **100% Local Vaults:** Passwords, OAuth cookies, chat logs, and speaker voiceprints stay on your machine encrypted via Windows **DPAPI (`CryptProtectData`)** and **PBKDF2-HMAC-SHA256**.
- **Zero-Secret Repository Policy:** Automated CI validation (`scripts/validate_repo.py`) blocks `.env`, `.dpapi`, `.sqlite`, `.jsonl`, API keys, and private chat state from ever being committed.
