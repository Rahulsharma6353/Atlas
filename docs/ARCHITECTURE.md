# How Atlas Works — Complete Architecture & Subsystem Guide

This document explains how every layer of **Atlas AI Desktop OS** works end-to-end, from startup and UI routing to multi-agent execution, continuous backend screen vision, live browser control, OAuth session tracking, memory graph consolidation, and self-healing recovery.

---

## 1. End-to-End Request & Execution Flow

```mermaid
sequenceDiagram
    participant User
    participant UI as Electron + Dashboard UI
    participant Core as atlas-core/server.py (:9120)
    participant Plan as bot_api.py + bot_planner.py
    participant Tools as Browser / PC Vision / Apps
    participant Mem as Supermemory Graph + Vault

    User->>UI: Types or dictates (Mic -> Whisper) in Chat / Group Room
    UI->>Core: POST /api/bots/chat or /api/bots/rooms/<id>/send
    Core->>Plan: Select responder(s) & persona override
    Plan->>Mem: Retrieve User Profile + relevant Graph Facts
    Plan->>Tools: Read backend screen context / reuse open browser tab / run skill
    Tools-->>Plan: Structured observation / DOM state / action result
    Plan-->>UI: Reply rendered under target agent ( + locked Voicebox TTS if enabled )
    Core->>Mem: Persist turn & update Dynamic Context / Atomic Facts
```

---

## 2. Core Subsystems in Detail

### A. Startup & Native Desktop Shell (`app/atlas_launcher.py` & `atlas-dashboard/desktop-app/`)
1. **Single-Instance Loopback Lock:** `atlas_launcher.py` acquires an inter-process file lock (`logs/desktop-launcher.lock`) and verifies `http://127.0.0.1:9120/api/health` without proxy or redirect hijacking.
2. **Backend Daemon:** Spawns `atlas-core/server.py` headlessly via `pythonw.exe` when port `9120` is offline.
3. **Electron Workspace (`main.cjs`):**
   - Renders the frameless workspace (`index.html`), registers global shortcuts (`Ctrl+Shift+Space`), manages the System Tray menu, and coordinates the optional Top Island Bar (`island.cjs`).
   - Monitors Chromium `session.defaultSession.cookies` on navigation events in real time so Connected Apps update automatically the moment you sign into a service.

### B. Workspace UI & Layout Engine (`atlas-dashboard/index.html`)
- **Clean 2-Item Primary Rail:** Left navigation exposes **Chat** and **Tasks** at the top, followed by individual **Agents** and **Group Chats**. All system configuration lives inside **Settings** (`General`, `Connected apps`, `AI accounts`, `Voice`, `Passwords`, `Memories`).
- **Dynamic CSS Grid Workspace:**
  - Normal chat: `sidebar + main chat column`.
  - Clicking top **`Atlas ›` (`#botPill`)**: transitions `.app` to `var(--side) minmax(320px,1fr) 392px`, sliding open `#botPanel` with live agent details, skills, and controls.
  - Opening **Live Browser (`#botComputerDock`)**: expands a dedicated interactive browser split beside chat (and supports full 4-column view if the inspector panel is also opened).
- **Structured `+` Composer Menu (`#plusMenu`):** Groups composer tools into *Create & Attach* (file upload, image studio), *Browser & Computer* (live website browse, autonomous PC task), and *Memory & Chat* (memory search, clear chat).

### C. Multi-Agent & Group Chat Targeting (`atlas-core/bot_api.py` & `bot_planner.py`)
- Each bot in `agents/registry.json` and `bot_store.py` has its own role, system prompt, skill permissions, chat log, knowledge store, and browser context.
- **Group Chat Responder Selection (`BotApi.select_room_responders`):**
  - Parses `@mentions`, exact agent names, hyphenated prefixes (e.g., `axl` matching `axl-3`), and natural salutations (*"AXL, tell me what you do"*).
  - If one or more specific agents are addressed, **only** those agents execute.
  - All room members only reply together when the user explicitly broadcasts (*"everyone"*, *"both"*, *"each other"*).
  - Each responder receives a strict `persona_override` in `bot_planner.py` so every agent speaks authentically in its own identity and role.

### D. Continuous Backend Screen Vision & Autonomous PC Operator (`screen_context.py` & `computer_use.py`)
- **Backend-Always Vision:** Even with the eye icon removed from the chat typing bar for a cleaner UI, `screen_context.py` and `screen_watch.py` remain active in the backend whenever `screen_access_enabled` is `true` in `settings.json`.
- Atlas inspects active window titles, UI hierarchy, and desktop screenshots on demand to answer questions about what is currently on screen or execute multi-step GUI workflows via `computer_use.py` (with an instant emergency stop at `/api/computer-use/stop`).

### E. Live Isolated Browser & Smart Tab Reuse (`atlas-core/bot_computer.py`)
- Replaces static step logs with an interactive live browser view (`BrowserView` / Chromium session) per agent.
- **Active-Tab Reuse Rule:** Before opening a URL or running a search (e.g., YouTube, Google, GitHub), `bot_computer.py` checks currently open tabs for a matching domain. If already open, Atlas navigates/searches **inside that existing tab** instead of spawning duplicate tabs — only opening a new tab when the user explicitly says *"in a new tab"*.

### F. Real-Time Connected Apps & OAuth Tracking (`atlas-core/oauth_apps.py` + `main.cjs`)
Connected Apps use three synchronized detection layers so status is always accurate:
1. **Live Electron Cookie Sync (`POST /api/oauth/session-sync`):** Whenever you sign into GitHub, Google Workspace, Notion, Slack, LinkedIn, X, etc. inside an Atlas Auth Popup or Built-in Browser, `main.cjs` inspects authenticated session cookies (`logged_in`, `dotcom_user`, `SID`, `li_at`, `auth_token`, etc.), auto-closes the login popup, and marks the app **Connected**.
2. **Win32 Shared-Lock Browser Cookie Reader (`_copy_file_win32_shared`):** Uses Windows `CreateFileW` with `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE` so Chromium's exclusive file lock never blocks session discovery (`[WinError 32]` eliminated).
3. **GitHub CLI Sync (`POST /api/oauth/github/gh-sync`):** Directly queries `gh auth` to verify and display the exact connected GitHub handle and profile name.

### G. Supermemory Knowledge Graph (`supermemory_engine.py`) & Voice Vault (`voice_trainer.py`)
- **Memory Layer:** Combines SQLite relational graph storage (`memory_facts` + `memory_relations`) with plain Markdown files (`memory-vault/`) so knowledge is simultaneously queryable by LLMs and readable by humans in **Graph Map**, **Structured View**, **User Profile**, and **Vault Explorer**.
- **Voice Layer:** Locks spoken TTS replies to the owner's backend voice while enabling live Whisper Turbo chat dictation and DPAPI password-protected multi-speaker voiceprint training from audio and video files.

### H. Self-Healing Guardian (`guardian/atlas_system_guardian.py`)
- Continuously monitors backend health, disk/log bounds, and renderer responsiveness, automatically restarting crashed daemons and maintaining `last-known-good` recovery snapshots.
