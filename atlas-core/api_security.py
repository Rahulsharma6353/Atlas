"""Local API hardening for atlas-core: token auth, security headers, key masking, file ACLs."""
import hmac
import json
import os
import secrets
import subprocess
from pathlib import Path

from secret_store import load as _load, save as _save

ATLAS = Path(__file__).resolve().parent.parent
TOKEN_FILE = ATLAS / "home" / "data" / "atlas-api-token.dpapi"
_TOKEN = None

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
LOCAL_HOSTS = frozenset({"127.0.0.1:9120", "localhost:9120"})
LOCAL_ORIGINS = frozenset({"http://127.0.0.1:9120", "http://localhost:9120"})


def local_request(host, origin, fetch_site):
    """Accept the Atlas window or a local program. Refuse a page from another site."""
    if host not in LOCAL_HOSTS or fetch_site == "cross-site":
        return False
    return not origin or origin in LOCAL_ORIGINS


def open_api(method, path):
    """Liveness probe only. It returns no settings, screen, or keys."""
    return method == "GET" and path == "/api/health"


OAUTH_CALLBACKS = frozenset({"/api/google/callback"} | {f"/api/oauth/{a}/callback" for a in ("slack", "figma", "canva", "trello")})


def oauth_callback(method, path, host):
    """A provider's redirect back is cross-site and token-less by design; its one-time state is the guard."""
    return method == "GET" and path in OAUTH_CALLBACKS and host in LOCAL_HOSTS
HTML_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob: https:; media-src 'self' blob: data:; font-src 'self' data:; "
            "connect-src 'self' http://127.0.0.1:11434; frame-src https://www.youtube-nocookie.com; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def _user():
    return os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")


def harden(path):
    """Limit a secret file/folder to the current user, SYSTEM and Administrators (best effort)."""
    path = Path(path)
    if not path.exists():
        return
    perm = "(OI)(CI)F" if path.is_dir() else "F"
    try:
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", _user() + ":" + perm,
                        "SYSTEM:" + perm, "*S-1-5-32-544:" + perm],
                       capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass


def get_token():
    """Return the API token, creating it (DPAPI-protected, user-only ACL) on first use."""
    global _TOKEN
    if _TOKEN:
        return _TOKEN
    try:
        value = _load(TOKEN_FILE)
    except OSError:
        value = ""
    except Exception:
        value = ""
    if not value:
        value = secrets.token_urlsafe(32)
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        harden(TOKEN_FILE.parent)
        _save(TOKEN_FILE, value)
        harden(TOKEN_FILE)
    _TOKEN = value
    return value


def token_matches(candidate):
    if not candidate:
        return False
    return hmac.compare_digest(str(candidate).encode("utf-8"), get_token().encode("utf-8"))


_WRAP = ("<script>(function(){try{var t=%s;localStorage.setItem('atlasToken',t);"
         "if(window.__atlasFetch)return;window.__atlasFetch=1;var f=window.fetch;"
         "window.fetch=function(u,o){try{var x=new URL(typeof u==='string'?u:(u&&u.url)||'',location.href);"
         "if(x.origin===location.origin&&x.pathname.indexOf('/api/')===0){o=Object.assign({},o||{});"
         "var h=new Headers(o.headers||(u&&u.headers)||{});"
         "if(!h.has('X-Atlas-Token'))h.set('X-Atlas-Token',localStorage.getItem('atlasToken')||'');o.headers=h;}}"
         "catch(e){}return f.call(this,u,o);};}catch(e){}})();</script>")


def inject_token(html):
    tag = (_WRAP % json.dumps(get_token())).encode("utf-8")
    lower = html.lower()
    index = lower.find(b"<head>")
    if index >= 0:
        index += len(b"<head>")
        return html[:index] + tag + html[index:]
    return tag + html


def mask(value):
    value = value or ""
    return ("*" * 8 + value[-4:]) if len(value) > 12 else ("*" * 8 if value else "")


def scrub(value):
    """Remove approval codes from responses to callers that did not present the token."""
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items() if k != "approval_code"}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value