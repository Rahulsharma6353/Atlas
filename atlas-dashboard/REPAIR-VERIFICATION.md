# Atlas blueprint renderer recovery

## Result
Restored complete original blueprint markup and canvas drawing from `D:/Atlas/home/attachments/atlas-blueprint-hud.html` using direct filesystem reads. Both original attachments are byte-identical, contain no truncation markers, and their extracted JavaScript passed `node --check`.

Original SHA-256: `0c30ec1d8965ce0986427d24c97d50905978c3e02ca6da79ab97a82202c98759`.

## Root causes and fixes
- Corrupted deployed HTML contained a literal `[OUTPUT TRUNCATED ...]` inside an SVG attribute, exposed JavaScript as body text, and left the clock at `00:00:00`. Captured failing regression in `renderer-regression-red.json`.
- The recovered original used an inline script, which the real server correctly blocked under `script-src 'self'`. Extracted the complete script to the existing `/console.mjs` route, without weakening CSP or restarting the server.
- Removed external font links; local fallback fonts only.
- Guarded missing `.spin-a`/`.spin-b` selectors in throttle handler.
- Canvas dimensions now change only when needed. Visible animation is capped at 30 fps; hidden/reduced-motion states pause animation and demo timers. Clock and read-only telemetry remain separate.
- Retained precise chamber, PCB routes, coil housing, walkway and blueprint composition.
- Prominent demo notice; simulated actions and mock voice are disabled. Real session-count/profile/latest-session message/tool-call metadata is shown separately from `/api/live`.

## Executed verification
- `node --check original-script-check.js`: passed.
- `node --check console.mjs`: passed.
- `node --check desktop-app/main.cjs`: passed.
- `node --check app/resources/app/main.cjs`: passed.
- `node --test test_app_shell.cjs`: 1 passed.
- `python -m unittest test_console.py test_lifecycle.py test_app_integration.py`: 6 passed.
- Real `app/Atlas Dashboard.exe --verify-shell`: passed, exit 0. Report: `app-verification.json` / `renderer-regression.json`.
- Entire rendered body has no visible raw JS or truncation text; clock advanced; chamber canvas pixels changed; canvas resize counter remained stable; mock actions disabled; session count matched real API (159 at sample); reduced-motion pixels/frames stable; controlled hidden-state event paused and resumed; renderer errors empty; Node unavailable in renderer.
- Integration verifies duplicate-instance behavior and that backend/Hermes processes survive shell close.

The reduced-motion regression initially sampled too early in an initially hidden Electron window; verification now waits for observed paused state before testing stable pixels. No fabricated CSS animation counts are used: the integration test now asserts real canvas change.

## Screenshots (captured from actual dedicated application's Chromium renderer)
- `D:/Atlas/atlas-dashboard/atlas-repaired-1920.png` — complete 1920×1080 HUD, visually inspected.
- `D:/Atlas/atlas-dashboard/atlas-repaired-shell.png` — native shell viewport, visually inspected.

## Runtime and safety
Normal dedicated application relaunched through its existing `showInactive()` path, without foreground/focus stealing. Final running app PID 26484, exact executable `D:/Atlas/atlas-dashboard/app/Atlas Dashboard.exe`; URL `http://127.0.0.1:4173/`. Existing read-only backend PID 30768 healthy. Startup/lifecycle commands and policy unchanged. No broad process termination.

## Files
Production: `index.html`, `console.mjs`, `desktop-app/main.cjs`, `app/resources/app/main.cjs`.
Regression: `renderer-regression.cjs`, updated `test_app_integration.py`, `renderer-regression*.json`, `app-verification.json`, screenshots.
Recovery helpers: `repair_hud.py` (one-time shell instrumentation/backup; do not rerun casually), `restore_blueprint.py`, `original-script-check.js`, `repaired-hud-script.js`.
Backup: `D:/Atlas/atlas-dashboard/backups/corruption-repair-20260906-135201/` (corrupt HTML, prior JS and both shell entrypoints).

## Limits
This is a restored design HUD plus a separate read-only real telemetry strip, not a full replacement for native authenticated Hermes controls. Native session/chat/voice controls were not ported into the blueprint. Simulated chamber readings are explicitly labeled; destructive/mock actions and voice cannot execute. Hidden pause was verified through a controlled browser visibility event, not by manipulating the user's desktop. Legacy frontend tests targeting the previous console DOM were not claimed to pass.
