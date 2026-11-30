import unittest
from unittest.mock import patch, MagicMock
import json
import os
import urllib.parse
from pathlib import Path

import shutil
import tempfile

import api_security
import google_connect
import secret_store

class TestGoogleConnect(unittest.TestCase):
    def setUp(self):
        # never touch the real credentials in data/; scratch stays inside D:\Atlas
        self.tmp = Path(tempfile.mkdtemp(dir=google_connect.DATA))
        self.files = patch.multiple(google_connect, CLIENT_FILE=self.tmp / "client.dpapi", TOKEN_FILE=self.tmp / "token.dpapi")
        self.files.start()

    def tearDown(self):
        self.files.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_save_client_validates(self):
        with self.assertRaises(ValueError):
            google_connect.save_client({"client_json": "not json"})
        with self.assertRaises(ValueError):
            google_connect.save_client({"client_json": json.dumps({"installed": {"client_id": "x"}})})
        s = google_connect.save_client({"client_json": json.dumps({"installed": {"client_id": "x", "client_secret": "y"}})})
        self.assertEqual(s, {"configured": True, "connected": False})
        self.assertEqual(google_connect.clear_client(), {"configured": False, "connected": False})

    @patch("webbrowser.open")
    def test_signin_opens_browser(self, opened):
        google_connect.save_client({"client_json": json.dumps({"installed": {"client_id": "x", "client_secret": "y"}})})
        url = google_connect.start_signin()["url"]
        opened.assert_called_once_with(url, new=2)
        self.assertIn("code_challenge_method=S256", url)
        self.assertIn("readonly", url)

    def test_callback_escapes_error(self):
        page = google_connect.handle_callback({"error": ["<script>alert(1)</script>"]})["html"]
        self.assertNotIn("<script>alert", page)

    def test_callback_exemption_is_narrow(self):
        self.assertTrue(api_security.oauth_callback("GET", "/api/google/callback", "127.0.0.1:9120"))
        self.assertFalse(api_security.oauth_callback("GET", "/api/google/callback", "evil.com"))
        self.assertFalse(api_security.oauth_callback("POST", "/api/google/callback", "127.0.0.1:9120"))
        self.assertFalse(api_security.oauth_callback("GET", "/api/google/gmail", "127.0.0.1:9120"))

    @patch("google_connect._google_api_get", return_value={"files": [{"name": "Plan"}]})
    def test_docs_filter(self, api_get):
        self.assertEqual(google_connect.handle_get("/api/google/docs", {}), {"files": ["Plan"]})
        self.assertIn("vnd.google-apps.document", urllib.parse.unquote(api_get.call_args[0][0]))

    def test_status_no_client(self):
        s = google_connect.status()
        self.assertEqual(s, {"configured": False, "connected": False})

    def test_start_signin_no_client(self):
        with self.assertRaises(ValueError):
            google_connect.start_signin()
            
    def test_disconnect(self):
        secret_store.save(google_connect.TOKEN_FILE, '{"access_token": "foo"}')
        res = google_connect.disconnect()
        self.assertTrue(res["ok"])
        self.assertFalse(google_connect.TOKEN_FILE.exists())

    @patch("urllib.request.urlopen")
    def test_token_exchange(self, mock_urlopen):
        secret_store.save(google_connect.CLIENT_FILE, json.dumps({"web": {"client_id": "test_id", "client_secret": "test_secret"}}))
        
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"access_token": "new_token", "expires_in": 3600}).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp
        
        google_connect.OAUTH_STATE["test_state"] = {"verifier": "test_verifier", "expires": 99999999999}
        
        res = google_connect.handle_callback({"state": ["test_state"], "code": ["test_code"]})
        self.assertIn("Successfully connected", res["html"])
        
        token_data = json.loads(secret_store.load(google_connect.TOKEN_FILE))
        self.assertEqual(token_data["access_token"], "new_token")

    @patch("urllib.request.urlopen")
    def test_token_refresh(self, mock_urlopen):
        secret_store.save(google_connect.CLIENT_FILE, json.dumps({"web": {"client_id": "test_id", "client_secret": "test_secret"}}))
        secret_store.save(google_connect.TOKEN_FILE, json.dumps({"access_token": "old", "refresh_token": "rt", "expires_at": 0}))
        
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"access_token": "refreshed_token", "expires_in": 3600}).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp
        
        token = google_connect._get_access_token()
        self.assertEqual(token, "refreshed_token")

if __name__ == '__main__':
    unittest.main()
