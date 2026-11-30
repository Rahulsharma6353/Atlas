"""Device-code sign-in for Grok. Tokens stay in DPAPI and are never logged or returned."""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from secret_store import load as load_secret, save as save_secret

CLIENT_ID = "b1a00492-073a-47ea-816f-4c329264a828"
SCOPE = "openid profile email offline_access grok-cli:access api:access"
DEVICE_URL = "https://auth.x.ai/oauth2/device/code"
TOKEN_URL = "https://auth.x.ai/oauth2/token"
_LOCK = threading.Lock()
_TOKEN_LOCK = threading.Lock()
_STATE = {"pending": False, "url": "", "code": "", "message": "", "device_code": "", "interval": 5, "deadline": 0.0, "on_connected": None}


def _path(data_dir):
    return Path(data_dir) / "grok-oauth.dpapi"


def _public(data_dir):
    connected = _path(data_dir).is_file()
    with _LOCK:
        pending = bool(_STATE["pending"])
        return {"connected": connected, "pending": pending,
                "url": _STATE["url"] if pending else "",
                "code": _STATE["code"] if pending else "",
                "message": _STATE["message"]}


def status(data_dir):
    return _public(data_dir)


def parse_device(payload):
    if not isinstance(payload, dict):
        raise ValueError("bad")
    device = payload.get("device_code")
    user = payload.get("user_code")
    uri = payload.get("verification_uri_complete") or payload.get("verification_uri")
    if not all(isinstance(value, str) and value for value in (device, user, uri)):
        raise ValueError("bad")
    if not uri.startswith("https://") or len(user) > 32 or len(device) > 512 or len(uri) > 2048:
        raise ValueError("bad")
    try:
        interval = min(60, max(1, int(payload.get("interval", 5))))
    except (TypeError, ValueError):
        interval = 5
    try:
        expires = min(86400, max(30, int(payload.get("expires_in", 600))))
    except (TypeError, ValueError):
        expires = 600
    return {"device_code": device, "user_code": user, "url": uri, "interval": interval, "expires_in": expires}


def token_from_response(payload):
    if not isinstance(payload, dict):
        raise ValueError("bad")
    access = payload.get("access_token")
    refresh = payload.get("refresh_token")
    if not isinstance(access, str) or not access or len(access) > 8192:
        raise ValueError("bad")
    if refresh is not None and (not isinstance(refresh, str) or len(refresh) > 8192):
        raise ValueError("bad")
    try:
        expires = min(86400, max(30, int(payload.get("expires_in", 3600))))
    except (TypeError, ValueError):
        expires = 3600
    return {"access_token": access, "refresh_token": refresh or "", "expires_at": time.time() + expires}


def poll_result(status_code, body):
    error = body.get("error") if isinstance(body, dict) else None
    if error == "authorization_pending":
        return "pending"
    if error == "slow_down":
        return "slow"
    if status_code == 200 and isinstance(body, dict) and isinstance(body.get("access_token"), str) and body.get("access_token"):
        return "tokens"
    return "fail"


def _post_form(url, fields):
    body = urllib.parse.urlencode(fields).encode()
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read(65536)
            status_code = response.status
    except urllib.error.HTTPError as error:
        raw = error.read(65536)
        status_code = error.code
    except Exception:
        raise RuntimeError("Grok sign-in failed") from None
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeError, ValueError):
        payload = {}
    return status_code, payload if isinstance(payload, dict) else {}


def _fail():
    with _LOCK:
        _STATE.update(pending=False, url="", code="", device_code="", message="Grok sign-in failed")


def _run(data_dir, poster):
    try:
        status_code, payload = poster(DEVICE_URL, {"client_id": CLIENT_ID, "scope": SCOPE})
        if status_code != 200:
            raise RuntimeError("Grok sign-in failed")
        parsed = parse_device(payload)
        with _LOCK:
            if not _STATE["pending"]:
                return
            _STATE.update(url=parsed["url"], code=parsed["user_code"], device_code=parsed["device_code"],
                          interval=parsed["interval"], deadline=time.monotonic() + parsed["expires_in"],
                          message="Enter the code on the Grok sign-in page")
        try:
            webbrowser.open(parsed["url"], new=2)
        except Exception:
            pass
        while True:
            with _LOCK:
                if not _STATE["pending"]:
                    return
                wait = _STATE["interval"]
                device = _STATE["device_code"]
                deadline = _STATE["deadline"]
            if time.monotonic() > deadline:
                raise RuntimeError("Grok sign-in failed")
            time.sleep(wait)
            status_code, body = poster(TOKEN_URL, {"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "device_code": device, "client_id": CLIENT_ID})
            outcome = poll_result(status_code, body)
            if outcome == "pending":
                continue
            if outcome == "slow":
                with _LOCK:
                    _STATE["interval"] = min(60, _STATE["interval"] + 5)
                continue
            if outcome != "tokens":
                raise RuntimeError("Grok sign-in failed")
            with _LOCK:
                if not _STATE["pending"]:
                    return
                callback = _STATE.get("on_connected")
            tokens = token_from_response(body)
            with _TOKEN_LOCK:
                with _LOCK:
                    if not _STATE["pending"]:
                        return
                save_secret(_path(data_dir), json.dumps(tokens))
            with _LOCK:
                if not _STATE["pending"]:
                    _path(data_dir).unlink(missing_ok=True)
                    return
                _STATE.update(pending=False, url="", code="", device_code="", message="Grok account connected")
            if callback:
                callback()
            return
    except Exception:
        _fail()


def start(data_dir, on_connected=None, poster=None):
    reopen = ""
    with _LOCK:
        if _STATE["pending"]:
            reopen = _STATE["url"]
        else:
            _STATE.update(pending=True, url="", code="", device_code="", interval=5, deadline=0.0,
                          message="Starting Grok sign-in…", on_connected=on_connected)
    if reopen:
        if reopen.startswith("https://"):
            try:
                webbrowser.open(reopen, new=2)
            except Exception:
                pass
        return _public(data_dir)
    threading.Thread(target=_run, args=(Path(data_dir), poster or _post_form), daemon=True).start()
    return _public(data_dir)


def disconnect(data_dir):
    with _TOKEN_LOCK:
        _path(data_dir).unlink(missing_ok=True)
    with _LOCK:
        _STATE.update(pending=False, url="", code="", device_code="", message="Grok disconnected", on_connected=None)
    return _public(data_dir)


def access_token(data_dir, *, loader=None, poster=None, saver=None, now=None):
    path = _path(data_dir)
    load = loader or load_secret
    post = poster or _post_form
    save = saver or save_secret
    clock = now or time.time
    with _TOKEN_LOCK:
        try:
            raw = load(path)
        except Exception:
            return ""
        if not raw:
            return ""
        try:
            data = json.loads(raw)
            access = data.get("access_token")
            refresh = data.get("refresh_token") or ""
            expires = float(data.get("expires_at") or 0)
        except (TypeError, ValueError):
            return ""
        if not isinstance(access, str) or not access or any(ord(char) < 32 or ord(char) == 127 for char in access):
            return ""
        if expires > clock() + 60:
            return access
        if not isinstance(refresh, str) or not refresh:
            return ""
        try:
            status_code, body = post(TOKEN_URL, {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": CLIENT_ID})
            if poll_result(status_code, body) != "tokens":
                return ""
            tokens = token_from_response(body)
        except Exception:
            return ""
        if not tokens["refresh_token"]:
            tokens["refresh_token"] = refresh
        try:
            save(path, json.dumps(tokens))
        except Exception:
            return tokens["access_token"]
        return tokens["access_token"]
