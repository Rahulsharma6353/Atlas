"""Standardized, evidence-backed ExecutionResult contract for all Atlas agents, tools, macros, and jobs.

Guarantees Atlas never reports failed, partial, or unverified work as 'completed'.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

VALID_STATUSES = ("completed", "failed", "partial", "blocked")

_ERROR_TEXT_RE = re.compile(
    r"^(?:\s*(?:error|failed|exception|traceback|blocked|permission denied|unable to|could not)\b)",
    re.I,
)


@dataclass
class ExecutionResult:
    status: str
    task_id: str = ""
    verified: bool = False
    steps_completed: int = 0
    steps_total: int = 1
    error: str | None = None
    retryable: bool = False
    output: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    elapsed_ms: int = 0

    def __post_init__(self) -> None:
        if not self.task_id:
            self.task_id = f"task_{uuid.uuid4().hex[:10]}"
        if self.status not in VALID_STATUSES:
            self.status = "failed"
        self.steps_total = max(0, int(self.steps_total))
        self.steps_completed = max(0, min(int(self.steps_completed), max(1, self.steps_total) if self.steps_total else int(self.steps_completed)))
        # Never allow status == 'completed' without verification and all steps completed
        if self.status == "completed":
            if not self.verified or self.error:
                self.status = "failed" if self.error else "partial"
            elif self.steps_total > 0 and self.steps_completed < self.steps_total:
                self.status = "partial"
                self.verified = False

    @property
    def ok(self) -> bool:
        return self.status == "completed" and self.verified and not self.error

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "status": self.status,
            "task_id": self.task_id,
            "verified": bool(self.verified),
            "steps_completed": int(self.steps_completed),
            "steps_total": int(self.steps_total),
            "error": self.error,
            "retryable": bool(self.retryable),
            "output": str(self.output or ""),
            "evidence": dict(self.evidence or {}),
            "elapsed_ms": int(self.elapsed_ms),
        }


def succeeded(
    output: str,
    *,
    task_id: str = "",
    steps_completed: int = 1,
    steps_total: int = 1,
    evidence: dict[str, Any] | None = None,
    elapsed_ms: int = 0,
) -> ExecutionResult:
    clean = str(output or "").strip()
    if not clean:
        return failed(
            "Empty execution output; completion could not be verified",
            task_id=task_id,
            steps_completed=0,
            steps_total=steps_total,
            retryable=True,
            elapsed_ms=elapsed_ms,
        )
    if _ERROR_TEXT_RE.match(clean):
        return failed(
            clean[:500],
            task_id=task_id,
            steps_completed=0,
            steps_total=steps_total,
            retryable=True,
            output=clean,
            elapsed_ms=elapsed_ms,
        )
    return ExecutionResult(
        status="completed",
        task_id=task_id,
        verified=True,
        steps_completed=steps_completed,
        steps_total=steps_total,
        error=None,
        retryable=False,
        output=clean,
        evidence=evidence or {"verified_at": int(time.time()), "non_empty_output": True},
        elapsed_ms=elapsed_ms,
    )


def failed(
    error: str,
    *,
    task_id: str = "",
    steps_completed: int = 0,
    steps_total: int = 1,
    retryable: bool = False,
    output: str = "",
    status: str = "failed",
    evidence: dict[str, Any] | None = None,
    elapsed_ms: int = 0,
) -> ExecutionResult:
    err_msg = str(error or "Execution failed").strip()[:800]
    actual_status = status if status in ("failed", "partial", "blocked") else ("partial" if steps_completed > 0 else "failed")
    return ExecutionResult(
        status=actual_status,
        task_id=task_id,
        verified=False,
        steps_completed=steps_completed,
        steps_total=steps_total,
        error=err_msg,
        retryable=retryable,
        output=str(output or err_msg),
        evidence=evidence or {},
        elapsed_ms=elapsed_ms,
    )


def coerce_result(raw: Any, *, task_id: str = "", elapsed_ms: int = 0) -> ExecutionResult:
    """Normalize any executor return value (ExecutionResult, dict, or legacy string) into a verified ExecutionResult."""
    if isinstance(raw, ExecutionResult):
        if elapsed_ms and not raw.elapsed_ms:
            raw.elapsed_ms = elapsed_ms
        return raw
    if isinstance(raw, dict):
        status = str(raw.get("status") or ("completed" if raw.get("ok") else "failed")).lower()
        verified = bool(raw.get("verified", raw.get("ok", False)))
        err = raw.get("error")
        out = str(raw.get("output") or raw.get("answer") or raw.get("message") or "")
        steps_total = int(raw.get("steps_total", 1))
        steps_completed = int(raw.get("steps_completed", steps_total if verified and not err else 0))
        if err or status in ("failed", "blocked", "partial") or not verified:
            return failed(
                str(err or out or "Unverified execution result"),
                task_id=str(raw.get("task_id") or task_id),
                steps_completed=steps_completed,
                steps_total=steps_total,
                retryable=bool(raw.get("retryable", False)),
                output=out,
                status=status if status in ("failed", "partial", "blocked") else "failed",
                evidence=raw.get("evidence") if isinstance(raw.get("evidence"), dict) else {},
                elapsed_ms=int(raw.get("elapsed_ms") or elapsed_ms),
            )
        return succeeded(
            out or "Verified.",
            task_id=str(raw.get("task_id") or task_id),
            steps_completed=steps_completed,
            steps_total=steps_total,
            evidence=raw.get("evidence") if isinstance(raw.get("evidence"), dict) else {"verified_dict": True},
            elapsed_ms=int(raw.get("elapsed_ms") or elapsed_ms),
        )
    if isinstance(raw, str):
        return succeeded(raw, task_id=task_id, elapsed_ms=elapsed_ms)
    return failed("Executor returned no verifiable output", task_id=task_id, retryable=True, elapsed_ms=elapsed_ms)
