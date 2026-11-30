import html
import os
import json
import base64
import hashlib
import time
import urllib.request
import urllib.parse
import threading
import webbrowser
from pathlib import Path
import secret_store

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CLIENT_FILE = DATA / "google_oauth-key.dpapi"
TOKEN_FILE = DATA / "google_token.dpapi"

SCOPES = "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/calendar.readonly https://www.googleapis.com/auth/drive.readonly"
OAUTH_STATE = {}
OAUTH_LOCK = threading.Lock()

def get_client_config():
    data = secret_store.load(CLIENT_FILE)
    if not data:
        return None
    try:
        j = json.loads(data)
        return j.get("installed", j.get("web", {}))
    except Exception:
        return None

def status():
    has_client = bool(get_client_config())
    has_token = bool(secret_store.load(TOKEN_FILE))
    return {"configured": has_client, "connected": has_token}

def save_client(payload):
    """Store the OAuth client JSON downloaded from Google Cloud (Desktop app type), DPAPI-encrypted."""
    raw = str(payload.get("client_json", "")).strip()
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise ValueError("Paste the whole client JSON file from Google Cloud")
    client = parsed.get("installed", parsed.get("web")) if isinstance(parsed, dict) else None
    if not isinstance(client, dict) or not client.get("client_id") or not client.get("client_secret"):
        raise ValueError("That JSON has no client_id/client_secret. Download it from Google Cloud > Credentials > OAuth client (Desktop app)")
    secret_store.save(CLIENT_FILE, json.dumps(parsed))
    return status()

def clear_client():
    CLIENT_FILE.unlink(missing_ok=True)
    TOKEN_FILE.unlink(missing_ok=True)
    return status()

def start_signin(*, open_browser=True):
    client = get_client_config()
    if not client:
        raise ValueError("Google OAuth client not configured in Settings")
    
    verifier = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b'=').decode('utf-8')
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('utf-8')).digest()).rstrip(b'=').decode('utf-8')
    state = base64.urlsafe_b64encode(os.urandom(16)).rstrip(b'=').decode('utf-8')
    
    with OAUTH_LOCK:
        OAUTH_STATE[state] = {"verifier": verifier, "expires": time.time() + 600}
    
    params = {
        "client_id": client.get("client_id", ""),
        "redirect_uri": "http://127.0.0.1:9120/api/google/callback",
        "response_type": "code",
        "scope": SCOPES,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "access_type": "offline",
        "prompt": "consent"
    }
    url = client.get("auth_uri", "https://accounts.google.com/o/oauth2/auth") + "?" + urllib.parse.urlencode(params)
    if open_browser:
        webbrowser.open(url, new=2)  # the Atlas window only loads 127.0.0.1, so sign in happens in the system browser
    return {"url": url}

def handle_callback(query):
    state = query.get("state", [""])[0]
    code = query.get("code", [""])[0]
    error = query.get("error", [""])[0]
    
    if error:
        return {"html": f"<html><body><h2>OAuth Error</h2><p>{html.escape(error)}</p></body></html>"}
    
    with OAUTH_LOCK:
        info = OAUTH_STATE.pop(state, None)
    
    if not info or time.time() > info["expires"]:
        return {"html": "<html><body><h2>Invalid or expired state</h2><p>Please try connecting again.</p></body></html>"}
    
    client = get_client_config()
    if not client:
        return {"html": "<html><body><h2>Client not configured</h2></body></html>"}
    
    data = urllib.parse.urlencode({
        "client_id": client.get("client_id", ""),
        "client_secret": client.get("client_secret", ""),
        "code": code,
        "code_verifier": info["verifier"],
        "redirect_uri": "http://127.0.0.1:9120/api/google/callback",
        "grant_type": "authorization_code"
    }).encode("utf-8")
    
    req = urllib.request.Request(client.get("token_uri", "https://oauth2.googleapis.com/token"), data=data)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            tokens = json.loads(response.read())
            tokens["expires_at"] = time.time() + tokens.get("expires_in", 3600)
            secret_store.save(TOKEN_FILE, json.dumps(tokens))
            return {"html": "<html><body><h2>Successfully connected to Google!</h2><p>You can close this tab and return to Atlas.</p><script>window.close();</script></body></html>"}
    except Exception as e:
        return {"html": f"<html><body><h2>Failed to exchange token</h2><p>{html.escape(str(e))}</p></body></html>"}

def disconnect():
    TOKEN_FILE.unlink(missing_ok=True)
    return {"ok": True}

def _get_access_token():
    tokens_raw = secret_store.load(TOKEN_FILE)
    if not tokens_raw:
        raise ValueError("Not connected to Google")
    tokens = json.loads(tokens_raw)
    
    if time.time() > tokens.get("expires_at", 0) - 60:
        if "refresh_token" not in tokens:
            raise ValueError("Token expired and no refresh token available")
        client = get_client_config()
        if not client:
            raise ValueError("Google OAuth client not configured in Settings")
        data = urllib.parse.urlencode({
            "client_id": client.get("client_id", ""),
            "client_secret": client.get("client_secret", ""),
            "refresh_token": tokens["refresh_token"],
            "grant_type": "refresh_token"
        }).encode("utf-8")
        req = urllib.request.Request(client.get("token_uri", "https://oauth2.googleapis.com/token"), data=data)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                new_tokens = json.loads(response.read())
                tokens["access_token"] = new_tokens["access_token"]
                tokens["expires_at"] = time.time() + new_tokens.get("expires_in", 3600)
                if "refresh_token" in new_tokens:
                    tokens["refresh_token"] = new_tokens["refresh_token"]
                secret_store.save(TOKEN_FILE, json.dumps(tokens))
        except Exception:
            raise ValueError("Failed to refresh token")
    
    return tokens["access_token"]

def _google_api_get(url):
    token = _get_access_token()
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.loads(response.read())

def gmail_recent():
    try:
        res = _google_api_get("https://gmail.googleapis.com/gmail/v1/users/me/messages?maxResults=5")
        if "messages" not in res:
            return {"subjects": []}
        subjects = []
        for msg in res["messages"]:
            m_res = _google_api_get(f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{urllib.parse.quote(str(msg['id']), safe='')}?format=metadata&metadataHeaders=Subject&metadataHeaders=From")
            headers = {h["name"].lower(): h["value"] for h in m_res.get("payload", {}).get("headers", [])}
            subjects.append(f"{headers.get('from', 'Unknown')}: {headers.get('subject', '(No Subject)')}")
        return {"subjects": subjects}
    except Exception as e:
        try:
            import oauth_apps
            fallback = oauth_apps.chrome_app_items("gmail", limit=6)
            if fallback.get("items"):
                return {"subjects": fallback["items"], "source": "chrome_session", "account": fallback.get("account", "")}
        except Exception:
            pass
        raise ValueError(f"Gmail error: {str(e)}")

def calendar_upcoming():
    try:
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        res = _google_api_get(f"https://www.googleapis.com/calendar/v3/calendars/primary/events?timeMin={now}&maxResults=5&singleEvents=true&orderBy=startTime")
        events = [e.get("summary", "Untitled") for e in res.get("items", [])]
        return {"events": events}
    except Exception as e:
        try:
            import oauth_apps
            fallback = oauth_apps.chrome_app_items("calendar", limit=6)
            if fallback.get("items"):
                return {"events": fallback["items"], "source": "chrome_session", "account": fallback.get("account", "")}
        except Exception:
            pass
        raise ValueError(f"Calendar error: {str(e)}")

DOCS = "application/vnd.google-apps.document"
SLIDES = "application/vnd.google-apps.presentation"

def drive_recent(mime=None):
    try:
        query = "&q=" + urllib.parse.quote(f"mimeType='{mime}' and trashed=false") if mime else ""
        res = _google_api_get("https://www.googleapis.com/drive/v3/files?pageSize=5&orderBy=modifiedTime%20desc&fields=files(name)" + query)
        files = [f.get("name", "Untitled") for f in res.get("files", [])]
        return {"files": files}
    except Exception as e:
        try:
            import oauth_apps
            app_key = "docs" if mime == DOCS else ("slides" if mime == SLIDES else "drive")
            fallback = oauth_apps.chrome_app_items(app_key, limit=6)
            if fallback.get("items"):
                return {"files": fallback["items"], "source": "chrome_session", "account": fallback.get("account", "")}
        except Exception:
            pass
        raise ValueError(f"Drive error: {str(e)}")

def handle_get(path, query):
    if path == "/api/google/status":
        return status()
    elif path == "/api/google/callback":
        return handle_callback(query)
    elif path == "/api/google/gmail":
        return gmail_recent()
    elif path == "/api/google/calendar":
        return calendar_upcoming()
    elif path == "/api/google/drive":
        return drive_recent()
    elif path == "/api/google/docs":
        return drive_recent(DOCS)
    elif path == "/api/google/slides":
        return drive_recent(SLIDES)
    raise ValueError("Not found")

def handle_post(path, payload):
    if path == "/api/google/signin":
        return start_signin()
    elif path == "/api/google/disconnect":
        return disconnect()
    elif path == "/api/google/client":
        return save_client(payload)
    elif path == "/api/google/client/clear":
        return clear_client()
    raise ValueError("Not found")
