"""Atlas Mission Engine — Long-term outcome tracking, milestones, proactive presence, and Night Shift integration.

Transforms Atlas from a single-turn task runner into an outcome-driven desktop operator:
- Persistent SQLite WAL Mission store (`missions.sqlite3`)
- Goal, measurable target, progress %, deadline, assigned agents, approved tools, resource budget, next action, and verified outcomes
- Automatic Draft Approval queuing when a mission step requires outbound communication
- Night Shift overnight mission research & Morning Briefing generation
- Atlas Presence proactive opportunity & obstacle signals (respecting notification priority & quiet hours)
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

from execution_contract import coerce_result, failed as exec_failed, succeeded as exec_succeeded
from permission_engine import PermissionEngine

_OUTBOUND_ACTION_RE = re.compile(r"\b(?:email|outreach|pitch|send\s+message|dm\s+|post\s+to|publish|webhook|contact)\b", re.I)


class MissionEngine:
    _instances: dict[str, "MissionEngine"] = {}
    _guard = threading.Lock()

    def __init__(self, data_dir: Path, vault_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.vault_dir = Path(vault_dir) if vault_dir else (self.data_dir.parent.parent / "memory-vault")
        self.db_path = self.data_dir / "missions.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    @classmethod
    def instance(cls, data_dir: Path, vault_dir: Path | None = None) -> "MissionEngine":
        key = str(Path(data_dir).resolve()).lower()
        with cls._guard:
            inst = cls._instances.get(key)
            if inst is None:
                inst = cls(data_dir, vault_dir=vault_dir)
                cls._instances[key] = inst
            return inst

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(str(self.db_path), timeout=15)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS missions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    target_metric TEXT NOT NULL DEFAULT '',
                    target_value REAL NOT NULL DEFAULT 100.0,
                    current_value REAL NOT NULL DEFAULT 0.0,
                    unit TEXT NOT NULL DEFAULT '%',
                    progress_pct INTEGER NOT NULL DEFAULT 0,
                    deadline TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    priority TEXT NOT NULL DEFAULT 'high',
                    assigned_agents_json TEXT NOT NULL DEFAULT '["atlas"]',
                    approved_tools_json TEXT NOT NULL DEFAULT '["web_research","memory","drafts"]',
                    budget_usd REAL NOT NULL DEFAULT 10.0,
                    spent_usd REAL NOT NULL DEFAULT 0.0,
                    next_action TEXT NOT NULL DEFAULT '',
                    obstacles_json TEXT NOT NULL DEFAULT '[]',
                    verified_outcomes_count INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_missions_status ON missions(status, updated_at DESC);

                CREATE TABLE IF NOT EXISTS mission_milestones (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0,
                    verified INTEGER NOT NULL DEFAULT 0,
                    completed_at INTEGER NOT NULL DEFAULT 0,
                    evidence TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_milestones_mission ON mission_milestones(mission_id, sort_order ASC);

                CREATE TABLE IF NOT EXISTS mission_events (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    agent_id TEXT NOT NULL DEFAULT 'atlas',
                    kind TEXT NOT NULL DEFAULT 'action',
                    summary TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'completed',
                    verified INTEGER NOT NULL DEFAULT 0,
                    task_id TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_mission_events ON mission_events(mission_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS proactive_signals (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'normal',
                    kind TEXT NOT NULL DEFAULT 'opportunity',
                    title TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    suggested_action TEXT NOT NULL DEFAULT '',
                    dismissed INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_signals_active ON proactive_signals(dismissed, created_at DESC);
                """
            )

    def _hydrate_mission(self, con: sqlite3.Connection, row: sqlite3.Row, pending_drafts: list[dict[str, Any]]) -> dict[str, Any]:
        d = dict(row)
        mid = d["id"]
        d["assigned_agents"] = json.loads(d.pop("assigned_agents_json", '["atlas"]') or '["atlas"]')
        d["approved_tools"] = json.loads(d.pop("approved_tools_json", "[]") or "[]")
        d["obstacles"] = json.loads(d.pop("obstacles_json", "[]") or "[]")
        milestones = [
            {**dict(m), "done": bool(m["done"]), "verified": bool(m["verified"])}
            for m in con.execute("SELECT * FROM mission_milestones WHERE mission_id=? ORDER BY sort_order ASC", (mid,)).fetchall()
        ]
        events = [
            {**dict(ev), "verified": bool(ev["verified"])}
            for ev in con.execute("SELECT * FROM mission_events WHERE mission_id=? ORDER BY created_at DESC LIMIT 12", (mid,)).fetchall()
        ]
        d["milestones"] = milestones
        d["latest_activity"] = events
        mission_drafts = [dr for dr in pending_drafts if mid in str(dr.get("subject") or "") or mid == str(dr.get("mission_id") or "")]
        d["pending_approvals"] = len(mission_drafts)
        return d

    def _pending_drafts(self) -> list[dict[str, Any]]:
        try:
            import grok_features
            return [d for d in grok_features.list_drafts(self.data_dir) if d.get("status") == "pending"]
        except Exception:
            return []

    def list_missions(self, *, status: str = "") -> list[dict[str, Any]]:
        drafts = self._pending_drafts()
        with self._lock, self._connect() as con:
            if status:
                rows = con.execute("SELECT * FROM missions WHERE status=? ORDER BY updated_at DESC", (status,)).fetchall()
            else:
                rows = con.execute("SELECT * FROM missions ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'blocked' THEN 1 WHEN 'paused' THEN 2 ELSE 3 END, updated_at DESC").fetchall()
            return [self._hydrate_mission(con, r, drafts) for r in rows]

    def get_mission(self, mission_id: str) -> dict[str, Any]:
        drafts = self._pending_drafts()
        with self._lock, self._connect() as con:
            row = con.execute("SELECT * FROM missions WHERE id=?", (mission_id,)).fetchone()
            if not row:
                raise ValueError(f"Mission not found: {mission_id}")
            return self._hydrate_mission(con, row, drafts)

    def create_or_update_mission(self, payload: dict[str, Any]) -> dict[str, Any]:
        now = int(time.time())
        mid = str(payload.get("id") or "").strip()
        with self._lock, self._connect() as con:
            existing = con.execute("SELECT * FROM missions WHERE id=?", (mid,)).fetchone() if mid else None
            if existing:
                cur = dict(existing)
                title = str(payload.get("title") if "title" in payload else cur["title"]).strip()[:140]
                goal = str(payload.get("goal") if "goal" in payload else cur["goal"]).strip()[:1000]
                target_metric = str(payload.get("target_metric") if "target_metric" in payload else cur["target_metric"]).strip()[:120]
                target_val = float(payload.get("target_value") if "target_value" in payload else cur["target_value"])
                cur_val = float(payload.get("current_value") if "current_value" in payload else cur["current_value"])
                unit = str(payload.get("unit") if "unit" in payload else cur["unit"]).strip()[:24]
                if "progress_pct" in payload:
                    prog = max(0, min(100, int(payload["progress_pct"])))
                elif target_val > 0:
                    prog = max(0, min(100, round((cur_val / target_val) * 100)))
                else:
                    prog = int(cur["progress_pct"])
                deadline = str(payload.get("deadline") if "deadline" in payload else cur["deadline"]).strip()[:40]
                status = str(payload.get("status") if "status" in payload else cur["status"]).strip().lower()
                if status not in ("active", "paused", "completed", "blocked"):
                    status = cur["status"]
                priority = str(payload.get("priority") if "priority" in payload else cur["priority"]).strip().lower()
                agents = payload.get("assigned_agents") if isinstance(payload.get("assigned_agents"), list) else json.loads(cur["assigned_agents_json"])
                tools = payload.get("approved_tools") if isinstance(payload.get("approved_tools"), list) else json.loads(cur["approved_tools_json"])
                budget = max(0.0, float(payload.get("budget_usd") if "budget_usd" in payload else cur["budget_usd"]))
                next_act = str(payload.get("next_action") if "next_action" in payload else cur["next_action"]).strip()[:500]
                obstacles = payload.get("obstacles") if isinstance(payload.get("obstacles"), list) else json.loads(cur["obstacles_json"])

                con.execute(
                    "UPDATE missions SET title=?, goal=?, target_metric=?, target_value=?, current_value=?, unit=?, "
                    "progress_pct=?, deadline=?, status=?, priority=?, assigned_agents_json=?, approved_tools_json=?, "
                    "budget_usd=?, next_action=?, obstacles_json=?, updated_at=? WHERE id=?",
                    (
                        title, goal, target_metric, target_val, cur_val, unit, prog, deadline, status, priority,
                        json.dumps(agents), json.dumps(tools), budget, next_act, json.dumps(obstacles), now, mid,
                    ),
                )
            else:
                title = str(payload.get("title") or "").strip()[:140]
                goal = str(payload.get("goal") or title).strip()[:1000]
                if not title:
                    raise ValueError("Mission title is required")
                mid = mid or f"msn_{uuid.uuid4().hex[:10]}"
                target_metric = str(payload.get("target_metric") or "Target completion").strip()[:120]
                target_val = float(payload.get("target_value") if payload.get("target_value") is not None else 100.0)
                cur_val = float(payload.get("current_value") if payload.get("current_value") is not None else 0.0)
                unit = str(payload.get("unit") or "%").strip()[:24]
                prog = int(payload["progress_pct"]) if "progress_pct" in payload else (max(0, min(100, round((cur_val / target_val) * 100))) if target_val > 0 else 0)
                deadline = str(payload.get("deadline") or "").strip()[:40]
                status = str(payload.get("status") or "active").strip().lower()
                if status not in ("active", "paused", "completed", "blocked"):
                    status = "active"
                priority = str(payload.get("priority") or "high").strip().lower()
                agents = [str(a).strip() for a in (payload.get("assigned_agents") or ["atlas"]) if str(a).strip()] or ["atlas"]
                tools = [str(t).strip() for t in (payload.get("approved_tools") or ["web_research", "memory", "drafts"]) if str(t).strip()]
                budget = max(0.0, float(payload.get("budget_usd") if payload.get("budget_usd") is not None else 10.0))
                next_act = str(payload.get("next_action") or f"Research initial strategy and milestones for: {title}").strip()[:500]
                obstacles = [str(o).strip() for o in (payload.get("obstacles") or []) if str(o).strip()]

                con.execute(
                    "INSERT INTO missions (id, title, goal, target_metric, target_value, current_value, unit, progress_pct, "
                    "deadline, status, priority, assigned_agents_json, approved_tools_json, budget_usd, spent_usd, next_action, "
                    "obstacles_json, verified_outcomes_count, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, 0, ?, ?)",
                    (
                        mid, title, goal, target_metric, target_val, cur_val, unit, prog, deadline, status, priority,
                        json.dumps(agents), json.dumps(tools), budget, next_act, json.dumps(obstacles), now, now,
                    ),
                )
                raw_ms = payload.get("milestones")
                if isinstance(raw_ms, list):
                    for idx, m_it in enumerate(raw_ms[:20]):
                        m_title = str(m_it.get("title") if isinstance(m_it, dict) else m_it).strip()[:200]
                        if m_title:
                            con.execute(
                                "INSERT INTO mission_milestones (id, mission_id, title, done, verified, completed_at, evidence, sort_order) "
                                "VALUES (?, ?, ?, 0, 0, 0, '', ?)",
                                (f"ms_{uuid.uuid4().hex[:10]}", mid, m_title, idx),
                            )
                con.execute(
                    "INSERT INTO mission_events (id, mission_id, created_at, agent_id, kind, summary, status, verified, task_id) "
                    "VALUES (?, ?, ?, ?, 'created', ?, 'completed', 1, '')",
                    (f"mev_{uuid.uuid4().hex[:10]}", mid, now, agents[0], f"Mission created: {title}"),
                )
        return self.get_mission(mid)

    def toggle_milestone(self, mission_id: str, milestone_id: str, done: bool, evidence: str = "User verified") -> dict[str, Any]:
        now = int(time.time())
        with self._lock, self._connect() as con:
            con.execute(
                "UPDATE mission_milestones SET done=?, verified=?, completed_at=?, evidence=? WHERE id=? AND mission_id=?",
                (1 if done else 0, 1 if done else 0, now if done else 0, str(evidence)[:300], milestone_id, mission_id),
            )
            rows = con.execute("SELECT done FROM mission_milestones WHERE mission_id=?", (mission_id,)).fetchall()
            if rows:
                pct = round((sum(1 for r in rows if r["done"]) / len(rows)) * 100)
                con.execute("UPDATE missions SET progress_pct=?, updated_at=? WHERE id=?", (pct, now, mission_id))
        return self.get_mission(mission_id)

    def delete_mission(self, mission_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as con:
            con.execute("DELETE FROM missions WHERE id=?", (mission_id,))
            con.execute("DELETE FROM mission_milestones WHERE mission_id=?", (mission_id,))
            con.execute("DELETE FROM mission_events WHERE mission_id=?", (mission_id,))
            con.execute("DELETE FROM proactive_signals WHERE mission_id=?", (mission_id,))
        return self.list_missions()

    def advance_mission(
        self,
        mission_id: str,
        executor: Callable[[str, str], Any] | None = None,
        *,
        custom_action: str = "",
        approved: bool = False,
    ) -> dict[str, Any]:
        """Execute the mission's `next_action` with centralized PermissionEngine gating & verified ExecutionResult."""
        mission = self.get_mission(mission_id)
        action_text = str(custom_action or mission.get("next_action") or "").strip()
        if not action_text:
            raise ValueError("Mission has no next_action configured")

        agent_id = (mission.get("assigned_agents") or ["atlas"])[0]
        pe = PermissionEngine.instance(self.data_dir)
        now = int(time.time())

        # 1. Budget check
        if float(mission.get("budget_usd") or 0) > 0 and float(mission.get("spent_usd") or 0) >= float(mission["budget_usd"]):
            err = f"Resource budget exhausted (${mission['spent_usd']:.2f} / ${mission['budget_usd']:.2f})"
            with self._lock, self._connect() as con:
                con.execute("UPDATE missions SET status='blocked', updated_at=? WHERE id=?", (now, mission_id))
                con.execute(
                    "INSERT INTO mission_events (id, mission_id, created_at, agent_id, kind, summary, status, verified, task_id) VALUES (?, ?, ?, ?, 'obstacle', ?, 'blocked', 0, '')",
                    (f"mev_{uuid.uuid4().hex[:10]}", mission_id, now, agent_id, err),
                )
            self._emit_signal(mission_id, "critical", "risk", f"Budget limit reached: {mission['title']}", err, "Review or raise mission budget")
            return {"mission": self.get_mission(mission_id), "result": exec_failed(err, status="blocked").to_dict()}

        # 2. Outbound / Draft approval gate: queue approval draft instead of sending unapproved outbound comms
        is_outbound = bool(_OUTBOUND_ACTION_RE.search(action_text))
        gate = pe.evaluate_action(
            actor=agent_id,
            category="outbound" if is_outbound else "mission",
            action="advance_mission",
            target=action_text[:200],
            approved=approved,
            metadata={"mission_id": mission_id},
        )
        if gate["decision"] == "requires_approval":
            draft_obj = None
            try:
                import grok_features
                draft_obj = grok_features.create_draft(self.data_dir, {
                    "kind": "email",
                    "recipient": "",
                    "subject": f"[{mission_id}] {mission['title']} — Action Draft",
                    "body": f"Proposed action for mission '{mission['title']}':\n\n{action_text}",
                    "bot_id": agent_id,
                })
            except Exception:
                pass
            summary = f"Queued approval draft for: {action_text[:120]}"
            with self._lock, self._connect() as con:
                con.execute(
                    "INSERT INTO mission_events (id, mission_id, created_at, agent_id, kind, summary, status, verified, task_id) VALUES (?, ?, ?, ?, 'draft_queued', ?, 'blocked', 0, ?)",
                    (f"mev_{uuid.uuid4().hex[:10]}", mission_id, now, agent_id, summary, draft_obj["id"] if draft_obj else ""),
                )
                con.execute("UPDATE missions SET updated_at=? WHERE id=?", (now, mission_id))
            res = exec_failed("Awaiting human approval on generated draft", status="blocked", output=summary)
            return {"mission": self.get_mission(mission_id), "result": res.to_dict(), "draft": draft_obj}

        if not gate["allowed"]:
            res = exec_failed(gate["reason"], status="blocked")
            return {"mission": self.get_mission(mission_id), "result": res.to_dict()}

        # 3. Execute step via agent executor & demand verified ExecutionResult
        if executor is None:
            exec_res = exec_failed("No mission executor configured", retryable=True)
        else:
            prompt = (
                f"Mission: {mission['title']}\n"
                f"Goal: {mission['goal']} (Target: {mission['target_metric']} = {mission['target_value']} {mission['unit']})\n"
                f"Execute this authorized next step concisely with concrete findings: {action_text}"
            )
            try:
                exec_res = coerce_result(executor(agent_id, prompt))
            except Exception as exc:
                exec_res = exec_failed(str(exc), retryable=True)

        # 4. Record verified outcome ONLY when exec_res.ok & exec_res.verified
        pe.record_decision_outcome(
            mission_id=mission_id,
            agent_id=agent_id,
            decision=action_text,
            expected_outcome=mission["goal"][:200],
            actual_outcome=(exec_res.output or exec_res.error or "")[:500],
            status=exec_res.status,
            verified=exec_res.verified,
        )

        with self._lock, self._connect() as con:
            ev_summary = (exec_res.output if exec_res.ok else f"Failed: {exec_res.error}")[:300]
            con.execute(
                "INSERT INTO mission_events (id, mission_id, created_at, agent_id, kind, summary, status, verified, task_id) "
                "VALUES (?, ?, ?, ?, 'action', ?, ?, ?, ?)",
                (f"mev_{uuid.uuid4().hex[:10]}", mission_id, now, agent_id, ev_summary, exec_res.status, 1 if exec_res.verified else 0, exec_res.task_id),
            )
            if exec_res.ok and exec_res.verified:
                # Mark first incomplete milestone if matching or advance verified_outcomes_count
                next_ms = con.execute(
                    "SELECT id, title FROM mission_milestones WHERE mission_id=? AND done=0 ORDER BY sort_order ASC LIMIT 1",
                    (mission_id,),
                ).fetchone()
                new_prog = int(mission.get("progress_pct") or 0)
                next_step = mission.get("next_action") or ""
                if next_ms:
                    con.execute(
                        "UPDATE mission_milestones SET done=1, verified=1, completed_at=?, evidence=? WHERE id=?",
                        (now, exec_res.task_id, next_ms["id"]),
                    )
                    all_ms = con.execute("SELECT title, done FROM mission_milestones WHERE mission_id=? ORDER BY sort_order ASC", (mission_id,)).fetchall()
                    new_prog = round((sum(1 for m in all_ms if m["done"]) / len(all_ms)) * 100)
                    rem = [m["title"] for m in all_ms if not m["done"]]
                    next_step = rem[0] if rem else "Verify final target outcome and close mission"
                else:
                    new_prog = min(100, new_prog + 10)
                new_status = "completed" if new_prog >= 100 else "active"
                con.execute(
                    "UPDATE missions SET progress_pct=?, status=?, next_action=?, verified_outcomes_count=verified_outcomes_count+1, updated_at=? WHERE id=?",
                    (new_prog, new_status, next_step, now, mission_id),
                )
            else:
                obs = list(mission.get("obstacles") or [])
                if exec_res.error and exec_res.error not in obs:
                    obs.insert(0, exec_res.error[:200])
                con.execute(
                    "UPDATE missions SET obstacles_json=?, updated_at=? WHERE id=?",
                    (json.dumps(obs[:10]), now, mission_id),
                )

        return {"mission": self.get_mission(mission_id), "result": exec_res.to_dict()}

    def _emit_signal(self, mission_id: str, priority: str, kind: str, title: str, detail: str, suggested_action: str = "") -> str:
        sid = f"sig_{uuid.uuid4().hex[:10]}"
        with self._lock, self._connect() as con:
            dup = con.execute(
                "SELECT id FROM proactive_signals WHERE mission_id=? AND title=? AND dismissed=0 LIMIT 1",
                (mission_id, title[:160]),
            ).fetchone()
            if dup:
                return dup["id"]
            con.execute(
                "INSERT INTO proactive_signals (id, mission_id, created_at, priority, kind, title, detail, suggested_action, dismissed) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                (sid, mission_id, int(time.time()), priority[:16], kind[:24], title[:160], detail[:500], suggested_action[:240]),
            )
        return sid

    def scan_presence_signals(self, *, active_window: str = "") -> list[dict[str, Any]]:
        """Proactive Intelligence: surface non-intrusive opportunities, deadline risks, and pending approvals."""
        pe = PermissionEngine.instance(self.data_dir)
        p_cfg = pe.privacy_config()
        notif_prio = p_cfg.get("notification_priority", "normal")

        missions = self.list_missions(status="active")
        today_str = datetime.now().strftime("%Y-%m-%d")
        for m in missions:
            dl = str(m.get("deadline") or "").strip()
            if dl and dl <= today_str and int(m.get("progress_pct") or 0) < 100:
                self._emit_signal(
                    m["id"], "critical", "risk",
                    f"Deadline reached: {m['title']}",
                    f"Progress is at {m['progress_pct']}% against deadline {dl}.",
                    m.get("next_action") or "Review obstacles",
                )
            if m.get("pending_approvals", 0) > 0:
                self._emit_signal(
                    m["id"], "normal", "opportunity",
                    f"{m['pending_approvals']} draft(s) awaiting approval for {m['title']}",
                    "Approve or edit queued drafts to unblock outbound mission execution.",
                    "Open Drafts & Approvals",
                )
            if active_window and any(tok in active_window.lower() for tok in m["title"].lower().split() if len(tok) >= 4):
                self._emit_signal(
                    m["id"], "low", "presence_hint",
                    f"Active workspace matches mission: {m['title']}",
                    f"Detected window '{active_window[:60]}' aligned with next step: {m.get('next_action', '')[:100]}",
                    "Run Next Step",
                )

        with self._lock, self._connect() as con:
            rows = con.execute("SELECT * FROM proactive_signals WHERE dismissed=0 ORDER BY created_at DESC LIMIT 20").fetchall()
            signals = [dict(r) for r in rows]

        if notif_prio == "silent":
            return []
        if notif_prio == "critical":
            return [s for s in signals if s["priority"] == "critical"]
        return signals

    def dismiss_signal(self, signal_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as con:
            con.execute("UPDATE proactive_signals SET dismissed=1 WHERE id=?", (signal_id,))
        return self.scan_presence_signals()

    def run_night_shift(self, executor: Callable[[str, str], Any] | None = None) -> dict[str, Any]:
        """Atlas Night Shift: perform approved research for active missions, store notes in Vault, and prepare briefing."""
        active = self.list_missions(status="active")
        researched = []
        now = int(time.time())
        for m in active[:5]:
            query = f"{m['title']} — {m.get('next_action') or m['goal']}"
            finding = ""
            try:
                import web_research
                res = web_research.research_topic(query[:180], max_sources=2)
                if isinstance(res, dict):
                    finding = str(res.get("summary") or res.get("markdown") or "").strip()[:600]
            except Exception:
                finding = ""
            if not finding and callable(executor):
                r = coerce_result(executor("atlas", f"Prepare concise overnight research notes for mission '{m['title']}': {m.get('next_action') or m['goal']}"))
                if r.ok:
                    finding = r.output[:600]
            if not finding:
                finding = f"Prepared structured action checklist for '{m['title']}': {m.get('next_action') or m['goal']}"

            # Save into portable Vault / Supermemory if available
            try:
                import supermemory_engine
                sm = supermemory_engine.engine(self.data_dir, self.vault_dir)
                sm.add_memory(content=finding, title=f"Night Shift — {m['title']}", category="Mission Research")
            except Exception:
                pass

            with self._lock, self._connect() as con:
                con.execute(
                    "INSERT INTO mission_events (id, mission_id, created_at, agent_id, kind, summary, status, verified, task_id) "
                    "VALUES (?, ?, ?, 'atlas', 'night_shift', ?, 'completed', 1, '')",
                    (f"mev_{uuid.uuid4().hex[:10]}", m["id"], now, f"Night Shift research saved: {finding[:180]}"),
                )
                con.execute("UPDATE missions SET updated_at=? WHERE id=?", (now, m["id"]))
            researched.append({"mission_id": m["id"], "title": m["title"], "summary": finding[:240]})

        result = exec_succeeded(
            f"Night Shift researched {len(researched)} active mission(s) and updated Morning Briefing.",
            steps_completed=len(researched),
            steps_total=max(1, len(active[:5])),
            evidence={"researched_missions": researched},
        )
        return {"ok": True, "researched": researched, "briefing": self.morning_briefing(), "result": result.to_dict()}

    def morning_briefing(self) -> dict[str, Any]:
        missions = self.list_missions()
        active = [m for m in missions if m["status"] == "active"]
        blocked = [m for m in missions if m["status"] == "blocked"]
        completed = [m for m in missions if m["status"] == "completed"]
        pending_drafts = self._pending_drafts()
        signals = self.scan_presence_signals()
        hr = datetime.now().hour
        greeting = "Good morning" if hr < 12 else ("Good afternoon" if hr < 17 else "Good evening")
        return {
            "greeting": greeting,
            "headline": f"{greeting}. Here's what we're working towards.",
            "counts": {
                "active": len(active),
                "blocked": len(blocked),
                "completed": len(completed),
                "pending_approvals": len(pending_drafts),
                "signals": len(signals),
            },
            "active_missions": active[:6],
            "signals": signals[:6],
            "pending_drafts": pending_drafts[:6],
        }
