"""Offline checks for oauth_apps: client validation, state guard, Trello fragment flow, token exchange, routing."""
import json
import shutil
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

import api_security
import oauth_apps

ROOT = Path(__file__).resolve().parent / "data"


class _Resp:
    def __init__(self, value):
        self.value = value

    def read(self):
        return json.dumps(self.value).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _query(url):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)


class OAuthAppsTest(unittest.TestCase):
    def setUp(self):
        ROOT.mkdir(exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="oauth-test-", dir=ROOT))
        self.patches = [patch.object(oauth_apps, "DATA", self.tmp), patch.object(oauth_apps.webbrowser, "open")]
        for p in self.patches:
            p.start()
        oauth_apps.STATES.clear()
        for name in oauth_apps.PROVIDERS:
            oauth_apps.install(name)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_client_validation(self):
        with self.assertRaises(ValueError):
            oauth_apps.save_client("slack", {"client_id": "abc123", "client_secret": ""})
        with self.assertRaises(ValueError):
            oauth_apps.save_client("nope", {"client_id": "abc123"})
        self.assertTrue(oauth_apps.save_client("trello", {"client_id": "k" * 32})["trello"]["configured"])
        self.assertFalse(oauth_apps.status()["slack"]["configured"])

    def test_install_gates_signin_and_uninstall_cleans_up(self):
        oauth_apps.save_client("figma", {"client_id": "cid1", "client_secret": "sec1"})
        oauth_apps.uninstall("figma")
        self.assertFalse(oauth_apps.status()["figma"]["configured"])
        oauth_apps.save_client("figma", {"client_id": "cid1", "client_secret": "sec1"})
        with self.assertRaises(ValueError):
            oauth_apps.start_signin("figma")
        self.assertIn("figma", oauth_apps.handle_post("/api/oauth/figma/install", {})["installed"])
        oauth_apps.start_signin("figma")
        oauth_apps.install("gmail")
        with patch.object(oauth_apps.google_connect, "clear_client") as gclear:
            oauth_apps.install("docs")
            oauth_apps.uninstall("gmail")
            gclear.assert_not_called()
            oauth_apps.uninstall("docs")
            gclear.assert_called_once()
        with self.assertRaises(ValueError):
            oauth_apps.install("youtube")
        self.assertEqual(set(oauth_apps.installed()), set(oauth_apps.PROVIDERS))

    def test_signin_needs_client_and_state_is_one_time(self):
        with self.assertRaises(ValueError):
            oauth_apps.start_signin("canva")
        oauth_apps.save_client("canva", {"client_id": "cid1", "client_secret": "sec1"})
        q = _query(oauth_apps.start_signin("canva")["url"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["redirect_uri"], ["http://127.0.0.1:9120/api/oauth/canva/callback"])
        with patch.object(oauth_apps.urllib.request, "urlopen", return_value=_Resp({"access_token": "A", "refresh_token": "R", "expires_in": 3600})) as post:
            page = oauth_apps.handle_callback("canva", {"state": q["state"], "code": ["c"]})
            self.assertIn("connected", page)
            req = post.call_args[0][0]
            self.assertTrue(req.headers["Authorization"].startswith("Basic "))
            self.assertIn(b"code_verifier=", req.data)
            self.assertNotIn(b"client_secret", req.data)
        self.assertTrue(oauth_apps.status()["canva"]["connected"])
        self.assertIn("expired", oauth_apps.handle_callback("canva", {"state": q["state"], "code": ["c"]}))

    def test_state_cannot_cross_apps(self):
        for name in ("slack", "figma"):
            oauth_apps.save_client(name, {"client_id": "cid1", "client_secret": "sec1"})
        state = _query(oauth_apps.start_signin("slack")["url"])["state"]
        self.assertIn("expired", oauth_apps.handle_callback("figma", {"state": state, "code": ["c"]}))

    def test_slack_user_token_and_error(self):
        oauth_apps.save_client("slack", {"client_id": "cid1", "client_secret": "sec1"})
        state = _query(oauth_apps.start_signin("slack")["url"])["state"]
        with patch.object(oauth_apps.urllib.request, "urlopen", return_value=_Resp({"ok": False, "error": "bad_code"})):
            self.assertIn("bad_code", oauth_apps.handle_callback("slack", {"state": state, "code": ["c"]}))
        state = _query(oauth_apps.start_signin("slack")["url"])["state"]
        with patch.object(oauth_apps.urllib.request, "urlopen", return_value=_Resp({"ok": True, "authed_user": {"access_token": "xoxp-1"}, "team": {"name": "T"}})):
            oauth_apps.handle_callback("slack", {"state": state, "code": ["c"]})
        self.assertEqual(oauth_apps._token("slack")["access_token"], "xoxp-1")

    def test_trello_fragment_flow(self):
        oauth_apps.save_client("trello", {"client_id": "k" * 32})
        q = _query(oauth_apps.start_signin("trello")["url"])
        state = _query(q["return_url"][0])["state"]
        first = oauth_apps.handle_callback("trello", {"state": state})
        self.assertIn("location.replace", first)  # state not consumed yet
        self.assertIn("unexpected", oauth_apps.handle_callback("trello", {"state": state, "token": ["<script>"]}))
        state = _query(_query(oauth_apps.start_signin("trello")["url"])["return_url"][0])["state"]
        self.assertIn("connected", oauth_apps.handle_callback("trello", {"state": state, "token": ["a" * 64]}))
        with patch.object(oauth_apps, "_get", return_value=[{"name": "Roadmap"}]) as get:
            self.assertEqual(oauth_apps.items("trello"), {"items": ["Roadmap"]})
            self.assertIn("token=" + "a" * 64, get.call_args[0][0])

    def test_error_page_is_escaped(self):
        self.assertNotIn("<img", oauth_apps.handle_callback("slack", {"error": ["<img src=x>"]}))

    def test_routing_and_exemption(self):
        self.assertIn("figma", oauth_apps.handle_get("/api/oauth/status", {}))
        for bad in ("/api/oauth/figma/unknown", "/api/oauth/evil/items", "/api/oauth"):
            with self.assertRaises(ValueError):
                oauth_apps.handle_get(bad, {})
        with self.assertRaises(ValueError):
            oauth_apps.handle_post("/api/oauth/figma/rm", {})
        self.assertEqual(oauth_apps.CALLBACKS, api_security.OAUTH_CALLBACKS - {"/api/google/callback"})
        self.assertTrue(api_security.oauth_callback("GET", "/api/oauth/slack/callback", "localhost:9120"))
        self.assertFalse(api_security.oauth_callback("POST", "/api/oauth/slack/callback", "localhost:9120"))
        self.assertFalse(api_security.oauth_callback("GET", "/api/oauth/slack/items", "localhost:9120"))
        self.assertFalse(api_security.oauth_callback("GET", "/api/oauth/slack/callback", "evil.com"))
        self.assertIn("accounts.google.com", oauth_apps.signin_page("/api/oauth/gmail/install"))
        self.assertIn("slack.com", oauth_apps.signin_page("/api/oauth/slack/open"))
        self.assertIsNone(oauth_apps.signin_page("/api/oauth/slack/uninstall"))


if __name__ == "__main__":
    unittest.main()
