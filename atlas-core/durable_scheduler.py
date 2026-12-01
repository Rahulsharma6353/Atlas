"""SQLite-backed Durable Job Scheduler for Atlas Automations & Missions.

Upgrades prototype JSON polling with:
- Durable SQLite WAL job & run storage (`durable-jobs.sqlite3`)
- Crash recovery (`recover_stale_leases` reclaims orphaned `running` jobs on startup/tick)
- Atomic slot locking / duplicate execution prevention (`last_slot_key`)
- Missed schedule catch-up within configurable `misfire_grace_sec`
- Exponential backoff retries (`retry_count` / `max_retries` / `next_retry_at`)
- Bounded execution deadlines (`deadline_sec`)
"""

from __future__ import annotations

import concurrent.futures
from contextlib import contextmanager
import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

from execution_contract import ExecutionResult, coerce_result, failed as exec_failed


class DurableScheduler:
    _instances: dict[str, "DurableScheduler"] = {}
    _guard = threading.Lock()

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "durable-jobs.sqlite3"
        self.worker_id = f"worker-{uuid.uuid4().hex[:8]}"
        self._lock = threading.RLock()
        self._worker_started = False
        self._stop_event = threading.Event()
        self._init_db()
        self._migrate_legacy_json()
        self.recover_stale_leases()

    @classmethod
    def instance(cls, data_dir: Path) -> "DurableScheduler":
        key = str(Path(data_dir).resolve()).lower()
        with cls._guard:
            inst = cls._instances.get(key)
            if inst is None:
                inst = cls(data_dir)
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
                CREATE TABLE IF NOT EXISTS scheduled_jobs (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    bot_id TEXT NOT NULL DEFAULT 'atlas',
                    mission_id TEXT NOT NULL DEFAULT '',
                    trigger TEXT NOT NULL DEFAULT 'interval',
                    schedule TEXT NOT NULL DEFAULT 'Every 60m',
                    interval_sec INTEGER NOT NULL DEFAULT 3600,
                    prompt TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    max_retries INTEGER NOT NULL DEFAULT 2,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    next_retry_at INTEGER NOT NULL DEFAULT 0,
                    deadline_sec INTEGER NOT NULL DEFAULT 90,
                    misfire_grace_sec INTEGER NOT NULL DEFAULT 3600,
                    status TEXT NOT NULL DEFAULT 'idle',
                    lease_owner TEXT NOT NULL DEFAULT '',
                    lease_expires_at INTEGER NOT NULL DEFAULT 0,
                    last_slot_key TEXT NOT NULL DEFAULT '',
                    last_run_at INTEGER NOT NULL DEFAULT 0,
                    last_status TEXT NOT NULL DEFAULT 'idle',
                    last_output TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS job_runs (
                    id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    slot_key TEXT NOT NULL,
                    started_at INTEGER NOT NULL,
                    finished_at INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    verified INTEGER NOT NULL DEFAULT 0,
                    steps_completed INTEGER NOT NULL DEFAULT 0,
                    steps_total INTEGER NOT NULL DEFAULT 1,
                    error TEXT,
                    retryable INTEGER NOT NULL DEFAULT 0,
                    elapsed_ms INTEGER NOT NULL DEFAULT 0,
                    output TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_job_runs_job ON job_runs(job_id, started_at DESC);
                """
            )

    def _migrate_legacy_json(self) -> None:
        legacy = self.data_dir / "automations.json"
        with self._lock, self._connect() as con:
            count = con.execute("SELECT COUNT(*) FROM scheduled_jobs").fetchone()[0]
            if count > 0:
                return
        items: list[dict[str, Any]] = []
        if legacy.is_file():
            try:
                raw = json.loads(legacy.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    items = raw
            except Exception:
                items = []
        if not items:
            try:
                import grok_features
                items = grok_features.list_automations(self.data_dir)
            except Exception:
                items = []
        for it in items:
            if isinstance(it, dict) and it.get("name") and it.get("prompt"):
                self.upsert_job(it)

    def recover_stale_leases(self, now_ts: float | None = None) -> list[str]:
        """Crash recovery: find jobs stranded in `running` past `lease_expires_at` and reschedule or mark failed."""
        now = int(now_ts if now_ts is not None else time.time())
        recovered: list[str] = []
        with self._lock, self._connect() as con:
            stale = con.execute(
                "SELECT id, retry_count, max_retries FROM scheduled_jobs WHERE status='running' AND lease_expires_at > 0 AND lease_expires_at < ?",
                (now,),
            ).fetchall()
            for r in stale:
                jid = r["id"]
                rc = int(r["retry_count"] or 0) + 1
                max_r = int(r["max_retries"] or 0)
                if rc <= max_r:
                    backoff = min(1800, 15 * (2 ** (rc - 1)))
                    con.execute(
                        "UPDATE scheduled_jobs SET status='idle', lease_owner='', lease_expires_at=0, "
                        "retry_count=?, next_retry_at=?, last_status='retrying', last_output=? WHERE id=?",
                        (rc, now + backoff, f"Recovered crashed run; retry {rc}/{max_r} scheduled.", jid),
                    )
                else:
                    con.execute(
                        "UPDATE scheduled_jobs SET status='idle', lease_owner='', lease_expires_at=0, "
                        "retry_count=0, next_retry_at=0, last_status='failed', last_output=? WHERE id=?",
                        ("Worker crashed or lease expired; max retries exhausted.", jid),
                    )
                con.execute(
                    "INSERT INTO job_runs (id, job_id, slot_key, started_at, finished_at, status, verified, steps_completed, steps_total, error, retryable, elapsed_ms, output) "
                    "VALUES (?, ?, ?, ?, ?, 'failed', 0, 0, 1, 'Crash recovery reclaimed expired lease', ?, 0, 'Crash recovery reclaimed expired lease')",
                    (f"run_{uuid.uuid4().hex[:12]}", jid, f"crash:{now}", now, now, 1 if rc <= max_r else 0),
                )
                recovered.append(jid)
        return recovered

    def list_jobs(self, *, mission_id: str = "") -> list[dict[str, Any]]:
        with self._lock, self._connect() as con:
            if mission_id:
                rows = con.execute("SELECT * FROM scheduled_jobs WHERE mission_id=? ORDER BY created_at DESC", (mission_id,)).fetchall()
            else:
                rows = con.execute("SELECT * FROM scheduled_jobs ORDER BY created_at DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["enabled"] = bool(d.get("enabled"))
                d["interval_minutes"] = max(1, int(d.get("interval_sec") or 60) // 60)
                runs = con.execute("SELECT * FROM job_runs WHERE job_id=? ORDER BY started_at DESC LIMIT 10", (d["id"],)).fetchall()
                d["runs"] = [
                    {
                        **dict(rn),
                        "at": rn["finished_at"] or rn["started_at"],
                        "verified": bool(rn["verified"]),
                        "retryable": bool(rn["retryable"]),
                    }
                    for rn in runs
                ]
                out.append(d)
            return out

    def upsert_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name") or "").strip()[:100]
        prompt = str(payload.get("prompt") or "").strip()[:3000]
        if not name or not prompt:
            raise ValueError("Job name and prompt are required")
        jid = str(payload.get("id") or f"job-{uuid.uuid4().hex[:10]}").strip()
        bot_id = str(payload.get("bot_id") or "atlas").strip() or "atlas"
        mission_id = str(payload.get("mission_id") or "").strip()
        trigger = str(payload.get("trigger") or "interval").strip().lower()
        if trigger not in ("interval", "daily", "webhook", "manual"):
            trigger = "interval"
        if "interval_sec" in payload:
            interval_sec = max(10, min(int(payload["interval_sec"]), 604800))
        else:
            mins = max(1, min(int(payload.get("interval_minutes") or 60), 10080))
            interval_sec = mins * 60
        schedule = str(payload.get("schedule") or (f"Every {interval_sec // 60}m" if trigger == "interval" else "09:00")).strip()
        if trigger == "webhook":
            schedule = f"/api/automations/webhook/{jid}"
        enabled = 1 if payload.get("enabled", True) else 0
        max_retries = max(0, min(int(payload.get("max_retries", 2)), 10))
        deadline_sec = max(5, min(int(payload.get("deadline_sec", 90)), 900))
        misfire_grace_sec = max(60, min(int(payload.get("misfire_grace_sec", 3600)), 86400))
        now = int(time.time())

        with self._lock, self._connect() as con:
            existing = con.execute("SELECT id FROM scheduled_jobs WHERE id=?", (jid,)).fetchone()
            if existing:
                con.execute(
                    "UPDATE scheduled_jobs SET name=?, bot_id=?, mission_id=?, trigger=?, schedule=?, interval_sec=?, "
                    "prompt=?, enabled=?, max_retries=?, deadline_sec=?, misfire_grace_sec=? WHERE id=?",
                    (name, bot_id, mission_id, trigger, schedule, interval_sec, prompt, enabled, max_retries, deadline_sec, misfire_grace_sec, jid),
                )
            else:
                con.execute(
                    "INSERT INTO scheduled_jobs (id, name, bot_id, mission_id, trigger, schedule, interval_sec, prompt, enabled, "
                    "max_retries, deadline_sec, misfire_grace_sec, last_run_at, last_status, last_output, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        jid, name, bot_id, mission_id, trigger, schedule, interval_sec, prompt, enabled,
                        max_retries, deadline_sec, misfire_grace_sec,
                        int(payload.get("last_run_at") or 0),
                        str(payload.get("last_status") or "idle"),
                        str(payload.get("last_output") or "")[:1500],
                        int(payload.get("created_at") or now),
                    ),
                )
        return next(j for j in self.list_jobs() if j["id"] == jid)

    def toggle_job(self, job_id: str, enabled: bool | None = None) -> dict[str, Any]:
        with self._lock, self._connect() as con:
            row = con.execute("SELECT enabled FROM scheduled_jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise ValueError(f"Job not found: {job_id}")
            new_val = (0 if row["enabled"] else 1) if enabled is None else (1 if enabled else 0)
            con.execute("UPDATE scheduled_jobs SET enabled=? WHERE id=?", (new_val, job_id))
        return next(j for j in self.list_jobs() if j["id"] == job_id)

    def delete_job(self, job_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as con:
            con.execute("DELETE FROM scheduled_jobs WHERE id=?", (job_id,))
            con.execute("DELETE FROM job_runs WHERE job_id=?", (job_id,))
        return self.list_jobs()

    def _acquire_slot_lease(self, job_id: str, slot_key: str, deadline_sec: int, now: int) -> bool:
        """Atomically acquire execution lease; prevents duplicate concurrent or same-slot execution."""
        lease_exp = now + max(15, int(deadline_sec) + 15)
        with self._lock, self._connect() as con:
            cur = con.execute(
                "UPDATE scheduled_jobs SET status='running', lease_owner=?, lease_expires_at=?, last_slot_key=? "
                "WHERE id=? AND status!='running' AND last_slot_key!=?",
                (self.worker_id, lease_exp, slot_key, job_id, slot_key),
            )
            return cur.rowcount == 1

    def run_job(
        self,
        job_id: str,
        executor: Callable[[str, str], Any] | None = None,
        *,
        slot_key: str = "",
        event_payload: dict[str, Any] | None = None,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        now = int(now_ts if now_ts is not None else time.time())
        with self._lock, self._connect() as con:
            row = con.execute("SELECT * FROM scheduled_jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise ValueError(f"Job not found: {job_id}")
            job = dict(row)

        effective_slot = slot_key or f"manual:{now}:{uuid.uuid4().hex[:6]}"
        deadline_sec = max(1, int(job.get("deadline_sec") or 90))
        if not self._acquire_slot_lease(job_id, effective_slot, deadline_sec, now):
            return {"skipped_duplicate": True, "job_id": job_id, "slot_key": effective_slot}

        prompt = str(job["prompt"])
        if event_payload:
            prompt = f"{prompt}\nWebhook payload: {json.dumps(event_payload, ensure_ascii=False)[:600]}"
        bot_id = str(job["bot_id"] or "atlas")

        t0 = time.perf_counter()
        if executor is None:
            exec_res: ExecutionResult = exec_failed("No job executor configured", retryable=True)
        else:
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            fut = pool.submit(executor, bot_id, prompt)
            try:
                raw = fut.result(timeout=float(deadline_sec))
                elapsed = round((time.perf_counter() - t0) * 1000)
                exec_res = coerce_result(raw, elapsed_ms=elapsed)
            except concurrent.futures.TimeoutError:
                elapsed = round((time.perf_counter() - t0) * 1000)
                exec_res = exec_failed(f"Job exceeded deadline of {deadline_sec}s", retryable=True, elapsed_ms=elapsed)
            except Exception as exc:
                elapsed = round((time.perf_counter() - t0) * 1000)
                exec_res = exec_failed(str(exc), retryable=True, elapsed_ms=elapsed)
            finally:
                pool.shutdown(wait=False, cancel_futures=True)

        fin = int(now_ts if now_ts is not None else time.time())
        run_id = exec_res.task_id or f"run_{uuid.uuid4().hex[:12]}"
        output_str = (exec_res.output or exec_res.error or "")[:1500]

        with self._lock, self._connect() as con:
            rc = int(job.get("retry_count") or 0)
            max_r = int(job.get("max_retries") or 0)
            if exec_res.ok:
                new_rc = 0
                next_retry = 0
                final_status = "completed"
            elif exec_res.retryable and rc < max_r:
                new_rc = rc + 1
                backoff = min(3600, 30 * (2 ** (new_rc - 1)))
                next_retry = fin + backoff
                final_status = "retrying"
            else:
                new_rc = 0
                next_retry = 0
                final_status = exec_res.status

            con.execute(
                "UPDATE scheduled_jobs SET status='idle', lease_owner='', lease_expires_at=0, "
                "retry_count=?, next_retry_at=?, last_run_at=?, last_status=?, last_output=? WHERE id=?",
                (new_rc, next_retry, fin, final_status, output_str, job_id),
            )
            con.execute(
                "INSERT INTO job_runs (id, job_id, slot_key, started_at, finished_at, status, verified, steps_completed, steps_total, error, retryable, elapsed_ms, output) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, job_id, effective_slot, now, fin,
                    exec_res.status, 1 if exec_res.verified else 0,
                    exec_res.steps_completed, exec_res.steps_total,
                    exec_res.error, 1 if exec_res.retryable else 0,
                    exec_res.elapsed_ms, output_str,
                ),
            )

        updated_job = next(j for j in self.list_jobs() if j["id"] == job_id)
        return {
            "skipped_duplicate": False,
            "job": updated_job,
            "automation": updated_job,
            "run": updated_job["runs"][0] if updated_job.get("runs") else exec_res.to_dict(),
            "result": exec_res.to_dict(),
        }

    def tick(self, executor: Callable[[str, str], Any] | None = None, *, now_ts: float | None = None) -> list[dict[str, Any]]:
        """Evaluate all enabled jobs for due schedules, missed-schedule catch-up, and pending retries."""
        now = int(now_ts if now_ts is not None else time.time())
        self.recover_stale_leases(now)
        dt = datetime.fromtimestamp(now)

        due_runs: list[tuple[str, str]] = []
        with self._lock, self._connect() as con:
            rows = con.execute("SELECT * FROM scheduled_jobs WHERE enabled=1 AND status!='running'").fetchall()
            for r in rows:
                jid = r["id"]
                next_retry = int(r["next_retry_at"] or 0)
                rc = int(r["retry_count"] or 0)
                if next_retry > 0:
                    if now >= next_retry:
                        due_runs.append((jid, f"retry:{rc}:{next_retry}"))
                    continue

                trig = str(r["trigger"] or "")
                last = int(r["last_run_at"] or 0)
                if trig == "interval":
                    iv = max(10, int(r["interval_sec"] or 3600))
                    if now - last >= iv:
                        slot_bucket = now // iv
                        slot = f"interval:{iv}:{slot_bucket}"
                        if r["last_slot_key"] != slot:
                            due_runs.append((jid, slot))
                elif trig == "daily":
                    sched = str(r["schedule"] or "09:00").strip()
                    parts = sched.split(":")
                    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                        sched_dt = dt.replace(hour=int(parts[0]) % 24, minute=int(parts[1]) % 60, second=0, microsecond=0)
                        sched_epoch = int(sched_dt.timestamp())
                        grace = max(60, int(r["misfire_grace_sec"] or 3600))
                        slot = f"daily:{dt.strftime('%Y-%m-%d')}:{sched}"
                        if sched_epoch <= now <= sched_epoch + grace and r["last_slot_key"] != slot:
                            due_runs.append((jid, slot))

        results = []
        for jid, slot in due_runs:
            out = self.run_job(jid, executor=executor, slot_key=slot, now_ts=now)
            if not out.get("skipped_duplicate"):
                results.append(out)
        return results

    def start_worker(self, executor: Callable[[str, str], Any] | None = None, poll_sec: float = 15.0) -> None:
        if self._worker_started:
            return
        self._worker_started = True
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    self.tick(executor=executor)
                except Exception:
                    pass
                self._stop_event.wait(poll_sec)

        threading.Thread(target=_loop, daemon=True, name="atlas-durable-scheduler").start()
