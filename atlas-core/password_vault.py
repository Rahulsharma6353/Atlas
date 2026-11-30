"""Local-only DPAPI-encrypted Password Vault for Atlas bots (zero public-internet / LLM leakage)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import struct
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import secret_store

DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$|^localhost$|^127\.0\.0\.1$")
BOT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,40}$")


def normalize_totp_secret(raw: str) -> str:
    """Accept either a Base32 authenticator key or an otpauth://totp/... URI."""
    text = str(raw or "").strip()
    if not text:
        return ""
    if text.lower().startswith("otpauth://"):
        parsed = urllib.parse.urlparse(text)
        q = urllib.parse.parse_qs(parsed.query)
        text = (q.get("secret") or [""])[0]
    cleaned = re.sub(r"[\s-]+", "", text).upper()
    if not cleaned or not re.fullmatch(r"[A-Z2-7]+=*", cleaned):
        raise ValueError("Authenticator secret must be a valid Base32 key or otpauth:// URI")
    pad = "=" * ((8 - len(cleaned) % 8) % 8)
    base64.b32decode(cleaned + pad, casefold=True)
    return cleaned


def compute_totp(secret_b32: str, *, period: int = 30, digits: int = 6, now: float | None = None) -> dict[str, Any]:
    """RFC 6238 SHA-1 TOTP code generator using Python stdlib only."""
    cleaned = normalize_totp_secret(secret_b32)
    pad = "=" * ((8 - len(cleaned) % 8) % 8)
    key = base64.b32decode(cleaned + pad, casefold=True)
    ts = int(time.time() if now is None else now)
    counter = ts // period
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return {
        "code": str(code_int).zfill(digits),
        "remaining_seconds": period - (ts % period),
        "period": period,
    }


def normalize_domain(raw: str) -> str:
    text = str(raw or "").strip().lower()
    if "://" in text:
        host = (urllib.parse.urlparse(text).hostname or "").lower()
    else:
        host = text.split("/", 1)[0].split(":", 1)[0].strip()
    if host.startswith("www."):
        host = host[4:]
    if not host or not DOMAIN_RE.fullmatch(host):
        raise ValueError("Enter a valid domain (e.g. github.com or mail.google.com)")
    return host


def url_matches_domain(url: str, domain: str) -> bool:
    """Strict HTTPS (or loopback) host match — prevents phishing/cross-domain credential leaks."""
    try:
        parsed = urllib.parse.urlparse(str(url or "").strip())
    except Exception:
        return False
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    dom = normalize_domain(domain)
    if host in ("localhost", "127.0.0.1"):
        if scheme not in ("http", "https"):
            return False
    elif scheme != "https":
        return False
    return host == dom or host.endswith("." + dom)


def _encrypt_secret(plain: str) -> str:
    raw = secret_store._transform(plain.encode("utf-8"), True)
    return base64.b64encode(raw).decode("ascii")


def _decrypt_secret(token_b64: str) -> str:
    if not token_b64:
        return ""
    raw = base64.b64decode(token_b64.encode("ascii"))
    return secret_store._transform(raw, False).decode("utf-8")


class PasswordVault:
    """Encrypted local password manager usable by authorized bots for direct domain-locked login."""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "password-vault.dpapi.json"
        self._lock = threading.RLock()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "entries": [], "audit": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), list):
                data.setdefault("audit", [])
                return data
        except Exception:
            pass
        return {"version": 1, "entries": [], "audit": []}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _public_entry(self, entry: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": entry["id"],
            "label": entry.get("label") or entry["domain"],
            "domain": entry["domain"],
            "username": entry.get("username", ""),
            "allowed_bots": list(entry.get("allowed_bots") or ["*"]),
            "notes": entry.get("notes", ""),
            "has_password": bool(entry.get("password_dpapi_b64")),
            "has_totp": bool(entry.get("totp_dpapi_b64")),
            "updated_at": entry.get("updated_at", 0),
        }

    def _clean_allowed_bots(self, bots: Any) -> list[str]:
        if not bots:
            return ["*"]
        if isinstance(bots, str):
            bots = [x.strip().lower() for x in bots.split(",") if x.strip()]
        if not isinstance(bots, list):
            return ["*"]
        out = []
        for b in bots:
            s = str(b).strip().lower()
            if s == "*":
                return ["*"]
            if BOT_ID_RE.fullmatch(s) and s not in out:
                out.append(s)
        return out or ["*"]

    def list_entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._public_entry(e) for e in self._load()["entries"]]

    def recent_audit(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._load().get("audit", []))[-limit:]

    def upsert(self, payload: dict[str, Any]) -> dict[str, Any]:
        domain = normalize_domain(str(payload.get("domain") or ""))
        username = str(payload.get("username") or "").strip()[:200]
        label = str(payload.get("label") or domain).strip()[:100]
        notes = str(payload.get("notes") or "").strip()[:400]
        password = str(payload.get("password") or "")
        totp_raw = str(payload.get("totp_secret") or "").strip()
        totp_clean = normalize_totp_secret(totp_raw) if totp_raw else ""
        allowed_bots = self._clean_allowed_bots(payload.get("allowed_bots"))
        entry_id = str(payload.get("id") or "").strip()

        with self._lock:
            data = self._load()
            entries = data["entries"]
            existing = next((e for e in entries if e["id"] == entry_id), None) if entry_id else None
            if existing is None and not password and not totp_clean:
                raise ValueError("Password or Authenticator key is required for a new vault entry")
            if existing is None:
                existing = {
                    "id": "pv-" + uuid.uuid4().hex[:10],
                    "domain": domain,
                    "label": label,
                    "username": username,
                    "password_dpapi_b64": _encrypt_secret(password) if password else "",
                    "totp_dpapi_b64": _encrypt_secret(totp_clean) if totp_clean else "",
                    "allowed_bots": allowed_bots,
                    "notes": notes,
                    "updated_at": round(time.time(), 2),
                }
                entries.insert(0, existing)
                action = "created"
            else:
                existing["domain"] = domain
                existing["label"] = label
                existing["username"] = username
                existing["allowed_bots"] = allowed_bots
                existing["notes"] = notes
                if password:
                    existing["password_dpapi_b64"] = _encrypt_secret(password)
                if totp_clean:
                    existing["totp_dpapi_b64"] = _encrypt_secret(totp_clean)
                existing["updated_at"] = round(time.time(), 2)
                action = "updated"

            data["audit"].append({
                "ts": round(time.time(), 2),
                "action": action,
                "domain": domain,
                "label": label,
                "bot_id": "user",
            })
            data["audit"] = data["audit"][-80:]
            self._save(data)
            return self._public_entry(existing)

    def delete(self, entry_id: str) -> dict[str, Any]:
        eid = str(entry_id or "").strip()
        with self._lock:
            data = self._load()
            before = len(data["entries"])
            removed = [e for e in data["entries"] if e["id"] == eid]
            data["entries"] = [e for e in data["entries"] if e["id"] != eid]
            if len(data["entries"]) == before:
                raise FileNotFoundError("Vault entry not found")
            data["audit"].append({
                "ts": round(time.time(), 2),
                "action": "deleted",
                "domain": removed[0]["domain"],
                "label": removed[0].get("label", ""),
                "bot_id": "user",
            })
            data["audit"] = data["audit"][-80:]
            self._save(data)
            return {"ok": True, "deleted": eid}

    def match_for_url(self, url: str, bot_id: str = "atlas") -> list[dict[str, Any]]:
        bid = str(bot_id or "atlas").strip().lower()
        with self._lock:
            out = []
            for e in self._load()["entries"]:
                allowed = e.get("allowed_bots") or ["*"]
                if "*" not in allowed and bid not in allowed:
                    continue
                if url_matches_domain(url, e["domain"]):
                    out.append(self._public_entry(e))
            return out

    def resolve_for_blind_login(self, entry_id: str, url: str, bot_id: str) -> dict[str, str]:
        """Return decrypted credentials ONLY after strict domain + bot authorization check.

        Never log or send the returned password to any LLM or external network endpoint.
        """
        bid = str(bot_id or "atlas").strip().lower()
        eid = str(entry_id or "").strip()
        with self._lock:
            data = self._load()
            entry = next((e for e in data["entries"] if e["id"] == eid), None)
            if entry is None:
                raise FileNotFoundError("Vault entry not found")
            allowed = entry.get("allowed_bots") or ["*"]
            if "*" not in allowed and bid not in allowed:
                raise PermissionError(f"Bot '{bid}' is not authorized to use '{entry.get('label')}'")
            if not url_matches_domain(url, entry["domain"]):
                raise PermissionError(
                    f"Blocked autofill: page URL does not match vault domain '{entry['domain']}' over HTTPS"
                )
            password = _decrypt_secret(entry.get("password_dpapi_b64", ""))
            totp_info = None
            if entry.get("totp_dpapi_b64"):
                totp_sec = _decrypt_secret(entry["totp_dpapi_b64"])
                if totp_sec:
                    totp_info = compute_totp(totp_sec)
            data["audit"].append({
                "ts": round(time.time(), 2),
                "action": "blind_autofill",
                "domain": entry["domain"],
                "label": entry.get("label", ""),
                "bot_id": bid,
            })
            data["audit"] = data["audit"][-80:]
            self._save(data)
            return {
                "id": entry["id"],
                "domain": entry["domain"],
                "username": entry.get("username", ""),
                "password": password,
                "totp_code": totp_info["code"] if totp_info else "",
                "totp_remaining": totp_info["remaining_seconds"] if totp_info else 0,
            }

    def current_totp(self, entry_id: str) -> dict[str, Any]:
        """Generate current 6-digit TOTP code locally for the signed-in user UI."""
        eid = str(entry_id or "").strip()
        with self._lock:
            entry = next((e for e in self._load()["entries"] if e["id"] == eid), None)
            if entry is None:
                raise FileNotFoundError("Vault entry not found")
            tok = entry.get("totp_dpapi_b64", "")
            if not tok:
                raise ValueError("No authenticator key saved for this entry")
            sec = _decrypt_secret(tok)
            info = compute_totp(sec)
            return {"id": eid, "label": entry.get("label", ""), "domain": entry["domain"], **info}

    def redact_text(self, text: str) -> str:
        """Scrub any saved vault password or TOTP secret before outbound LLM calls or logs."""
        if not text or not self.path.exists():
            return text
        out = str(text)
        with self._lock:
            entries = self._load()["entries"]
        for e in entries:
            for field in ("password_dpapi_b64", "totp_dpapi_b64"):
                tok = e.get(field)
                if not tok:
                    continue
                try:
                    sec = _decrypt_secret(tok)
                except Exception:
                    continue
                if len(sec) >= 6 and sec in out:
                    out = out.replace(sec, "[REDACTED_VAULT_SECRET]")
        return out


_VAULT: PasswordVault | None = None
_VAULT_LOCK = threading.Lock()


def vault(data_dir: Path | None = None) -> PasswordVault:
    global _VAULT
    with _VAULT_LOCK:
        if _VAULT is None:
            base = data_dir or (Path(__file__).resolve().parent / "data")
            _VAULT = PasswordVault(base)
        return _VAULT
