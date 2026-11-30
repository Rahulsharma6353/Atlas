"""Tests for DPAPI Password Vault, strict per-bot memory isolation, bot-to-bot chat, and verification."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import agent_memory
import bot_collab
import password_vault


class VaultAndCollabTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        import bot_computer
        if bot_computer._MANAGER is not None:
            for s in list(bot_computer._MANAGER._pw_sessions.values()):
                s.close()
            bot_computer._MANAGER = None
        self._tmp.cleanup()

    def test_password_vault_dpapi_domain_lock_and_redaction(self):
        pv = password_vault.PasswordVault(self.root)
        entry = pv.upsert({
            "label": "GitHub",
            "domain": "github.com",
            "username": "user@example.com",
            "password": "SuperSecretPassword!99",
            "totp_secret": "otpauth://totp/GitHub:user?secret=JBSWY3DPEHPK3PXP&issuer=GitHub",
            "allowed_bots": ["atlas", "axl"],
        })
        self.assertEqual(entry["domain"], "github.com")
        self.assertTrue(entry["has_totp"])
        self.assertNotIn("password", entry)
        # Ensure plaintext password & TOTP secret NEVER appear on disk
        raw_disk = pv.path.read_text(encoding="utf-8")
        self.assertNotIn("SuperSecretPassword!99", raw_disk)
        self.assertNotIn("JBSWY3DPEHPK3PXP", raw_disk)

        # Live 6-digit TOTP authenticator code
        totp = pv.current_totp(entry["id"])
        self.assertRegex(totp["code"], r"^\d{6}$")

        # Authorized domain over HTTPS succeeds and includes live 2FA code
        creds = pv.resolve_for_blind_login(entry["id"], "https://github.com/login", "axl")
        self.assertEqual(creds["password"], "SuperSecretPassword!99")
        self.assertRegex(creds["totp_code"], r"^\d{6}$")

        # Phishing lookalike domain, HTTP downgrade, and unauthorized bot MUST be blocked
        with self.assertRaises(PermissionError):
            pv.resolve_for_blind_login(entry["id"], "https://github.com.evil.xyz/login", "axl")
        with self.assertRaises(PermissionError):
            pv.resolve_for_blind_login(entry["id"], "http://github.com/login", "axl")
        with self.assertRaises(PermissionError):
            pv.resolve_for_blind_login(entry["id"], "https://github.com/login", "grok")

        # Outbound LLM redaction scrubs saved password and TOTP secret
        scrubbed = pv.redact_text("User typed SuperSecretPassword!99 and JBSWY3DPEHPK3PXP")
        self.assertNotIn("SuperSecretPassword!99", scrubbed)
        self.assertNotIn("JBSWY3DPEHPK3PXP", scrubbed)
        self.assertIn("[REDACTED_VAULT_SECRET]", scrubbed)

    def test_strict_separate_memory_per_bot(self):
        vault_dir = self.root / "vault"
        (vault_dir / "Agents" / "atlas").mkdir(parents=True)
        (vault_dir / "Agents" / "axl").mkdir(parents=True)
        axl_note = vault_dir / "Agents" / "axl" / "Lesson-private.md"
        atlas_note = vault_dir / "Agents" / "atlas" / "Lesson-private.md"
        shared_note = vault_dir / "Shared.md"
        axl_note.write_text("AXL secret lesson", encoding="utf-8")
        atlas_note.write_text("Atlas secret lesson", encoding="utf-8")
        shared_note.write_text("Shared note", encoding="utf-8")

        mem = agent_memory.AgentMemory(vault_dir, self.root)
        self.assertTrue(mem._allowed("atlas", atlas_note))
        self.assertFalse(mem._allowed("atlas", axl_note))
        self.assertTrue(mem._allowed("axl", axl_note))
        self.assertFalse(mem._allowed("axl", atlas_note))
        self.assertTrue(mem._allowed("axl", shared_note))

    def test_url_trust_and_autonomous_group_session(self):
        good = bot_collab.assess_url_trust("https://github.com/openai")
        bad = bot_collab.assess_url_trust("http://paypal-login-verify-account.xyz/claim")
        self.assertEqual(good["tier"], "high")
        self.assertEqual(bad["tier"], "suspicious")

        class _Bot:
            def __init__(self, bid, name):
                self.id, self.name = bid, name

        class _FakeBotApi:
            def __init__(self, data_dir):
                self.bots = {"atlas": _Bot("atlas", "Atlas"), "axl": _Bot("axl", "AXL")}
                self.lock = threading.Lock()
                self.coordinator = type("C", (), {"lock": threading.Lock()})()
                self.store = type("S", (), {"catalog_revision": 1, "catalog_bots": {}})()
                self.runtime = type("R", (), {"DATA": data_dir, "provider_snapshot": lambda _s: None})()
                self.rooms = []
                self.core = type(
                    "Core",
                    (),
                    {"prepare": lambda _s, bid, msg, hist, ctx: type("D", (), {"plan": {"kind": "reply", "answer": f"{bid} verified."}})()},
                )()

            def create_room(self, payload):
                r = {"id": "room-1", "name": payload["name"], "bots": payload["bots"], "messages": []}
                self.rooms.append(r)
                return {"room": r}

            def _load_rooms(self):
                return self.rooms

            def _save_rooms(self, rooms):
                self.rooms = rooms

        fake_api = _FakeBotApi(self.root)
        with patch("web_research.search_duckduckgo", return_value=[
            {"title": "Official Docs", "url": "https://docs.python.org/3/", "snippet": "Official confirmed documentation."},
            {"title": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Python", "snippet": "Verified source."},
        ]):
            res = bot_collab.autonomous_group_session(fake_api, "atlas", "Is Python 3.13 released?", verify_web=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["room_id"], "room-1")
        self.assertEqual(res["verification"]["verdict"], "LEGIT / VERIFIED")
        self.assertTrue(len(fake_api.rooms[0]["messages"]) >= 2)


if __name__ == "__main__":
    unittest.main()
