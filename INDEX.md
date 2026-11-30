# D:\Atlas - layout index
Do not move or rename the folders marked (fixed): shortcuts, scheduled tasks, environment variables and code hardcode them.

## Run / entry points (root)
- `Start-Atlas.ps1`, `Atlas.bat`, `Atlas-Chat.bat`, `Start-Atlas-Dashboard.cmd`, `Atlas.lnk`, `Launch Atlas Companion.lnk` (fixed)
- Login autostart: `%APPDATA%\...\Startup\Atlas.lnk` -> `app\atlas_launcher.py --root D:\Atlas --startup` (starts core + hidden Dashboard app that hosts the Atlas island)

## Core (fixed)
- `atlas-core\` server.py (port 9120, X-Atlas-Token API), voice.py, bots, `data\` (settings, DPAPI keys, bots db, codex-home, browser profile, island-event.json test hook)
- `atlas-dashboard\` HUD sources, `app\resources\app` (Electron main.cjs + island.*), `desktop-app\` source copy; index.html backups (newest kept)
- `app\` launcher, startup-tools, companion; `app\bar\` old Coucou bar (disabled via disabled.flag)
- `guardian\` system guardian, last-known-good, snapshots
- `integrations\coucou\` bridge (only used if the old bar is re-enabled)
- `startup\`, `security\`, `logs\`, `backups\` (installer/worker backups; today's are the latest), `packages\` (agent-bar install packages)

## Intelligence / data (fixed)
- `home\` = HERMES_HOME (Hermes profiles, skills, sessions, auth)
- `models\` = OLLAMA_MODELS (Ollama blobs)
- `image-engine\` local image generation (.venv, models, inputs, outputs)
- `laya\` router repo + .venv; Laya model lives in `.cache\huggingface` (do not delete)
- `voice-live\` Gemini/Hermes voice stack
- `Obsidian\` vault (Atlas memory)
- `.cache\` uv + HuggingFace cache (UV_CACHE_DIR), `.uv-python\`, `.venv\`

## Other
- `archive\scratch\` one-off research/scratch scripts and text dumps moved out of the root (nothing referenced them)
- `ai-genreration\` video/ad project repos, `data\LinkedIn-Data\`, `b16\`, `atlas\` (git repo), `Agent-Reach\`, `CLI-Anything\`, `defuddle\` vendored repos, `Grok Bot\` standalone Electron app
- `tools\Atlas\windows\` Tauri source of the old bar (build output removed; `cargo build` recreates it), `tools\premiere-cli\`
- `CLEANUP-PLAN.md` audit + cleanup decisions

## Known issues
- Scheduled task "Atlas Weekly Backup" points to `backup-system\weekly-backup.ps1`, which does not exist.