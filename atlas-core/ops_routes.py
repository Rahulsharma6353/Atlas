"""Modular HTTP API router for Missions, Watch & Learn Workflows, Durable Scheduler, Permissions & Presence.

Keeps `server.py` decoupled while exposing clean REST endpoints.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable
import urllib.parse

import computer_use
from durable_scheduler import DurableScheduler
from mission_engine import MissionEngine
from permission_engine import PermissionEngine


def try_handle_get(
    raw_path: str,
    *,
    data_dir: Path,
    vault_dir: Path,
) -> tuple[bool, Any, int]:
    parsed = urllib.parse.urlsplit(raw_path)
    path = parsed.path
    qs = urllib.parse.parse_qs(parsed.query)

    if path == "/api/missions":
        st = (qs.get("status") or [""])[0]
        me = MissionEngine.instance(data_dir, vault_dir)
        return True, {"missions": me.list_missions(status=st), "briefing": me.morning_briefing()}, 200

    if path == "/api/missions/briefing":
        me = MissionEngine.instance(data_dir, vault_dir)
        return True, me.morning_briefing(), 200

    if path.startswith("/api/missions/") and path.count("/") == 3:
        mid = urllib.parse.unquote(path.split("/")[3])
        me = MissionEngine.instance(data_dir, vault_dir)
        return True, {"mission": me.get_mission(mid)}, 200

    if path == "/api/workflows":
        return True, {
            "workflows": computer_use.list_macros(data_dir),
            "recorder": computer_use.RECORDER.snapshot(),
        }, 200

    if path == "/api/scheduler/jobs":
        mid = (qs.get("mission_id") or [""])[0]
        sched = DurableScheduler.instance(data_dir)
        return True, {"jobs": sched.list_jobs(mission_id=mid)}, 200

    if path == "/api/permissions/audit":
        lim = int((qs.get("limit") or ["50"])[0])
        pe = PermissionEngine.instance(data_dir)
        return True, pe.recent_audit(limit=lim), 200

    if path == "/api/permissions/privacy":
        pe = PermissionEngine.instance(data_dir)
        return True, pe.privacy_config(), 200

    if path == "/api/presence/signals":
        win_title = ""
        try:
            import pc_control
            win_title = pc_control.get_active_window_title() or ""
        except Exception:
            win_title = ""
        me = MissionEngine.instance(data_dir, vault_dir)
        return True, {"signals": me.scan_presence_signals(active_window=win_title)}, 200

    return False, None, 200


def try_handle_post(
    path: str,
    payload: dict[str, Any],
    *,
    data_dir: Path,
    vault_dir: Path,
    executor: Callable[[str, str], Any] | None = None,
) -> tuple[bool, Any, int]:
    payload = payload if isinstance(payload, dict) else {}

    # --- Missions ---
    if path == "/api/missions":
        me = MissionEngine.instance(data_dir, vault_dir)
        return True, {"ok": True, "mission": me.create_or_update_mission(payload)}, 200

    if path == "/api/missions/night-shift":
        me = MissionEngine.instance(data_dir, vault_dir)
        return True, me.run_night_shift(executor=executor), 200

    if path.startswith("/api/missions/"):
        parts = [p for p in path.split("/") if p]  # ['api', 'missions', '<id>', ...]
        if len(parts) == 3:
            mid = urllib.parse.unquote(parts[2])
            me = MissionEngine.instance(data_dir, vault_dir)
            if payload.get("delete"):
                return True, {"ok": True, "missions": me.delete_mission(mid)}, 200
            return True, {"ok": True, "mission": me.create_or_update_mission({**payload, "id": mid})}, 200
        if len(parts) == 4 and parts[3] == "advance":
            mid = urllib.parse.unquote(parts[2])
            me = MissionEngine.instance(data_dir, vault_dir)
            out = me.advance_mission(
                mid,
                executor=executor,
                custom_action=str(payload.get("action") or ""),
                approved=bool(payload.get("approved", False)),
            )
            return True, out, 200
        if len(parts) == 4 and parts[3] == "milestone":
            mid = urllib.parse.unquote(parts[2])
            ms_id = str(payload.get("milestone_id") or "")
            me = MissionEngine.instance(data_dir, vault_dir)
            return True, {"ok": True, "mission": me.toggle_milestone(mid, ms_id, bool(payload.get("done", True)))}, 200
        if len(parts) == 4 and parts[3] == "delete":
            mid = urllib.parse.unquote(parts[2])
            me = MissionEngine.instance(data_dir, vault_dir)
            return True, {"ok": True, "missions": me.delete_mission(mid)}, 200

    # --- Watch & Learn Workflows ---
    if path == "/api/workflows/record/start":
        return True, computer_use.RECORDER.start(), 200
    if path == "/api/workflows/record/stop":
        snap = computer_use.RECORDER.stop()
        name = str(payload.get("name") or "").strip()
        if name and snap.get("steps"):
            wf = computer_use.save_recorded_macro(data_dir, name, snap["steps"])
            return True, {"ok": True, "workflow": wf, "workflows": computer_use.list_macros(data_dir)}, 200
        return True, {"ok": True, "recorder": snap}, 200
    if path == "/api/workflows/save":
        wf = computer_use.save_recorded_macro(data_dir, str(payload.get("name") or ""), payload.get("steps"))
        if payload.get("description"):
            wf = computer_use.update_macro(data_dir, wf["id"], {"description": payload["description"]})
        return True, {"ok": True, "workflow": wf, "workflows": computer_use.list_macros(data_dir)}, 200
    if path == "/api/workflows/update":
        wf = computer_use.update_macro(data_dir, str(payload.get("id") or ""), payload)
        return True, {"ok": True, "workflow": wf, "workflows": computer_use.list_macros(data_dir)}, 200
    if path == "/api/workflows/delete":
        wfs = computer_use.delete_macro(data_dir, str(payload.get("id") or ""))
        return True, {"ok": True, "workflows": wfs}, 200
    if path == "/api/workflows/replay":
        res = computer_use.replay_macro(data_dir, str(payload.get("id") or payload.get("name") or ""), approved=bool(payload.get("approved", True)))
        return True, res, 200

    # --- Durable SQLite Scheduler ---
    if path == "/api/scheduler/jobs":
        sched = DurableScheduler.instance(data_dir)
        job = sched.upsert_job(payload)
        return True, {"ok": True, "job": job, "jobs": sched.list_jobs()}, 200
    if path == "/api/scheduler/jobs/toggle":
        sched = DurableScheduler.instance(data_dir)
        job = sched.toggle_job(str(payload.get("id") or ""), payload.get("enabled"))
        return True, {"ok": True, "job": job, "jobs": sched.list_jobs()}, 200
    if path == "/api/scheduler/jobs/run":
        sched = DurableScheduler.instance(data_dir)
        out = sched.run_job(str(payload.get("id") or ""), executor=executor)
        return True, out, 200
    if path == "/api/scheduler/jobs/delete":
        sched = DurableScheduler.instance(data_dir)
        return True, {"ok": True, "jobs": sched.delete_job(str(payload.get("id") or ""))}, 200

    # --- Privacy & Permissions ---
    if path == "/api/permissions/privacy":
        pe = PermissionEngine.instance(data_dir)
        cfg = pe.set_privacy_mode(
            str(payload.get("privacy_mode") or "hybrid"),
            cloud_screen_sharing_enabled=payload.get("cloud_screen_sharing_enabled"),
        )
        return True, {"ok": True, "privacy": cfg}, 200

    if path == "/api/presence/dismiss":
        me = MissionEngine.instance(data_dir, vault_dir)
        return True, {"ok": True, "signals": me.dismiss_signal(str(payload.get("id") or ""))}, 200

    return False, None, 200


def try_handle_delete(
    raw_path: str,
    *,
    data_dir: Path,
    vault_dir: Path,
) -> tuple[bool, Any, int]:
    path = urllib.parse.urlsplit(raw_path).path
    if path.startswith("/api/missions/"):
        parts = [p for p in path.split("/") if p]
        if len(parts) == 3:
            mid = urllib.parse.unquote(parts[2])
            me = MissionEngine.instance(data_dir, vault_dir)
            return True, {"ok": True, "missions": me.delete_mission(mid)}, 200
    return False, None, 200
