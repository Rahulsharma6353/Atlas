import unittest
import tempfile
import shutil
from pathlib import Path
from unittest.mock import patch

from task_memory import read_profile, save_to_profile, forget_from_profile
import server
import bot_execution
import atlas_context


class ProfileMemoryTests(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp())
        self.vault = self.test_dir / "Vault"
        self.vault.mkdir(parents=True)
        self.data = self.test_dir / "data"
        self.data.mkdir(parents=True)
        from bot_registry import load_registry
        from bot_planner import configure_bots
        for p in [server.ATLAS / "agents" / "registry.json", server.ATLAS / "atlas" / "agents" / "registry.json"]:
            if p.exists():
                configure_bots(load_registry(p))
                break

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_profile_crud(self):
        # Initial read should be empty
        self.assertEqual(read_profile(self.vault), "")

        # Save facts
        save_to_profile(self.vault, "Name: Alex")
        save_to_profile(self.vault, "Prefers concise answers")

        profile = read_profile(self.vault)
        self.assertIn("Name: Alex", profile)
        self.assertIn("Prefers concise answers", profile)

        # Forget fact
        removed = forget_from_profile(self.vault, "concise")
        self.assertTrue(removed)
        profile_after = read_profile(self.vault)
        self.assertIn("Name: Alex", profile_after)
        self.assertNotIn("Prefers concise answers", profile_after)

        # Forget nonexistent fact
        not_removed = forget_from_profile(self.vault, "nonexistent")
        self.assertFalse(not_removed)

    def test_local_response_profile_commands(self):
        with patch.object(server, "VAULT", self.vault):
            # Test remembering
            resp, kind = server.local_response("remember that my favorite color is blue", {})
            self.assertEqual(kind, "memory")
            self.assertIn("profile", resp.lower())
            
            # Test what do you know about me
            resp, kind = server.local_response("what do you know about me", {})
            self.assertEqual(kind, "memory")
            self.assertIn("blue", resp)

            # Test forgetting
            resp, kind = server.local_response("forget blue", {})
            self.assertEqual(kind, "memory")
            self.assertIn("forgotten", resp.lower())

            # Test profile after forgetting
            resp, kind = server.local_response("what do you know about me?", {})
            self.assertEqual(kind, "memory")
            self.assertNotIn("blue", resp)

    def test_bot_execution_memory_plan(self):
        with patch.object(server, "VAULT", self.vault), patch.object(server, "DATA", self.data):
            plan = {
                "kind": "memory",
                "answer": "Will remember",
                "steps": [],
                "command": "",
                "memory": "Role: Software Engineer"
            }
            res = bot_execution.execute_plan("atlas", "remember I am a Software Engineer", plan, "chat")
            self.assertEqual(res["state"], "completed")
            self.assertIn("profile", res["answer"].lower())
            
            profile = read_profile(self.vault)
            self.assertIn("Role: Software Engineer", profile)

    def test_context_includes_profile(self):
        save_to_profile(self.vault, "User loves Python")
        with patch.object(server, "VAULT", self.vault), patch.object(server, "DATA", self.data):
            state = atlas_context.build_context("atlas", "hello", [], None, [])
            self.assertIn("profile", state)
            self.assertIn("User loves Python", state["profile"]["text"])

    def test_auto_fact_extraction_and_persistent_history(self):
        hist_file = self.data / "chat-history.json"
        with patch.object(server, "VAULT", self.vault), patch.object(server, "DATA", self.data), \
             patch.object(server, "CHAT_HISTORY_FILE", hist_file):
            resp, kind = server.local_response("my timezone is IST", {})
            self.assertEqual(kind, "memory")
            self.assertIn("Timezone: IST", read_profile(self.vault))

            resp2, kind2 = server.local_response("I work on Acme Studio", {})
            self.assertEqual(kind2, "memory")
            self.assertIn("User work on Acme Studio", read_profile(self.vault))

            server._remember_turn("hello atlas", "Atlas is here.")
            loaded = server._load_chat_history()
            self.assertTrue(any(r == "User" and t == "hello atlas" for r, t in loaded))

    def test_smart_clipboard_and_chained_shortcuts_and_connected_apps(self):
        with patch.object(server, "VAULT", self.vault), patch.object(server, "DATA", self.data), \
             patch("pc_control.get_clipboard_text", return_value="First line of clip\nSecond line of clip"), \
             patch("pc_control.set_clipboard_text", return_value=("Copied to clipboard.", True)), \
             patch("pc_control.get_active_window_title", return_value="VS Code"):
            clip_resp, clip_kind = server.local_response("clip this to obsidian as Design Notes", {})
            self.assertEqual(clip_kind, "memory")
            self.assertIn("Saved clipboard clip", clip_resp)
            clips = list((self.vault / "Atlas Memory" / "Clips").glob("*.md"))
            self.assertEqual(len(clips), 1)
            self.assertIn("First line of clip", clips[0].read_text(encoding="utf-8"))

            sum_resp, sum_kind = server.local_response("summarize clipboard", {})
            self.assertEqual(sum_kind, "pc")
            self.assertIn("First line of clip", sum_resp)

            # Multi-step chained shortcut teaching and execution
            teach_resp, teach_kind = server.local_response("when I say morning setup, open notepad and then open calculator", {})
            self.assertEqual(teach_kind, "learned")
            with patch("subprocess.Popen"):
                run_resp, run_kind = server.local_response("morning setup", {})
                self.assertEqual(run_kind, "routine")
                self.assertIn("Opened notepad", run_resp)
                self.assertIn("Opened calculator", run_resp)

            # Connected app live handlers
            with patch("google_connect.gmail_recent", return_value={"subjects": ["Launch Checklist — Alice"]}):
                mail_resp, mail_kind = server.local_response("check my emails", {})
                self.assertEqual(mail_kind, "connected_app")
                self.assertIn("Launch Checklist", mail_resp)

            with patch("oauth_apps.items", return_value={"account": "user @ workspace", "items": ["#general", "#builds"]}):
                slack_resp, slack_kind = server.local_response("check slack", {})
                self.assertEqual(slack_kind, "connected_app")
                self.assertIn("#general", slack_resp)


if __name__ == "__main__":
    unittest.main()

