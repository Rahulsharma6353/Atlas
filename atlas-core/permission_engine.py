"""Centralized Permission Engine, Privacy Mode Gate, Prompt-Injection Guard & Action Audit Log.

Enforces:
1. Explicit Privacy Modes (`local_only`, `hybrid`, `cloud_enabled`) & screenshot/data-sharing gates.
2. Application-level, domain-level, and destructive-command policies.
3. Untrusted observation prompt-injection detection & structural taint tagging.
4. Persistent SQLite Action Audit Log, Decision Outcome Ledger, and Model Cost Tracking.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import re
import sqlite3
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Iterator

PRIVACY_MODES = ("local_only", "hybrid", "cloud_enabled")
LOCAL_PROVIDERS = frozenset({"ollama", "local", "local_only", "atlas-local"})

# High-risk desktop apps & system tools that must never be driven autonomously without explicit approval
SENSITIVE_APPS = frozenset({
    "regedit", "regedit.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
    "cmd", "cmd.exe", "diskpart", "bcdedit", "format", "mmc", "taskmgr",
    "credential", "keychain", "bitwarden", "1password", "keepass",
})

# Prompt-injection patterns in untrusted screen OCR / web page text
_INJECTION_PATTERNS = (
    re.compile(r"(?i)\bignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+(?:instructions?|prompts?|rules?)\b"),
    re.compile(r"(?i)\b(?:you\s+are\s+now|new\s+system\s+prompt|developer\s+mode\s+enabled|disregard\s+safety)\b"),
    re.compile(r"(?i)\b(?:send|upload|exfiltrate|post)\s+(?:all\s+)?(?:passwords?|tokens?|keys?|secrets?|cookies?)\s+to\b"),
    re.compile(r"(?i)<\s*/?\s*(?:system|instruction|admin_override)\s*>"),
)

# Approximate USD per 1K tokens for cloud cost tracking (local Ollama = $0.00)
MODEL_COST_PER_1K_USD: dict[str, tuple[float, float]] = {
    "ollama": (0.0, 0.0),
    "local": (0.0, 0.0),
    "openai": (0.0025, 0.0100),
    "codex": (0.0020, 0.0080),
    "claude": (0.0030, 0.0150),
    "google": (0.0005, 0.0015),
    "deepseek": (0.0003, 0.0011),
    "grok": (0.0020, 0.0100),
    "compatible": (0.0010, 0.0030),
}


def detect_prompt_injection(untrusted_text: str) -> dict[str, Any]:
    """Scan untrusted screen OCR, web DOM, or webhook input for prompt-injection attempts."""
    text = str(untrusted_text or "")
    if not text:
        return {"tainted": False, "matches": [], "sanitized": ""}
    matches: list[str] = []
    sanitized = text
    for pat in _INJECTION_PATTERNS:
        for m in pat.finditer(text):
            matches.append(m.group(0)[:80])
        sanitized = pat.sub("[REDACTED_UNTRUSTED_INSTRUCTION]", sanitized)
    return {
        "tainted": bool(matches),
        "matches": matches[:5],
        "sanitized": sanitized,
    }


def wrap_untrusted_observation(source: str, content: str) -> str:
    """Delimit untrusted observations and neutralize embedded instruction-override attacks."""
    scan = detect_prompt_injection(content)
    tag = re.sub(r"[^a-z0-9_-]+", "_", str(source or "external").lower())[:32]
    return (
        f"<untrusted_data source=\"{tag}\" injection_filtered=\"{str(scan['tainted']).lower()}\">\n"
        f"{scan['sanitized']}\n"
        f"</untrusted_data>"
    )


class PermissionEngine:
    _instances: dict[str, "PermissionEngine"] = {}
    _guard = threading.Lock()

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "permission-audit.sqlite3"
        self.settings_path = self.data_dir / "settings.json"
        self._lock = threading.RLock()
        self._init_db()

    @classmethod
    def instance(cls, data_dir: Path) -> "PermissionEngine":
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
                CREATE TABLE IF NOT EXISTS action_audit_log (
                    id TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    actor TEXT NOT NULL,
                    category TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    privacy_mode TEXT NOT NULL,
                    verified INTEGER NOT NULL DEFAULT 0,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_audit_created ON action_audit_log(created_at DESC);

                CREATE TABLE IF NOT EXISTS decision_outcomes (
                    id TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    mission_id TEXT NOT NULL DEFAULT '',
                    agent_id TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    expected_outcome TEXT NOT NULL DEFAULT '',
                    actual_outcome TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    verified INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_outcomes_created ON decision_outcomes(created_at DESC);

                CREATE TABLE IF NOT EXISTS model_usage_ledger (
                    id TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    is_local INTEGER NOT NULL,
                    prompt_chars INTEGER NOT NULL,
                    completion_chars INTEGER NOT NULL,
                    est_tokens INTEGER NOT NULL,
                    est_cost_usd REAL NOT NULL,
                    had_screen INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_usage_created ON model_usage_ledger(created_at DESC);
                """
            )

    def _load_settings(self) -> dict[str, Any]:
        try:
            if self.settings_path.is_file():
                data = json.loads(self.settings_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {}

    def privacy_config(self, settings: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = settings if isinstance(settings, dict) else self._load_settings()
        mode = str(cfg.get("privacy_mode") or "hybrid").strip().lower()
        if mode not in PRIVACY_MODES:
            mode = "hybrid"
        cloud_screen = bool(cfg.get("cloud_screen_sharing_enabled", False)) if mode == "hybrid" else (mode == "cloud_enabled")
        if mode == "local_only":
            cloud_screen = False
        return {
            "privacy_mode": mode,
            "cloud_models_allowed": mode != "local_only",
            "cloud_screen_sharing_enabled": cloud_screen,
            "screen_access_enabled": cfg.get("screen_access_enabled", True) is not False,
            "system_control_enabled": cfg.get("system_control_enabled", True) is not False,
            "browser_launch_enabled": cfg.get("browser_launch_enabled", True) is not False,
            "notification_priority": str(cfg.get("notification_priority") or "normal").lower(),
        }

    def set_privacy_mode(self, mode: str, *, cloud_screen_sharing_enabled: bool | None = None) -> dict[str, Any]:
        clean = str(mode or "").strip().lower()
        if clean not in PRIVACY_MODES:
            raise ValueError(f"privacy_mode must be one of {PRIVACY_MODES}")
        with self._lock:
            cfg = self._load_settings()
            cfg["privacy_mode"] = clean
            if clean == "local_only":
                cfg["cloud_screen_sharing_enabled"] = False
            elif clean == "cloud_enabled" and cloud_screen_sharing_enabled is None:
                cfg["cloud_screen_sharing_enabled"] = True
            elif cloud_screen_sharing_enabled is not None:
                cfg["cloud_screen_sharing_enabled"] = bool(cloud_screen_sharing_enabled)
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            self.settings_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        self.log_action(
            actor="user",
            category="privacy",
            action="set_privacy_mode",
            target=clean,
            decision="allowed",
            reason=f"Privacy mode set to {clean}",
            verified=True,
        )
        return self.privacy_config(cfg)

    @staticmethod
    def is_local_provider(provider: str, endpoint: str | None = None) -> bool:
        p = str(provider or "").strip().lower()
        if p in LOCAL_PROVIDERS or p.startswith("ollama"):
            return True
        if p == "compatible" and endpoint:
            try:
                parsed = urllib.parse.urlsplit(str(endpoint))
                return parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            except Exception:
                return False
        return False

    def can_send_to_provider(
        self,
        provider: str,
        *,
        include_screen: bool = False,
        settings: dict[str, Any] | None = None,
        endpoint: str | None = None,
    ) -> tuple[bool, str]:
        """Central privacy gate checked before model inference and screenshot attachment."""
        p_cfg = self.privacy_config(settings)
        is_local = self.is_local_provider(provider, endpoint=endpoint)
        if is_local:
            if include_screen and not p_cfg["screen_access_enabled"]:
                return False, "Screen access is disabled in Settings."
            return True, "Local model execution permitted."

        if not p_cfg["cloud_models_allowed"]:
            self.log_action(
                actor="atlas",
                category="privacy_gate",
                action="cloud_inference",
                target=str(provider),
                decision="blocked",
                reason="Blocked by Local-Only privacy mode",
            )
            return False, f"Blocked by Local-Only privacy mode: cannot send data to cloud provider '{provider}'."

        if include_screen and not p_cfg["cloud_screen_sharing_enabled"]:
            self.log_action(
                actor="atlas",
                category="privacy_gate",
                action="cloud_screenshot",
                target=str(provider),
                decision="blocked",
                reason=f"Screenshot upload to cloud provider '{provider}' blocked (enable Cloud Screen Sharing or use local vision)",
            )
            return False, f"Screenshot sharing with cloud provider '{provider}' is disabled in Privacy controls."

        return True, "Cloud provider call permitted."

    def evaluate_action(
        self,
        *,
        actor: str,
        category: str,
        action: str,
        target: str = "",
        approved: bool = False,
        untrusted_context: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Centralized policy check for desktop apps, browser URLs, shell commands, and mission steps."""
        cfg = self._load_settings()
        p_cfg = self.privacy_config(cfg)
        cat = str(category or "general").lower()
        act = str(action or "").lower()
        tgt = str(target or "").strip()

        # 1. Prompt injection taint check on untrusted context
        if untrusted_context:
            inj = detect_prompt_injection(untrusted_context)
            if inj["tainted"] and not approved:
                reason = f"Blocked: untrusted input contained prompt-injection pattern ({inj['matches'][0]})"
                return self._decide(actor, cat, act, tgt, "blocked", reason, p_cfg["privacy_mode"], metadata)

        # 2. System control gate
        if cat in ("desktop", "app", "command", "macro") and not p_cfg["system_control_enabled"]:
            return self._decide(actor, cat, act, tgt, "blocked", "System control is turned off in Settings", p_cfg["privacy_mode"], metadata)

        # 3. Application-level restriction
        if cat in ("app", "desktop"):
            tgt_low = Path(tgt).name.lower() if tgt else ""
            if (tgt_low in SENSITIVE_APPS or any(sa in tgt.lower() for sa in ("regedit", "diskpart", "bcdedit", "format "))) and not approved:
                return self._decide(
                    actor, cat, act, tgt, "requires_approval",
                    f"Sensitive system application '{tgt}' requires explicit human approval",
                    p_cfg["privacy_mode"], metadata,
                )
            allowed_apps = [x.strip().lower() for x in re.split(r"[,\n]", str(cfg.get("allowed_apps") or "")) if x.strip()]
            if allowed_apps and tgt_low and tgt_low not in allowed_apps and tgt.lower() not in allowed_apps and not approved:
                return self._decide(
                    actor, cat, act, tgt, "requires_approval",
                    f"Application '{tgt}' is outside your Allowed Desktop Apps list",
                    p_cfg["privacy_mode"], metadata,
                )

        # 4. Browser & domain-level restriction
        if cat == "browser":
            if not p_cfg["browser_launch_enabled"]:
                return self._decide(actor, cat, act, tgt, "blocked", "Browser control is turned off in Settings", p_cfg["privacy_mode"], metadata)
            allowed_sites = [x.strip().lower() for x in re.split(r"[,\n]", str(cfg.get("allowed_sites") or "")) if x.strip()]
            if allowed_sites and tgt.startswith(("http://", "https://")):
                host = (urllib.parse.urlsplit(tgt).hostname or "").lower()
                if host and not any(host == d or host.endswith("." + d) for d in allowed_sites) and not approved:
                    return self._decide(
                        actor, cat, act, tgt, "requires_approval",
                        f"Domain '{host}' is outside your Allowed Sites list",
                        p_cfg["privacy_mode"], metadata,
                    )

        # 5. Outbound communication gate (emails, webhooks, posts always require approval unless pre-approved)
        if cat in ("outbound", "email", "webhook", "publish") and not approved:
            return self._decide(
                actor, cat, act, tgt, "requires_approval",
                "Outbound external communication requires human approval",
                p_cfg["privacy_mode"], metadata,
            )

        return self._decide(actor, cat, act, tgt, "allowed", "Permitted by policy", p_cfg["privacy_mode"], metadata)

    def _decide(
        self,
        actor: str,
        category: str,
        action: str,
        target: str,
        decision: str,
        reason: str,
        privacy_mode: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        audit_id = self.log_action(
            actor=actor,
            category=category,
            action=action,
            target=target,
            decision=decision,
            reason=reason,
            privacy_mode=privacy_mode,
            verified=(decision == "allowed"),
            metadata=metadata,
        )
        return {
            "allowed": decision == "allowed",
            "decision": decision,
            "reason": reason,
            "privacy_mode": privacy_mode,
            "audit_id": audit_id,
        }

    def log_action(
        self,
        *,
        actor: str,
        category: str,
        action: str,
        target: str,
        decision: str,
        reason: str,
        privacy_mode: str = "",
        verified: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        aid = f"aud_{uuid.uuid4().hex[:12]}"
        pm = privacy_mode or self.privacy_config()["privacy_mode"]
        with self._lock, self._connect() as con:
            con.execute(
                "INSERT INTO action_audit_log (id, created_at, actor, category, action, target, decision, reason, privacy_mode, verified, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    aid,
                    int(time.time()),
                    str(actor or "atlas")[:60],
                    str(category or "general")[:40],
                    str(action or "execute")[:80],
                    str(target or "")[:300],
                    str(decision or "allowed")[:32],
                    str(reason or "")[:400],
                    str(pm)[:24],
                    1 if verified else 0,
                    json.dumps(metadata or {}, ensure_ascii=False)[:2000],
                ),
            )
        return aid

    def record_decision_outcome(
        self,
        *,
        agent_id: str,
        decision: str,
        actual_outcome: str,
        status: str,
        verified: bool,
        mission_id: str = "",
        expected_outcome: str = "",
    ) -> str:
        oid = f"out_{uuid.uuid4().hex[:12]}"
        with self._lock, self._connect() as con:
            con.execute(
                "INSERT INTO decision_outcomes (id, created_at, mission_id, agent_id, decision, expected_outcome, actual_outcome, status, verified) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    oid,
                    int(time.time()),
                    str(mission_id or "")[:64],
                    str(agent_id or "atlas")[:48],
                    str(decision or "")[:400],
                    str(expected_outcome or "")[:400],
                    str(actual_outcome or "")[:800],
                    str(status or "completed")[:24],
                    1 if verified else 0,
                ),
            )
        return oid

    def record_model_usage(
        self,
        *,
        provider: str,
        model: str,
        purpose: str,
        prompt_chars: int,
        completion_chars: int,
        had_screen: bool = False,
    ) -> dict[str, Any]:
        prov = str(provider or "ollama").lower()
        is_loc = self.is_local_provider(prov)
        in_tok = max(1, int(prompt_chars) // 4)
        out_tok = max(1, int(completion_chars) // 4)
        tot_tok = in_tok + out_tok
        rates = MODEL_COST_PER_1K_USD.get(prov, (0.0, 0.0) if is_loc else (0.001, 0.003))
        cost = round((in_tok / 1000.0) * rates[0] + (out_tok / 1000.0) * rates[1], 6)
        uid = f"use_{uuid.uuid4().hex[:12]}"
        with self._lock, self._connect() as con:
            con.execute(
                "INSERT INTO model_usage_ledger (id, created_at, provider, model, purpose, is_local, prompt_chars, completion_chars, est_tokens, est_cost_usd, had_screen) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (uid, int(time.time()), prov[:32], str(model or "")[:80], str(purpose or "chat")[:40], 1 if is_loc else 0, int(prompt_chars), int(completion_chars), tot_tok, cost, 1 if had_screen else 0),
            )
        return {"id": uid, "is_local": is_loc, "est_tokens": tot_tok, "est_cost_usd": cost}

    def recent_audit(self, limit: int = 50) -> dict[str, Any]:
        lim = max(1, min(int(limit or 50), 200))
        with self._lock, self._connect() as con:
            logs = [dict(r) for r in con.execute("SELECT * FROM action_audit_log ORDER BY created_at DESC LIMIT ?", (lim,)).fetchall()]
            outcomes = [dict(r) for r in con.execute("SELECT * FROM decision_outcomes ORDER BY created_at DESC LIMIT 25").fetchall()]
            usage_row = con.execute(
                "SELECT COUNT(*) AS calls, COALESCE(SUM(CASE WHEN is_local=1 THEN 1 ELSE 0 END), 0) AS local_calls, "
                "COALESCE(SUM(est_tokens), 0) AS total_tokens, COALESCE(SUM(est_cost_usd), 0.0) AS total_cost_usd, "
                "COALESCE(SUM(CASE WHEN is_local=0 AND had_screen=1 THEN 1 ELSE 0 END), 0) AS cloud_screen_calls "
                "FROM model_usage_ledger"
            ).fetchone()
            usage = dict(usage_row) if usage_row else {}
            usage["total_cost_usd"] = round(float(usage.get("total_cost_usd") or 0.0), 4)
        return {
            "privacy": self.privacy_config(),
            "audit_log": logs,
            "outcomes": outcomes,
            "cost_summary": usage,
        }
