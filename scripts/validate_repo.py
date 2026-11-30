#!/usr/bin/env python3
"""Validate Atlas governance and prevent secrets, Obsidian notes, or personal memory data from syncing."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_NAMES = {
    ".env",
    "auth.json",
    "credentials.json",
    "state.db",
    "chat-memory.json",
    "bot-rooms.json",
    "bots.json",
    "voice-profile.json",
    "channels.json",
}
FORBIDDEN_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db", ".jsonl", ".dpapi", ".npy"}
FORBIDDEN_DIRS = {
    "obsidian",
    "memory-vault",
    "chat-history",
    "memory-private",
    "deleted-bots",
    "bot-knowledge",
    "samples",
}
SKIP_WALK_PARTS = {".git", "node_modules", "__pycache__"}

# SHA-256 digests of owner personal/vault/business identifiers (stored hashed so zero personal strings live in code)
PERSONAL_TOKEN_SHA256 = {
    "951ec7429bd8ae7d638762edb346e3feb2a3e1fd42d15f2770032a3ba14d1a22",
    "0753c2f44f3c26dcd318244f586c425ddd5d5d3c56174b3cffb68d283a8bd587",
    "d139945e9e00486290c60706c453bd8c6862612fa033b0c0400b23634c59792c",
    "ac0877a06515c8e179a2b114567084900ff5682f1e18742d3e18db9a72f7abf6",
    "99a79ecdd9afe0710a7d2610e2262843df798ad536d71350fd3c4625be094083",
    "e3a8a103f8d629e1508edcae8a2ab9cc9ba4d1349e9036031d08041bd61fe2c2",
    "867bcbeb0d55f1ad55f128662a53c4dfc99d7faa9baf61b4dafc80d60c01257b",
    "8b2c12912a76653e849503e3f319caaa908c5dfa1e1c3747f4c173c6dbaa3e2a",
    "17bde91d6511f50971cf3e108f9ebcfdb424c485c6e7a18fb8419b07d8e0985e",
    "ba2014de8393f0b9b2f57960b7a0fba52ae8adb1d7fb9167c647f05236235ebe",
}

SECRET_PATTERNS = {
    "GitHub token": re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    "OpenAI-style key": re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "assigned secret": re.compile(r"(?i)(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9_./+\-=]{16,}(?=\s*['\"]?(?:[,;}\n]|$))"),
}
TEXT_SUFFIXES = {"", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".py", ".js", ".mjs", ".cjs", ".html", ".ts", ".tsx", ".jsx", ".sh", ".ps1", ".bat", ".cmd", ".cs", ".sql"}


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def _sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def contains_personal_data(text: str) -> bool:
    words = re.findall(r"[a-z0-9_.@-]{3,}", text.lower())
    for i, w in enumerate(words):
        clean_w = w.strip("._-")
        if _sha256(w) in PERSONAL_TOKEN_SHA256 or _sha256(clean_w) in PERSONAL_TOKEN_SHA256:
            return True
        if "@" in w and _sha256(w.split("@", 1)[0]) in PERSONAL_TOKEN_SHA256:
            return True
        if i + 1 < len(words):
            pair = f"{clean_w} {words[i + 1].strip('._-')}"
            if _sha256(pair) in PERSONAL_TOKEN_SHA256:
                return True
    return False


def validate_registry() -> None:
    path = ROOT / "agents" / "registry.json"
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"invalid agent registry: {exc}")

    if registry.get("main_manager") != "atlas":
        fail("main_manager must be 'atlas'")
    agents = registry.get("agents")
    if not isinstance(agents, list) or not agents:
        fail("agents must be a non-empty list")

    ids: set[str] = set()
    for agent in agents:
        agent_id = agent.get("id") if isinstance(agent, dict) else None
        if not isinstance(agent_id, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", agent_id):
            fail(f"invalid agent id: {agent_id!r}")
        if agent_id in ids:
            fail(f"duplicate agent id: {agent_id}")
        ids.add(agent_id)
        if agent_id == "atlas":
            if agent.get("role") != "main_manager" or agent.get("manager") is not None:
                fail("Atlas must be the root main_manager")
        elif agent.get("manager") != "atlas":
            fail(f"agent {agent_id} must declare manager 'atlas'")

    if "atlas" not in ids:
        fail("Atlas is missing from the registry")


def validate_files() -> None:
    violations: list[str] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT)
        parts_lc = [p.lower() for p in relative.parts]
        if any(part in SKIP_WALK_PARTS for part in parts_lc):
            continue
        if any(d in parts_lc[:-1] for d in FORBIDDEN_DIRS):
            violations.append(f"forbidden personal/memory directory file: {relative}")
            continue
        if relative.as_posix().startswith("atlas-core/data/") and relative.as_posix() != "atlas-core/data/settings.example.json":
            violations.append(f"forbidden runtime data file: {relative}")
            continue
        if path.name in FORBIDDEN_NAMES or path.suffix.lower() in FORBIDDEN_SUFFIXES:
            violations.append(f"forbidden file: {relative}")
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES or path.stat().st_size > 2_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if contains_personal_data(text):
            violations.append(f"personal/Obsidian/memory identifier detected in: {relative}")
        for label, pattern in SECRET_PATTERNS.items():
            for m in pattern.finditer(text):
                snippet = m.group(0)
                if any(tok in snippet for tok in ("process.env.", "os.environ", "your_api_key_here", "YOUR_", "mapboxAccessToken")):
                    continue
                violations.append(f"possible {label}: {relative}")
                break
    if violations:
        fail("sensitive or personal data policy failed:\n  " + "\n  ".join(violations))


def main() -> None:
    validate_registry()
    validate_files()
    print("Atlas repository validation passed (zero secrets, zero personal/Obsidian/memory data)")


if __name__ == "__main__":
    main()
