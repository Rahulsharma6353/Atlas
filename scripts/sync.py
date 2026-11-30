#!/usr/bin/env python3
"""Validate, commit, and push Atlas repository changes."""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args: str, capture: bool = False) -> str:
    completed = subprocess.run(
        args,
        cwd=ROOT,
        check=True,
        text=True,
        capture_output=capture,
    )
    return completed.stdout.strip() if capture else ""


def main() -> None:
    run(sys.executable, str(ROOT / "scripts" / "validate_repo.py"), capture=True)
    run("git", "add", "-A")
    changed = run("git", "diff", "--cached", "--name-only", capture=True)
    if not changed:
        return
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    run("git", "commit", "-m", f"sync: Atlas data {timestamp}")
    run("git", "push", "origin", "HEAD")
    print(f"Atlas synchronized: {len(changed.splitlines())} file(s)")


if __name__ == "__main__":
    main()
