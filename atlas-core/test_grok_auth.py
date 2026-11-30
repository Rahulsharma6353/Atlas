"""Grok device sign-in and primary-provider selection. No network and no token logging."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from grok_auth import access_token, parse_device, poll_result, start, status, token_from_response
from model_config import ModelConfigError, ModelConfigStore
from model_contract import InferenceRequest
from model_providers import ModelSecrets, ProviderRegistry


class GrokAuthTests(unittest.TestCase):
    def test_device_parse_prefers_complete_uri(self):
        parsed = parse_device({"device_code": "secret-device-code", "user_code": "ABCD-EFGH",
                               "verification_uri": "https://auth.x.ai/device",
                               "verification_uri_complete": "https://auth.x.ai/device?user_code=ABCD-EFGH",
                               "interval": 5, "expires_in": 600})
        self.assertEqual(parsed["url"], "https://auth.x.ai/device?user_code=ABCD-EFGH")
        self.assertEqual(parsed["user_code"], "ABCD-EFGH")
        self.assertNotIn("secret-device-code", parsed["url"])

    def test_device_parse_rejects_non_https(self):
        with self.assertRaises(ValueError):
            parse_device({"device_code": "device", "user_code": "ABCD", "verification_uri": "http://auth.x.ai/device"})

    def test_token_and_poll(self):
        tokens = token_from_response({"access_token": "access", "refresh_token": "refresh", "expires_in": 120})
        self.assertEqual(set(tokens), {"access_token", "refresh_token", "expires_at"})
        self.assertEqual(poll_result(400, {"error": "authorization_pending"}), "pending")
        self.assertEqual(poll_result(200, {"access_token": "access"}), "tokens")
        self.assertEqual(poll_result(400, {"error": "access_denied"}), "fail")

    def test_status_fields_have_no_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            view = status(tmp)
        self.assertEqual(set(view), {"connected", "pending", "url", "code", "message"})

    def test_failed_start_does_not_stay_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            start(tmp, poster=lambda url, fields: (400, {"error": "invalid_client"}))
            for _ in range(50):
                if not status(tmp)["pending"]:
                    break
                time.sleep(0.02)
            view = status(tmp)
        self.assertFalse(view["pending"])
        self.assertEqual(view["message"], "Grok sign-in failed")
        self.assertNotIn("access_token", json.dumps(view))

    def test_access_token_uses_unexpired_token_without_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            def loader(path):
                return json.dumps({"access_token": "kept", "refresh_token": "ref", "expires_at": 10 ** 12})
            def poster(url, fields):
                raise AssertionError("refresh")
            token = access_token(tmp, loader=loader, poster=poster, now=lambda: 0)
        self.assertEqual(token, "kept")

    def test_access_token_refreshes_when_expired(self):
        stored = {}
        with tempfile.TemporaryDirectory() as tmp:
            def loader(path):
                return json.dumps({"access_token": "old", "refresh_token": "ref", "expires_at": 0})
            def poster(url, fields):
                self.assertEqual(fields["grant_type"], "refresh_token")
                self.assertNotIn("client_secret", fields)
                return 200, {"access_token": "new", "refresh_token": "ref2", "expires_in": 3600}
            def saver(path, value):
                stored["value"] = value
            token = access_token(tmp, loader=loader, poster=poster, saver=saver, now=lambda: 100)
        self.assertEqual(token, "new")
        self.assertEqual(json.loads(stored["value"])["refresh_token"], "ref2")

    def test_oauth_key_beats_file_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            secrets = ModelSecrets(tmp, loader=lambda path: "file-key")
            with patch("grok_auth.access_token", return_value="oauth-token"):
                self.assertEqual(secrets.key("grok"), "oauth-token")
            with patch("grok_auth.access_token", return_value=""):
                self.assertEqual(secrets.key("grok"), "file-key")


class GrokProviderTests(unittest.TestCase):
    def test_config_accepts_grok_without_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ModelConfigStore(Path(tmp), {"model": "gpt-6-sol"})
            current = store.snapshot()
            updated = store.update({"mode": "connected", "provider": "grok", "model": "grok-4", "endpoint": None}, current.revision)
            self.assertEqual((updated.provider, updated.model, updated.endpoint, updated.mode), ("grok", "grok-4", None, "connected"))
            with self.assertRaises(ModelConfigError):
                store.update({"provider": "grok", "model": "grok-4", "endpoint": "https://api.x.ai/v1"}, updated.revision)

    def test_wire_uses_xai_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ProviderRegistry(tmp)
            snapshot = ModelConfigStore(Path(tmp), {"model": "gpt-6-sol"}).update(
                {"mode": "connected", "provider": "grok", "model": "grok-4", "endpoint": None}, 0)
            request = InferenceRequest("reply", "system", {"request": "hi"}, (), time.monotonic() + 30, threading.Event())
            url, headers, payload = registry._wire(request, snapshot, "token")
        self.assertEqual(url, "https://api.x.ai/v1/chat/completions")
        self.assertTrue(headers["Authorization"].startswith("Bearer "))
        self.assertEqual(payload["model"], "grok-4")
        self.assertFalse(payload["stream"])
        self.assertNotIn("token", json.dumps(payload))


if __name__ == "__main__":
    unittest.main()
