# Atlas Runbook

## Architecture Overview

Atlas is a local AI assistant composed of several loosely coupled components:

### 1. Atlas Core Server
- **Path:** `D:\Atlas\atlas-core\server.py`
- **Role:** The main HTTP API for Atlas, handling requests from the dashboard and other clients.
- **Port:** `9120` (loopback `127.0.0.1`)
- **Key Routes:**
  - `/api/health`: Health check endpoint.
  - `/api/settings`: Returns `public_settings()`, which aggregates states across all components.
  - `/api/google/...`: OAuth flow and connected apps integration (Gmail, Calendar, Drive).
  - `/api/knowledge/...`: Query routes integrated with `KnowledgeStore`.
  - `/` and `/studio`: Serves the dashboard HTML UI.
- **Execution:** Runs via `pythonw.exe` to remain hidden. Can be restarted via PowerShell.

### 2. Supervisor Watchdog
- **Path:** `D:\Atlas\projects\atlas-build\supervisor\watchdog.py`
- **Role:** A background process that ensures core services are running. It monitors memory, CPU, and process states (e.g., restarts `atlas-core` if it crashes).

### 3. Guardian
- **Path:** `D:\Atlas\app\guardian.py`
- **Role:** Background service monitoring system health and application safety. 
- **Communication:** Periodically writes a heartbeat to `D:\Atlas\app\bar\status.json` with a format like `{ "guardian_active": true, "last_scan": <unix_timestamp> }`. The core server reads this file and passes it to the dashboard.

### 4. Dashboard (Web UI)
- **Path:** `D:\Atlas\atlas-dashboard\index.html`
- **Role:** The frontend UI. Served by the core server, it polls `/api/settings` and displays cards summarizing system state (Memory, Guardian, Google Apps, etc.).

### 5. Knowledge Ingestion
- **Path:** `D:\Atlas\knowledge-ingest\ingest.py`
- **Role:** A background job that distills YouTube transcripts and data into knowledge. It relies on the `codex` API model `gpt-6-luna`. When rate limits are reached, the script sleeps until the reset time (usually ~5:30 AM IST) rather than falling back to extractive modes.

### 6. Google Connected Apps
- **Path:** `D:\Atlas\atlas-core\google_connect.py`
- **Role:** Handles OAuth PKCE authentication for Google. Tokens are stored securely using Windows DPAPI in `google_token.dpapi`. Routes are integrated into `server.py` to check status and initiate sign-in.

## Common Operations

- **Restarting the Core Server:**
  Use the provided `Check-Atlas.ps1` script to verify health. If it's down, kill the `server.py` process and start it again with:
  `Start-Process "C:\Program Files\Python313\pythonw.exe" -ArgumentList "D:\Atlas\atlas-core\server.py" -WorkingDirectory "D:\Atlas\atlas-core" -WindowStyle Hidden`
- **Updating the UI:**
  Modify `D:\Atlas\atlas-dashboard\index.html` and refresh the browser; changes are instant.
- **Troubleshooting Google Auth:**
  Ensure the `X-Atlas-Token` header matches the local API key when testing `api/google` endpoints locally. Delete `google_token.dpapi` to reset auth.


### Supervisor & Watchdog
- **Path:** D:\Atlas\projects\atlas-build\supervisor\watchdog.ps1
- **Role:** Keeps the system alive and monitors the ingest process.
- **Ingest Control:** 
  - ingest.hold: If this file is present in the supervisor folder, the watchdog pauses ingest execution.
  - ingest.complete: Created by the supervisor when ingest finishes successfully (exit code 0).
