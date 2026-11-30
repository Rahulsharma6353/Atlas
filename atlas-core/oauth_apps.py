"""Browser sign-in (OAuth) for Slack, Figma, Canva and Trello. Read-only scopes only.

Each app needs the user's own developer app (client id/secret) once; it and the tokens are
DPAPI-encrypted under data/. Sign-in opens the system browser because the Atlas window only
loads 127.0.0.1:9120. The callback carries a one-time state, which is its only guard.
"""
import base64
import hashlib
import html
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import secret_store
import google_connect

DATA = Path(__file__).resolve().parent / "data"
GOOGLE_APPS = ("gmail", "docs", "calendar", "drive", "slides")  # share one Google sign-in
TIMEOUT = 15
STATE_TTL = 600

# redirect host: Slack and Figma accept http only for localhost; Canva requires 127.0.0.1.
PROVIDERS = {
    "slack": {"authorize": "https://slack.com/oauth/v2/authorize", "token": "https://slack.com/api/oauth.v2.access",
              "params": {"user_scope": "channels:read"}, "auth": "body", "host": "localhost"},
    "figma": {"authorize": "https://www.figma.com/oauth", "token": "https://api.figma.com/v1/oauth/token",
              "refresh": "https://api.figma.com/v1/oauth/refresh",
              "params": {"scope": "current_user:read"}, "auth": "both", "host": "localhost"},
    "canva": {"authorize": "https://www.canva.com/api/oauth/authorize", "token": "https://api.canva.com/rest/v1/oauth/token",
              "params": {"scope": "profile:read design:meta:read"}, "auth": "basic", "pkce": True, "host": "127.0.0.1"},
    # Trello's browser consent returns the token in the URL fragment; the key is public, there is no secret.
    "trello": {"authorize": "https://trello.com/1/authorize", "implicit": True, "host": "127.0.0.1"},
}
WEB_APPS = ("whatsapp", "linkedin", "github", "x", "instagram", "notion", "telegram", "discord")
CALLBACKS = frozenset(f"/api/oauth/{name}/callback" for name in PROVIDERS)
INSTALLABLE = frozenset(GOOGLE_APPS) | frozenset(PROVIDERS) | frozenset(WEB_APPS)
_GOOGLE_LOGIN = "https://accounts.google.com/ServiceLogin?continue="
# The app's own sign-in page; signed-in users land straight in the app.
SIGNIN_PAGES = {"gmail": _GOOGLE_LOGIN + "https://mail.google.com/mail/", "docs": _GOOGLE_LOGIN + "https://docs.google.com/document/",
                "calendar": _GOOGLE_LOGIN + "https://calendar.google.com/", "drive": _GOOGLE_LOGIN + "https://drive.google.com/",
                "slides": _GOOGLE_LOGIN + "https://docs.google.com/presentation/", "trello": "https://trello.com/login",
                "slack": "https://slack.com/signin", "canva": "https://www.canva.com/login", "figma": "https://www.figma.com/login",
                "whatsapp": "https://web.whatsapp.com/", "linkedin": "https://www.linkedin.com/login",
                "github": "https://github.com/login", "x": "https://x.com/i/flow/login",
                "instagram": "https://www.instagram.com/accounts/login/", "notion": "https://www.notion.so/login",
                "telegram": "https://web.telegram.org/", "discord": "https://discord.com/login"}
_ID = re.compile(r"^[\x21-\x7E]{4,512}$")
_TRELLO_TOKEN = re.compile(r"^[A-Za-z0-9]{32,256}$")
STATES = {}
LOCK = threading.Lock()


def _files(name):
    return DATA / f"{name}_oauth_client.dpapi", DATA / f"{name}_oauth_token.dpapi"


def _provider(name):
    if name not in PROVIDERS:
        raise ValueError("Unknown app")
    return PROVIDERS[name]


def redirect_uri(name):
    return f"http://{_provider(name)['host']}:9120/api/oauth/{name}/callback"


def _load(path):
    raw = secret_store.load(path)
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def installed():
    try:
        names = json.loads((DATA / "installed_apps.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    return [n for n in names if n in INSTALLABLE] if isinstance(names, list) else []


def _set_installed(name, on):
    if name not in INSTALLABLE:
        raise ValueError("Unknown app")
    names = [n for n in installed() if n != name] + ([name] if on else [])
    DATA.mkdir(exist_ok=True)
    (DATA / "installed_apps.json").write_text(json.dumps(names), encoding="utf-8")


def install(name):
    _set_installed(name, True)
    return status()


def uninstall(name):
    """Removes the app with its saved developer app and sign-in. The last Google app also signs Google out."""
    _set_installed(name, False)
    (DATA / f"{name}_api_token.dpapi").unlink(missing_ok=True)
    clear_browser_session(name)
    if name in PROVIDERS:
        clear_client(name)
    elif name in GOOGLE_APPS and not any(n in GOOGLE_APPS for n in installed()):
        google_connect.clear_client()
    return status()


def status():
    out = {"installed": installed()}
    for name in PROVIDERS:
        client, token = _files(name)
        out[name] = {"configured": bool(_load(client)), "connected": bool(_load(token)), "redirect": redirect_uri(name)}
    return out


def save_client(name, payload):
    provider = _provider(name)
    cid = str(payload.get("client_id", "")).strip()
    secret = str(payload.get("client_secret", "")).strip()
    if not _ID.match(cid):
        raise ValueError("Paste the app's client ID" if not provider.get("implicit") else "Paste the Trello API key")
    if not provider.get("implicit") and not _ID.match(secret):
        raise ValueError("Paste the app's client secret")
    secret_store.save(_files(name)[0], json.dumps({"client_id": cid, "client_secret": secret}))
    return status()


def clear_client(name):
    for path in _files(name):
        path.unlink(missing_ok=True)
    return status()


def disconnect(name):
    _provider(name)
    _files(name)[1].unlink(missing_ok=True)
    return status()


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def start_signin(name, *, open_browser=True):
    provider = _provider(name)
    if name not in installed():
        raise ValueError(f"Install {name.title()} first")
    client = _load(_files(name)[0])
    if not client:
        raise ValueError("Save this app's client ID first")
    state, now = secrets.token_urlsafe(24), time.time()
    entry = {"app": name, "expires": now + STATE_TTL}
    if provider.get("implicit"):
        params = {"key": client["client_id"], "name": "Atlas", "scope": "read", "expiration": "never",
                  "response_type": "token", "callback_method": "fragment",
                  "return_url": redirect_uri(name) + "?state=" + state}
    else:
        params = {"client_id": client["client_id"], "redirect_uri": redirect_uri(name), "response_type": "code",
                  "state": state, **provider["params"]}
        if provider.get("pkce"):
            entry["verifier"] = _b64(secrets.token_bytes(32))
            params["code_challenge"] = _b64(hashlib.sha256(entry["verifier"].encode()).digest())
            params["code_challenge_method"] = "S256"
    with LOCK:
        for key in [k for k, v in STATES.items() if v["expires"] < now]:
            STATES.pop(key)
        STATES[state] = entry
    url = provider["authorize"] + "?" + urllib.parse.urlencode(params)
    if open_browser:
        webbrowser.open(url, new=2)
    return {"url": url}


def _page(title, text, script=""):
    return ("<!doctype html><html><head><meta charset=utf-8><title>Atlas</title></head><body style=\"font-family:sans-serif\">"
            f"<h2>{html.escape(title)}</h2><p>{html.escape(text)}</p>{script}</body></html>")


# Moves Trello's #token=... into the query so the server sees it; the state stays in the query.
_FRAGMENT = ("<script>var h=location.hash.slice(1);if(h&&location.search.indexOf('token=')<0)"
             "{location.replace(location.pathname+location.search+'&'+h);}</script>")


def _post_token(provider, client, fields):
    headers = {"User-Agent": "Atlas", "Content-Type": "application/x-www-form-urlencoded"}
    body = {"client_id": client["client_id"], **fields}
    if provider["auth"] in ("basic", "both"):
        headers["Authorization"] = "Basic " + base64.b64encode(f"{client['client_id']}:{client['client_secret']}".encode()).decode()
    if provider["auth"] in ("body", "both"):
        body["client_secret"] = client["client_secret"]
    url = provider["refresh"] if fields.get("grant_type") == "refresh_token" and provider.get("refresh") else provider["token"]
    req = urllib.request.Request(url, data=urllib.parse.urlencode(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
        tokens = json.loads(response.read())
    if tokens.get("ok") is False:  # Slack reports errors with HTTP 200
        raise ValueError(str(tokens.get("error", "refused")))
    if "authed_user" in tokens:  # Slack user-scope token
        tokens = {**tokens["authed_user"], "team": (tokens.get("team") or {}).get("name", "")}
    if not tokens.get("access_token"):
        raise ValueError("no access token returned")
    if tokens.get("expires_in"):
        tokens["expires_at"] = time.time() + float(tokens["expires_in"])
    return tokens


def handle_callback(name, query):
    provider = _provider(name)
    one = lambda key: query.get(key, [""])[0]
    if one("error"):
        return _page("Sign-in cancelled", one("error"))
    if provider.get("implicit") and not one("token"):
        return _page("Finishing sign-in…", "One moment.", _FRAGMENT)
    with LOCK:
        entry = STATES.pop(one("state"), None)
    if not entry or entry["app"] != name or time.time() > entry["expires"]:
        return _page("Sign-in expired", "Start again from Atlas.")
    client = _load(_files(name)[0])
    if not client:
        return _page("App not set up", "Save the client ID in Atlas first.")
    try:
        if provider.get("implicit"):
            if not _TRELLO_TOKEN.match(one("token")):
                raise ValueError("unexpected token format")
            tokens = {"access_token": one("token")}
        else:
            fields = {"grant_type": "authorization_code", "code": one("code"), "redirect_uri": redirect_uri(name)}
            if entry.get("verifier"):
                fields["code_verifier"] = entry["verifier"]
            tokens = _post_token(provider, client, fields)
    except (urllib.error.URLError, ValueError, KeyError) as exc:
        return _page("Sign-in failed", str(getattr(exc, "reason", exc)))
    secret_store.save(_files(name)[1], json.dumps(tokens))
    return _page(f"{name.title()} connected", "You can close this tab and return to Atlas.", "<script>window.close()</script>")


def _token(name):
    client_file, token_file = _files(name)
    tokens = _load(token_file)
    if not tokens:
        raise ValueError(f"Sign in with {name.title()} first")
    if tokens.get("expires_at") and time.time() > tokens["expires_at"] - 60:
        client = _load(client_file)
        if not tokens.get("refresh_token") or not client:
            raise ValueError(f"{name.title()} sign-in expired. Sign in again.")
        fresh = _post_token(PROVIDERS[name], client, {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]})
        tokens = {**tokens, **fresh}
        secret_store.save(token_file, json.dumps(tokens))
    return tokens


def _get(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Atlas", **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
        return json.loads(response.read())


def _slack(tokens):
    auth = {"Authorization": "Bearer " + tokens["access_token"]}
    me = _get("https://slack.com/api/auth.test", auth)
    res = _get("https://slack.com/api/conversations.list?limit=10&exclude_archived=true&types=public_channel", auth)
    if not me.get("ok") or not res.get("ok"):
        raise ValueError("Slack: " + str(res.get("error") or me.get("error") or "refused"))
    return {"account": f"{me.get('user', '?')} @ {me.get('team', '?')}", "items": ["#" + c.get("name", "?") for c in res.get("channels", [])]}


def _figma(tokens):
    me = _get("https://api.figma.com/v1/me", {"Authorization": "Bearer " + tokens["access_token"]})
    return {"account": f"{me.get('handle', '?')} ({me.get('email', '')})", "items": []}


def _canva(tokens):
    auth = {"Authorization": "Bearer " + tokens["access_token"]}
    me = _get("https://api.canva.com/rest/v1/users/me/profile", auth)
    designs = _get("https://api.canva.com/rest/v1/designs?ownership=any&sort_by=modified_descending", auth)
    return {"account": (me.get("profile") or {}).get("display_name", "?"),
            "items": [d.get("title") or "Untitled" for d in designs.get("items", [])[:10]]}


def _trello(tokens):
    key = (_load(_files("trello")[0]) or {}).get("client_id", "")
    query = urllib.parse.urlencode({"key": key, "token": tokens["access_token"], "filter": "open", "fields": "name"})
    return {"items": [b.get("name", "Untitled") for b in _get("https://api.trello.com/1/members/me/boards?" + query)[:10]]}


import os
import shutil
import sqlite3
import tempfile

READERS = {"slack": _slack, "figma": _figma, "canva": _canva, "trello": _trello}

APP_HOME_URLS = {
    "gmail": "https://mail.google.com/mail/u/0/#inbox",
    "docs": "https://docs.google.com/document/u/0/",
    "calendar": "https://calendar.google.com/calendar/u/0/r",
    "drive": "https://drive.google.com/drive/my-drive",
    "slides": "https://docs.google.com/presentation/u/0/",
    "trello": "https://trello.com/",
    "slack": "https://app.slack.com/client",
    "canva": "https://www.canva.com/",
    "figma": "https://www.figma.com/files/recent",
    "whatsapp": "https://web.whatsapp.com/",
    "linkedin": "https://www.linkedin.com/feed/",
    "github": "https://github.com/",
    "x": "https://x.com/home",
    "instagram": "https://www.instagram.com/",
    "notion": "https://www.notion.so/",
    "telegram": "https://web.telegram.org/",
    "discord": "https://discord.com/app",
}

_ALLOWED_APP_HOSTS = (
    "google.com",
    "gmail.com",
    "trello.com",
    "atlassian.com",
    "slack.com",
    "canva.com",
    "figma.com",
    "whatsapp.com",
    "linkedin.com",
    "github.com",
    "x.com",
    "twitter.com",
    "instagram.com",
    "notion.so",
    "telegram.org",
    "discord.com",
)

_APP_HISTORY_PATTERNS = {
    "gmail": (
        ["%mail.google.com/mail/%"],
        re.compile(r"\s*-\s*(?:[^@\s]+@[^@\s]+\s*-\s*)?Gmail.*$", re.I),
        (
            "Gmail",
            "Inbox",
            "Spam",
            "Trash",
            "Bin",
            "Sent Mail",
            "Drafts",
            "Starred",
            "Sign in - Google Accounts",
            "Google Accounts",
            "Gmail: Secure, AI-Powered Email for Everyone | Google Workspace",
        ),
    ),
    "docs": (
        ["%docs.google.com/document/%"],
        re.compile(r"\s*-\s*Google Docs.*$", re.I),
        ("Google Docs", "Sign in - Google Accounts"),
    ),
    "calendar": (
        ["%calendar.google.com/calendar/%"],
        re.compile(r"\s*-\s*Google Calendar.*$", re.I),
        ("Google Calendar", "Sign in - Google Accounts"),
    ),
    "drive": (
        ["%drive.google.com/drive/%", "%drive.google.com/file/%"],
        re.compile(r"\s*-\s*Google Drive.*$", re.I),
        ("Google Drive", "My Drive", "Home", "Bin", "Trash", "Recent", "Starred", "Shared with me", "Sign in - Google Accounts"),
    ),
    "slides": (
        ["%docs.google.com/presentation/%"],
        re.compile(r"\s*-\s*Google Slides.*$", re.I),
        ("Google Slides", "Sign in - Google Accounts"),
    ),
    "trello": (
        ["%trello.com/b/%", "%trello.com/c/%", "%trello.com/w/%"],
        re.compile(r"\s*\|\s*Trello.*$", re.I),
        ("Boards", "Trello", "Log in to continue - Log in with Atlassian account"),
    ),
    "slack": (
        ["%app.slack.com/client/%", "%slack.com/archives/%"],
        re.compile(r"\s*\|\s*Slack.*$", re.I),
        ("Slack", "Sign in to Slack"),
    ),
    "canva": (
        ["%canva.com/design/%", "%canva.com/folder/%", "%canva.com/projects%"],
        re.compile(r"\s*-\s*Canva.*$", re.I),
        ("Canva", "Home", "Projects", "Log in"),
    ),
    "figma": (
        ["%figma.com/file/%", "%figma.com/design/%", "%figma.com/board/%", "%figma.com/files/%"],
        re.compile(r"\s*[–-]\s*Figma.*$", re.I),
        ("Figma", "Log in", "Recent"),
    ),
    "github": (
        ["%github.com/%/%", "%github.com/notifications%", "%github.com/pulls%", "%github.com/issues%"],
        re.compile(r"\s*[·•-]\s*GitHub.*$", re.I),
        ("GitHub", "Sign in to GitHub", "GitHub · Build and ship software on a single, collaborative platform"),
    ),
    "notion": (
        ["%notion.so/%"],
        re.compile(r"\s*[–|-]\s*Notion.*$", re.I),
        ("Notion", "Log in", "Notion – The all-in-one workspace for your notes, tasks, wikis, and databases."),
    ),
    "linkedin": (
        ["%linkedin.com/feed/%", "%linkedin.com/in/%", "%linkedin.com/messaging/%", "%linkedin.com/jobs/%"],
        re.compile(r"\s*\|\s*LinkedIn.*$", re.I),
        ("LinkedIn", "Feed", "LinkedIn Login, Sign in"),
    ),
    "whatsapp": (
        ["%web.whatsapp.com/%"],
        re.compile(r"^\(\d+\)\s*", re.I),
        ("WhatsApp Web",),
    ),
    "discord": (
        ["%discord.com/channels/%", "%discord.com/app%"],
        re.compile(r"\s*\|\s*Discord.*$", re.I),
        ("Discord", "Discord | Your Place to Talk and Hang Out"),
    ),
    "x": (
        ["%x.com/home%", "%x.com/notifications%", "%x.com/messages%", "%twitter.com/home%"],
        re.compile(r"\s*/\s*X\s*$", re.I),
        ("X", "Log in to X", "Explore"),
    ),
    "instagram": (
        ["%instagram.com/direct/%", "%instagram.com/explore/%"],
        re.compile(r"\s*[•|-]\s*Instagram.*$", re.I),
        ("Instagram", "Login • Instagram"),
    ),
    "telegram": (
        ["%web.telegram.org/%"],
        re.compile(r"\s*-\s*Telegram.*$", re.I),
        ("Telegram Web",),
    ),
}

_COOKIE_DOMAINS = {
    "gmail": ("%google.com", ("SID", "SAPISID", "__Secure-1PSID", "LSID")),
    "docs": ("%google.com", ("SID", "SAPISID", "__Secure-1PSID")),
    "calendar": ("%google.com", ("SID", "SAPISID", "__Secure-1PSID")),
    "drive": ("%google.com", ("SID", "SAPISID", "__Secure-1PSID")),
    "slides": ("%google.com", ("SID", "SAPISID", "__Secure-1PSID")),
    "trello": ("%trello.com", ("token", "loggedIn", "dsc", "cloud.session.token")),
    "slack": ("%slack.com", ("d", "lc", "b")),
    "canva": ("%canva.com", ("CAU", "CAS", "cf_clearance")),
    "figma": ("%figma.com", ("__Host-figma.authn", "figma.session", "ajs_user_id")),
    "github": ("%github.com", ("user_session", "__Host-user_session_same_site")),
    "notion": ("%notion.so", ("token_v2", "notion_user_id")),
    "linkedin": ("%linkedin.com", ("li_at", "liap")),
    "whatsapp": ("%whatsapp.com", ("wa_ul", "wa_web_lang_pref")),
    "discord": ("%discord.com", ("__dcfduid", "__sdcfduid")),
    "x": ("%x.com", ("auth_token", "twid")),
    "instagram": ("%instagram.com", ("sessionid", "ds_user_id")),
    "telegram": ("%telegram.org", ("stel_ssid", "stel_token")),
}

TOKEN_HINTS = {
    "github": {"label": "Personal Access Token (classic or fine-grained)", "placeholder": "ghp_... or github_pat_...", "help": "GitHub Settings → Developer settings → Personal access tokens"},
    "notion": {"label": "Notion Internal Integration Secret", "placeholder": "ntn_... or secret_...", "help": "notion.so/profile/integrations → Create integration → Copy secret"},
    "slack": {"label": "Slack User or Bot OAuth Token", "placeholder": "xoxp-... or xoxb-...", "help": "api.slack.com/apps → OAuth & Permissions → Copy token"},
    "figma": {"label": "Figma Personal Access Token", "placeholder": "figd_...", "help": "Figma Settings → Security → Personal access tokens"},
    "discord": {"label": "Discord Bot Token", "placeholder": "MTk... (Bot token)", "help": "discord.com/developers/applications → Bot → Copy Token"},
    "telegram": {"label": "Telegram Bot Token (@BotFather)", "placeholder": "123456789:ABCdefGHIjklMNO...", "help": "Message @BotFather on Telegram → /newbot → Copy HTTP API token"},
    "trello": {"label": "Trello API Key + Token", "placeholder": "Paste API token", "extra_label": "Trello API Key", "extra_placeholder": "32-char Trello API Key", "help": "trello.com/power-ups/admin → API Key & Token"},
    "canva": {"label": "Canva Access Token", "placeholder": "Paste Canva OAuth access token", "help": "canva.com/developers → Your integration"},
    "gmail": {"label": "Google OAuth Desktop Client JSON (optional PKCE)", "placeholder": "{\"installed\":{\"client_id\":\"...\",\"client_secret\":\"...\"}}", "multiline": True, "help": "Google Cloud Console → Credentials → OAuth 2.0 Client (Desktop app) JSON"},
    "docs": {"label": "Google OAuth Desktop Client JSON (optional PKCE)", "placeholder": "{\"installed\":{\"client_id\":\"...\",\"client_secret\":\"...\"}}", "multiline": True, "help": "Shares one Google Workspace OAuth PKCE login across Gmail, Docs, Drive, Calendar & Slides"},
    "calendar": {"label": "Google OAuth Desktop Client JSON (optional PKCE)", "placeholder": "{\"installed\":{\"client_id\":\"...\",\"client_secret\":\"...\"}}", "multiline": True, "help": "Shares one Google Workspace OAuth PKCE login across Gmail, Docs, Drive, Calendar & Slides"},
    "drive": {"label": "Google OAuth Desktop Client JSON (optional PKCE)", "placeholder": "{\"installed\":{\"client_id\":\"...\",\"client_secret\":\"...\"}}", "multiline": True, "help": "Shares one Google Workspace OAuth PKCE login across Gmail, Docs, Drive, Calendar & Slides"},
    "slides": {"label": "Google OAuth Desktop Client JSON (optional PKCE)", "placeholder": "{\"installed\":{\"client_id\":\"...\",\"client_secret\":\"...\"}}", "multiline": True, "help": "Shares one Google Workspace OAuth PKCE login across Gmail, Docs, Drive, Calendar & Slides"},
}


def _api_token_file(name: str) -> Path:
    return DATA / f"{name}_api_token.dpapi"


def load_direct_token(name: str) -> dict | None:
    data = _load(_api_token_file(name))
    return data if isinstance(data, dict) and data.get("token") else None


def save_direct_token(name: str, payload: dict) -> dict:
    """Verify and DPAPI-encrypt an API token / Bot token / Google OAuth client JSON for a connected app."""
    if name not in INSTALLABLE:
        raise ValueError("Unknown app")
    payload = payload or {}
    if name in GOOGLE_APPS:
        raw_json = str(payload.get("token") or payload.get("client_json") or "").strip()
        if not raw_json:
            raise ValueError("Paste your Google Cloud OAuth Desktop Client JSON")
        google_connect.save_client({"client_json": raw_json})
        _set_installed(name, True)
        res = google_connect.start_signin(open_browser=not bool(payload.get("in_app")))
        return {"ok": True, "app": name, "mode": "oauth_pkce", "auth_url": res["url"], "account": "Complete Google consent"}
    tok = str(payload.get("token") or "").strip()
    extra = str(payload.get("api_key") or payload.get("client_id") or "").strip()
    if not tok or len(tok) < 8:
        raise ValueError(f"Paste a valid {name.title()} API token")
    account = ""
    items_preview = []
    try:
        if name == "github":
            me = _get("https://api.github.com/user", {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"})
            account = f"@{me.get('login', 'github')}" + (f" ({me.get('name')})" if me.get("name") else "")
            repos = _get("https://api.github.com/user/repos?sort=updated&per_page=8", {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"})
            items_preview = [r.get("full_name") or r.get("name") for r in (repos if isinstance(repos, list) else []) if r.get("name")][:8]
        elif name == "notion":
            headers = {"Authorization": f"Bearer {tok}", "Notion-Version": "2022-06-28", "Content-Type": "application/json"}
            me = _get("https://api.notion.com/v1/users/me", headers)
            account = me.get("name") or "Notion Workspace"
            req = urllib.request.Request("https://api.notion.com/v1/search", data=json.dumps({"page_size": 8}).encode(), headers={"User-Agent": "Atlas", **headers})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                sr = json.loads(r.read())
            for obj in (sr.get("results") or [])[:8]:
                props = obj.get("properties") or {}
                title_txt = ""
                for pv in props.values():
                    if isinstance(pv, dict) and pv.get("type") == "title":
                        title_txt = "".join(t.get("plain_text", "") for t in (pv.get("title") or []))
                        break
                if not title_txt and isinstance(obj.get("title"), list):
                    title_txt = "".join(t.get("plain_text", "") for t in obj["title"])
                if title_txt:
                    items_preview.append(title_txt[:120])
        elif name == "slack":
            res = _slack({"access_token": tok})
            account = res.get("account", "Slack")
            items_preview = res.get("items", [])[:8]
        elif name == "figma":
            try:
                me = _get("https://api.figma.com/v1/me", {"X-Figma-Token": tok})
            except Exception:
                me = _get("https://api.figma.com/v1/me", {"Authorization": f"Bearer {tok}"})
            account = f"{me.get('handle', 'Figma')}" + (f" ({me.get('email')})" if me.get("email") else "")
        elif name == "discord":
            hdr = tok if tok.lower().startswith(("bot ", "bearer ")) else f"Bot {tok}"
            me = _get("https://discord.com/api/v10/users/@me", {"Authorization": hdr})
            account = f"@{me.get('username', 'discord')}"
        elif name == "telegram":
            clean_t = tok[3:] if tok.lower().startswith("bot") and ":" in tok else tok
            res = _get(f"https://api.telegram.org/bot{clean_t}/getMe")
            if not res.get("ok"):
                raise ValueError("Invalid Telegram Bot token")
            u = res.get("result") or {}
            account = f"@{u.get('username') or u.get('first_name') or 'telegram_bot'}"
            tok = clean_t
        elif name == "trello":
            if not extra:
                raise ValueError("Enter both your Trello API Key and Token")
            q = urllib.parse.urlencode({"key": extra, "token": tok})
            me = _get("https://api.trello.com/1/members/me?" + q)
            account = f"@{me.get('username', 'trello')}"
            boards = _get("https://api.trello.com/1/members/me/boards?filter=open&fields=name&" + q)
            items_preview = [b.get("name", "Untitled") for b in (boards if isinstance(boards, list) else [])[:8]]
            secret_store.save(_files("trello")[0], json.dumps({"client_id": extra, "client_secret": ""}))
            secret_store.save(_files("trello")[1], json.dumps({"access_token": tok}))
        elif name == "canva":
            res = _canva({"access_token": tok})
            account = res.get("account", "Canva")
            items_preview = res.get("items", [])[:8]
        else:
            account = f"{name.title()} API Token"
    except urllib.error.HTTPError as exc:
        raise ValueError(f"{name.title()} rejected that token (HTTP {exc.code}). Check permissions and try again.")
    except urllib.error.URLError as exc:
        raise ValueError(f"Could not reach {name.title()} to verify token: {exc.reason}")
    _set_installed(name, True)
    DATA.mkdir(parents=True, exist_ok=True)
    rec = {"token": tok, "api_key": extra, "account": account, "items": items_preview, "verified_at": round(time.time(), 2)}
    secret_store.save(_api_token_file(name), json.dumps(rec))
    return {"ok": True, "app": name, "connected": True, "account": account, "items": items_preview, "source": "api_token"}


def start_auth_flow(name: str, payload: dict | None = None) -> dict:
    """Return the exact Authentication Login / OAuth2 PKCE URL for an app (never its generic homepage)."""
    if name not in INSTALLABLE:
        raise ValueError("Unknown app")
    _set_installed(name, True)
    in_app = bool((payload or {}).get("in_app"))
    mode = "signin_login"
    auth_url = SIGNIN_PAGES.get(name) or APP_HOME_URLS.get(name, "")
    if name in GOOGLE_APPS:
        if google_connect.status().get("configured"):
            res = google_connect.start_signin(open_browser=not in_app)
            auth_url = res["url"]
            mode = "oauth_pkce"
        else:
            dest = APP_HOME_URLS.get(name, "https://mail.google.com/mail/")
            auth_url = "https://accounts.google.com/AccountChooser?continue=" + urllib.parse.quote(dest, safe="")
    elif name in PROVIDERS and _load(_files(name)[0]):
        res = start_signin(name, open_browser=not in_app)
        auth_url = res["url"]
        mode = "oauth_pkce"
    return {
        "ok": True,
        "app": name,
        "mode": mode,
        "auth_url": auth_url,
        "signin_url": SIGNIN_PAGES.get(name, auth_url),
        "supports_token": name in TOKEN_HINTS,
        "token_hint": TOKEN_HINTS.get(name),
    }


def validate_app_url(url):
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("Missing URL")
    parsed = urllib.parse.urlsplit(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not any(host == h or host.endswith("." + h) for h in _ALLOWED_APP_HOSTS):
        raise ValueError("URL must be an https link for a supported connected app")
    return raw


def _chrome_profiles():
    preferred = []
    appdata = Path(os.environ.get("APPDATA", ""))
    atlas_dash = appdata / "Atlas Dashboard"
    for electron_prof in (
        atlas_dash,
        atlas_dash / "Partitions" / "bot-atlas",
        atlas_dash / "Partitions" / "atlas-browser",
        DATA / "atlas-browser-profile" / "Default",
    ):
        if electron_prof.exists() and electron_prof not in preferred:
            preferred.append(electron_prof)
    parts_dir = atlas_dash / "Partitions"
    if parts_dir.is_dir():
        try:
            for part in sorted(parts_dir.iterdir()):
                if part.is_dir() and (part.name.startswith("bot-") or part.name.startswith("app-")) and part not in preferred:
                    preferred.append(part)
        except OSError:
            pass

    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"
    if base.exists():
        local_state = base / "Local State"
        if local_state.exists():
            try:
                state = json.loads(local_state.read_text(encoding="utf-8", errors="ignore"))
                last_used = (state.get("profile") or {}).get("last_used")
                if last_used and (base / last_used).exists() and (base / last_used) not in preferred:
                    preferred.append(base / last_used)
            except Exception:
                pass
        for candidate in sorted(base.iterdir()):
            if candidate.is_dir() and (candidate.name == "Default" or candidate.name.startswith("Profile ")):
                if candidate not in preferred and (candidate / "History").exists():
                    preferred.append(candidate)
    return preferred


_BROWSER_SESSIONS_FILE = DATA / "browser-app-sessions.json"


def _load_browser_sessions() -> dict:
    if not _BROWSER_SESSIONS_FILE.exists():
        return {}
    try:
        d = json.loads(_BROWSER_SESSIONS_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_browser_sessions(data: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = _BROWSER_SESSIONS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(_BROWSER_SESSIONS_FILE)


def clear_browser_session(name: str) -> None:
    with LOCK:
        sessions = _load_browser_sessions()
        if name in sessions:
            sessions.pop(name, None)
            _save_browser_sessions(sessions)


def sync_browser_sessions(payload: dict) -> dict:
    """Record live authenticated session state reported by Electron cookie jars / Auth Windows."""
    apps_in = (payload or {}).get("sessions")
    if not isinstance(apps_in, dict):
        return {"ok": False, "updated": 0}
    updated = 0
    with LOCK:
        cur = _load_browser_sessions()
        inst = set(installed())
        for app_name, info in apps_in.items():
            if app_name not in INSTALLABLE or not isinstance(info, dict):
                continue
            if info.get("connected"):
                acct = str(info.get("account") or "").strip()[:120]
                prof = str(info.get("profile") or "Atlas Auth Window").strip()[:80]
                items_list = [str(x)[:120] for x in (info.get("items") or []) if x][:8]
                cur[app_name] = {
                    "connected": True,
                    "account": acct or f"{app_name.title()} Session",
                    "profile": prof,
                    "items": items_list,
                    "updated_at": round(time.time(), 2),
                }
                if app_name not in inst:
                    _set_installed(app_name, True)
                    inst.add(app_name)
                updated += 1
        _save_browser_sessions(cur)
    return {"ok": True, "updated": updated}


def _local_gh_prefs() -> tuple[str, list[str]]:
    try:
        sf = DATA / "settings.json"
        if sf.is_file():
            cfg = json.loads(sf.read_text(encoding="utf-8"))
            pref = str(cfg.get("github_preferred_user") or "").strip()
            excl = [str(x).lower().strip() for x in (cfg.get("github_exclude_prefixes") or []) if str(x).strip()]
            return pref, excl
    except Exception:
        pass
    return "", []


def sync_github_cli(preferred_user: str = "") -> dict:
    """Connect GitHub seamlessly using an authenticated local GitHub CLI (`gh`) account."""
    import shutil as _shutil
    import subprocess as _sp
    gh = _shutil.which("gh")
    if not gh:
        raise ValueError("GitHub CLI (gh) is not installed on this PC — sign in via Auth Window or paste a Personal Access Token.")
    cfg_pref, excl_prefixes = _local_gh_prefs()
    preferred_user = (preferred_user or cfg_pref).strip()
    candidates = [preferred_user, ""] if preferred_user else [""]
    tok = ""
    for user in candidates:
        cmd = [gh, "auth", "token"] + (["--user", user] if user else [])
        res = _sp.run(cmd, capture_output=True, text=True, timeout=8, creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))
        cand = (res.stdout or "").strip()
        if res.returncode == 0 and len(cand) >= 12:
            if not user and excl_prefixes:
                try:
                    me_chk = _get("https://api.github.com/user", {"Authorization": f"Bearer {cand}", "Accept": "application/vnd.github+json"})
                    login_lc = str(me_chk.get("login") or "").lower()
                    if any(login_lc.startswith(px) for px in excl_prefixes):
                        continue
                except Exception:
                    pass
            tok = cand
            break
    if not tok:
        raise ValueError("No authenticated GitHub CLI token found. Sign in via Auth Window or paste a token.")
    return save_direct_token("github", {"token": tok})


def _copy_file_win32_shared(src: Path, dst: Path) -> bool:
    """Copy a SQLite file on Windows using FILE_SHARE_READ|WRITE|DELETE so open browser DBs can still be read."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        INVALID = wintypes.HANDLE(-1).value
        h = k32.CreateFileW(str(src), 0x80000000, 0x07, None, 3, 0x08000000, None)
        if h == INVALID or h == -1 or h == 0:
            return False
        try:
            buf = ctypes.create_string_buffer(262144)
            read = wintypes.DWORD(0)
            with open(dst, "wb") as out_f:
                while k32.ReadFile(h, buf, 262144, ctypes.byref(read), None) and read.value > 0:
                    out_f.write(buf.raw[: read.value])
            return dst.is_file() and dst.stat().st_size > 0
        finally:
            k32.CloseHandle(h)
    except Exception:
        return False


def _query_sqlite_copy(db_path, sql, params=()):
    if not db_path.exists():
        return []
    tmp_fd, tmp_name = tempfile.mkstemp(prefix="atlas-chrome-", suffix=".sqlite")
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    try:
        try:
            shutil.copy2(db_path, tmp_path)
        except OSError:
            if not _copy_file_win32_shared(db_path, tmp_path):
                return []
        conn = sqlite3.connect(str(tmp_path), timeout=3.0)
        try:
            cur = conn.execute(sql, params)
            return cur.fetchall()
        finally:
            conn.close()
    except Exception:
        return []
    finally:
        tmp_path.unlink(missing_ok=True)


def _has_chrome_cookie(app_name):
    spec = _COOKIE_DOMAINS.get(app_name)
    if not spec:
        return False, ""
    host_like, cookie_names = spec
    placeholders = ",".join("?" for _ in cookie_names)
    sql = f"SELECT COUNT(1) FROM cookies WHERE host_key LIKE ? AND name IN ({placeholders}) LIMIT 1"
    for prof in _chrome_profiles()[:12]:
        for rel in (Path("Network") / "Cookies", Path("Cookies")):
            rows = _query_sqlite_copy(prof / rel, sql, (host_like, *cookie_names))
            if rows and rows[0][0] > 0:
                label = "Atlas Auth Session" if "Atlas Dashboard" in str(prof) else prof.name
                return True, label
    return False, ""


def _fmt_webkit_time(webkit_us):
    try:
        val = int(webkit_us or 0)
        if val <= 0:
            return ""
        unix_ts = (val / 1_000_000.0) - 11644473600.0
        if unix_ts <= 0:
            return ""
        diff = max(0.0, time.time() - unix_ts)
        if diff < 3600:
            return f"{max(1, int(diff // 60))}m ago"
        if diff < 86400:
            return f"{int(diff // 3600)}h ago"
        if diff < 86400 * 30:
            return f"{int(diff // 86400)}d ago"
        return time.strftime("%b %d", time.localtime(unix_ts))
    except Exception:
        return ""


def chrome_app_items(name, limit=8):
    if name not in INSTALLABLE:
        raise ValueError("Unknown app")
    patterns, strip_re, ignore_titles = _APP_HISTORY_PATTERNS.get(name, ([], None, ()))
    ignore_lower = {t.lower() for t in ignore_titles}
    found = []
    entries = []
    account = ""
    active_profile = ""
    email_re = re.compile(r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")
    for prof in _chrome_profiles()[:5]:
        hist = prof / "History"
        if not hist.exists() or not patterns:
            continue
        where = " OR ".join("url LIKE ?" for _ in patterns)
        sql = f"SELECT title, url, last_visit_time FROM urls WHERE ({where}) AND title != '' ORDER BY last_visit_time DESC LIMIT 50"
        rows = _query_sqlite_copy(hist, sql, tuple(patterns))
        for raw_title, url, last_visit in rows:
            title = str(raw_title or "").strip()
            if not title:
                continue
            if not account:
                m = email_re.search(title)
                if m:
                    account = m.group(1)
            cleaned = strip_re.sub("", title).strip(" -|–•") if strip_re else title
            if not cleaned or cleaned.lower() in ignore_lower:
                continue
            if cleaned.lower().startswith(("sign in", "log in", "redirecting", "loading", "gmail: secure")):
                continue
            if cleaned not in found:
                if not active_profile:
                    active_profile = "Atlas In-App" if "Atlas Dashboard" in str(prof) else prof.name
                found.append(cleaned)
                when_lbl = _fmt_webkit_time(last_visit)
                sub_parts = [p for p in (account, when_lbl) if p]
                entries.append({
                    "title": cleaned,
                    "url": str(url or APP_HOME_URLS.get(name, "")),
                    "sub": " · ".join(sub_parts) if sub_parts else name.title(),
                    "app": name,
                })
                if len(found) >= limit:
                    break
        if len(found) >= limit:
            break
    direct_tok = load_direct_token(name)
    live_sess = _load_browser_sessions().get(name)
    has_cookie, cookie_prof = _has_chrome_cookie(name)
    if direct_tok:
        account = direct_tok.get("account") or account or f"{name.title()} API"
        active_profile = "Verified API Token"
        for it in (direct_tok.get("items") or []):
            if it and it not in found and len(found) < limit:
                found.append(it)
                entries.append({
                    "title": str(it),
                    "url": f"https://github.com/{it}" if (name == "github" and "/" in str(it)) else APP_HOME_URLS.get(name, ""),
                    "sub": f"API · {account}",
                    "app": name,
                })
    elif isinstance(live_sess, dict) and live_sess.get("connected"):
        account = live_sess.get("account") or account or f"{name.title()} Session"
        active_profile = live_sess.get("profile") or "Atlas Auth Session"
        for it in (live_sess.get("items") or []):
            if it and it not in found and len(found) < limit:
                found.append(it)
                entries.append({
                    "title": str(it),
                    "url": APP_HOME_URLS.get(name, ""),
                    "sub": f"Session · {account}",
                    "app": name,
                })
    elif not active_profile and cookie_prof:
        active_profile = cookie_prof
    connected = bool(direct_tok or (isinstance(live_sess, dict) and live_sess.get("connected")) or has_cookie or found)
    home_url = APP_HOME_URLS.get(name, SIGNIN_PAGES.get(name, ""))
    if connected and not entries and home_url:
        entries.append({
            "title": f"Open {name.title()} workspace",
            "url": home_url,
            "sub": account or (f"Connected ({active_profile})" if active_profile else "Connected session"),
            "app": name,
        })
    return {
        "account": account or ("Session active" if connected else ""),
        "profile": active_profile or ("Default" if connected else ""),
        "items": found,
        "entries": entries,
        "home_url": home_url,
        "signin_url": SIGNIN_PAGES.get(name, home_url),
        "connected": connected,
        "source": "api_token" if direct_tok else "chrome_session",
    }


def chrome_session_summary():
    summary = {}
    for name in INSTALLABLE:
        try:
            info = chrome_app_items(name, limit=6)
            summary[name] = {
                "connected": bool(info.get("connected")),
                "account": info.get("account", ""),
                "profile": info.get("profile", ""),
                "home_url": info.get("home_url", APP_HOME_URLS.get(name, "")),
                "signin_url": info.get("signin_url", SIGNIN_PAGES.get(name, "")),
                "items": info.get("items", []),
                "entries": info.get("entries", []),
                "count": len(info.get("items", [])),
            }
        except Exception:
            summary[name] = {
                "connected": False,
                "account": "",
                "profile": "",
                "home_url": APP_HOME_URLS.get(name, ""),
                "signin_url": SIGNIN_PAGES.get(name, ""),
                "items": [],
                "entries": [],
                "count": 0,
            }
    return summary


def find_connected_item(query_text):
    q = str(query_text or "").strip().lower()
    if not q or len(q) < 2:
        return None
    best = None
    best_score = 0
    q_words = [w for w in re.split(r"\W+", q) if len(w) >= 2]
    for app_name in INSTALLABLE:
        try:
            info = chrome_app_items(app_name, limit=15)
            for entry in info.get("entries", []):
                title = str(entry.get("title") or "")
                tl = title.lower()
                if q == tl:
                    return entry
                score = 0
                if q in tl or tl in q:
                    score += 10
                if q_words:
                    hits = sum(1 for w in q_words if w in tl)
                    if hits:
                        score += int(8 * (hits / len(q_words)))
                if score > best_score:
                    best_score = score
                    best = entry
        except Exception:
            continue
    return best if best_score >= 6 else None


def items(name):
    if name not in INSTALLABLE:
        raise ValueError("Unknown app")
    if name in GOOGLE_APPS:
        browser_info = chrome_app_items(name)
        try:
            if name == "gmail":
                res = google_connect.gmail_recent()
                raw_items = res.get("subjects", [])
            elif name == "calendar":
                res = google_connect.calendar_upcoming()
                raw_items = res.get("events", [])
            elif name == "docs":
                res = google_connect.drive_recent(google_connect.DOCS)
                raw_items = res.get("files", [])
            elif name == "slides":
                res = google_connect.drive_recent(google_connect.SLIDES)
                raw_items = res.get("files", [])
            else:
                res = google_connect.drive_recent()
                raw_items = res.get("files", [])
            entries = browser_info.get("entries") or [
                {"title": str(x), "url": APP_HOME_URLS.get(name, ""), "sub": "Google OAuth", "app": name}
                for x in raw_items
            ]
            return {
                "account": res.get("account") or browser_info.get("account") or "Google OAuth",
                "items": raw_items,
                "entries": entries,
                "home_url": APP_HOME_URLS.get(name, ""),
                "source": res.get("source", "oauth"),
            }
        except Exception:
            return browser_info
    if name in WEB_APPS:
        return chrome_app_items(name)
    _provider(name)
    if not _load(_files(name)[1]):
        browser_data = chrome_app_items(name)
        if browser_data.get("items") or browser_data.get("connected"):
            return browser_data
    try:
        return READERS[name](_token(name))
    except urllib.error.HTTPError as exc:
        raise ValueError(f"{name.title()} refused the request (HTTP {exc.code}). Sign in again.")
    except urllib.error.URLError as exc:
        raise ValueError(f"Cannot reach {name.title()}: {exc.reason}")


def _split(path):
    """'/api/oauth/<app>/<action...>' -> (app, action)."""
    parts = path.split("/", 4)
    if len(parts) < 5 or parts[1:3] != ["api", "oauth"]:
        raise ValueError("Not found")
    return parts[3], parts[4]


def handle_get(path, query):
    if path == "/api/oauth/status":
        out = status()
        out["browser"] = chrome_session_summary()
        out["token_hints"] = TOKEN_HINTS
        out["signin_pages"] = SIGNIN_PAGES
        out["google"] = google_connect.status()
        return out
    name, action = _split(path)
    if action == "callback":
        return handle_callback(name, query)
    if action == "items":
        return items(name)
    raise ValueError("Not found")


POSTS = {"client": save_client, "client/clear": lambda n, _: clear_client(n), "signin": lambda n, _: start_signin(n),
         "disconnect": lambda n, _: disconnect(n)}


def _open(name):
    if name not in INSTALLABLE:
        raise ValueError("Unknown app")
    if name not in installed():
        _set_installed(name, True)
    return status()


ANY_APP = {"install": install, "uninstall": uninstall, "open": _open}  # Google apps too


def signin_page(path):
    """'/api/oauth/<app>/install' or '/open' -> that app's sign-in or home page, else None."""
    name, action = _split(path)
    if action == "install":
        return SIGNIN_PAGES.get(name)
    if action == "open":
        return APP_HOME_URLS.get(name, SIGNIN_PAGES.get(name))
    return None


def handle_post(path, payload):
    if path == "/api/oauth/session-sync":
        return sync_browser_sessions(payload or {})
    name, action = _split(path)
    if name == "github" and action == "gh-sync":
        pref = str((payload or {}).get("preferred_user") or "").strip()
        return sync_github_cli(preferred_user=pref)
    if action == "open-url":
        if name not in INSTALLABLE:
            raise ValueError("Unknown app")
        url = validate_app_url((payload or {}).get("url"))
        return {"ok": True, "app": name, "url": url}
    if action == "auth-start":
        return start_auth_flow(name, payload)
    if action == "token":
        return save_direct_token(name, payload)
    if action == "token/clear":
        if name not in INSTALLABLE:
            raise ValueError("Unknown app")
        _api_token_file(name).unlink(missing_ok=True)
        return {"ok": True, "app": name}
    if action in ANY_APP:
        return ANY_APP[action](name)
    _provider(name)
    if action not in POSTS:
        raise ValueError("Not found")
    return POSTS[action](name, payload)


# ---------- Multi-account Connected Apps (WhatsApp, LinkedIn, Gmail, GitHub, etc.) ----------
APP_CATALOG = [
    {"id": "whatsapp", "title": "WhatsApp", "sub": "Chats & calls", "url": "https://web.whatsapp.com/"},
    {"id": "linkedin", "title": "LinkedIn", "sub": "Network & jobs", "url": "https://www.linkedin.com/feed/"},
    {"id": "gmail", "title": "Gmail", "sub": "Mail", "url": "https://mail.google.com/"},
    {"id": "calendar", "title": "Google Calendar", "sub": "Schedule", "url": "https://calendar.google.com/"},
    {"id": "drive", "title": "Google Drive", "sub": "Cloud files", "url": "https://drive.google.com/"},
    {"id": "docs", "title": "Google Docs", "sub": "Documents", "url": "https://docs.google.com/"},
    {"id": "github", "title": "GitHub", "sub": "Code & PRs", "url": "https://github.com/"},
    {"id": "x", "title": "X / Twitter", "sub": "Posts & DMs", "url": "https://x.com/"},
    {"id": "instagram", "title": "Instagram", "sub": "Social & DMs", "url": "https://www.instagram.com/"},
    {"id": "telegram", "title": "Telegram", "sub": "Messaging", "url": "https://web.telegram.org/"},
    {"id": "discord", "title": "Discord", "sub": "Servers & chat", "url": "https://discord.com/app"},
    {"id": "notion", "title": "Notion", "sub": "Workspace & notes", "url": "https://www.notion.so/"},
    {"id": "slack", "title": "Slack", "sub": "Team chat", "url": "https://app.slack.com/client"},
    {"id": "trello", "title": "Trello", "sub": "Boards", "url": "https://trello.com/"},
    {"id": "canva", "title": "Canva", "sub": "Designs", "url": "https://www.canva.com/"},
    {"id": "figma", "title": "Figma", "sub": "Design files", "url": "https://www.figma.com/"},
]
APP_BY_ID = {a["id"]: a for a in APP_CATALOG}
_ACCOUNTS_FILE = DATA / "app-accounts.json"


def _load_app_accounts() -> list[dict]:
    if not _ACCOUNTS_FILE.exists():
        return []
    try:
        items = json.loads(_ACCOUNTS_FILE.read_text(encoding="utf-8"))
        return items if isinstance(items, list) else []
    except Exception:
        return []


def _save_app_accounts(items: list[dict]) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = _ACCOUNTS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(_ACCOUNTS_FILE)


def list_app_accounts() -> dict:
    with LOCK:
        accounts = _load_app_accounts()
    return {"apps": APP_CATALOG, "accounts": accounts}


def add_app_account(payload: dict) -> dict:
    app_id = str((payload or {}).get("app_id") or "").strip().lower()
    if app_id not in APP_BY_ID:
        raise ValueError("Unknown app")
    label = str((payload or {}).get("label") or "").strip()[:60]
    hint = str((payload or {}).get("account_hint") or "").strip()[:120]
    with LOCK:
        items = _load_app_accounts()
        existing_for_app = [a for a in items if a.get("app_id") == app_id]
        if not label:
            label = f"Account {len(existing_for_app) + 1}"
        acct_id = secrets.token_hex(4)
        rec = {
            "id": acct_id,
            "app_id": app_id,
            "label": label,
            "account_hint": hint,
            "partition": f"persist:app-{app_id}-{acct_id}",
            "url": APP_BY_ID[app_id]["url"],
            "signin_url": SIGNIN_PAGES.get(app_id, APP_BY_ID[app_id]["url"]),
            "created_at": round(time.time(), 2),
        }
        items.append(rec)
        _save_app_accounts(items)
    return {"ok": True, "account": rec, "apps": APP_CATALOG, "accounts": items}


def delete_app_account(account_id: str) -> dict:
    aid = str(account_id or "").strip()
    with LOCK:
        items = [a for a in _load_app_accounts() if a.get("id") != aid]
        _save_app_accounts(items)
    return {"ok": True, "apps": APP_CATALOG, "accounts": items}



