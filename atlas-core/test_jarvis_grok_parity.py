import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import code_doctor
import oauth_apps
import screen_context
import server
import task_memory
import video_trainer
from bot_knowledge import KnowledgeStore


class JarvisGrokParityTests(unittest.TestCase):
    def test_llm_independent_memory_roundtrip_and_chat_teaching(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            vault_dir = Path(tmp) / "vault"
            data_dir.mkdir(parents=True, exist_ok=True)
            vault_dir.mkdir(parents=True, exist_ok=True)
            ok = task_memory.save_learned_qa(
                data_dir,
                vault_dir,
                "What is the project deployment port for Atlas Core?",
                "Atlas Core runs on localhost port 9120 by default.",
                bot_id="atlas",
            )
            self.assertTrue(ok)
            ans = task_memory.answer_from_local_memory(
                data_dir,
                vault_dir,
                "What is the project deployment port for Atlas Core?",
                bot_id="atlas",
            )
            self.assertIsNotNone(ans)
            self.assertIn("9120", ans)

            # Natural-language chat teaching without an LLM
            teach_reply = task_memory.answer_from_local_memory(
                data_dir,
                vault_dir,
                "when I ask what is our release codename, answer Project Jarvis Ultra",
                bot_id="atlas",
            )
            self.assertIsNotNone(teach_reply)
            self.assertIn("Project Jarvis Ultra", teach_reply)

            # Recall the taught Q&A even if LLM is switched or removed
            recalled = task_memory.answer_from_local_memory(
                data_dir,
                vault_dir,
                "what is our release codename?",
                bot_id="atlas",
            )
            self.assertIsNotNone(recalled)
            self.assertIn("Project Jarvis Ultra", recalled)

            # Verify relevant_learned_qa returns it for prompt injection across LLM changes
            rel = task_memory.relevant_learned_qa(data_dir, "what is our release codename", bot_id="atlas")
            self.assertTrue(any("Project Jarvis Ultra" in r["answer"] for r in rel))

            # Verify chat-history.json recall works without an LLM
            (data_dir / "chat-history.json").write_text(
                json.dumps([["User", "Deploy the staging cluster"], ["Atlas", "Staging cluster deployed on port 9120"]]),
                encoding="utf-8",
            )
            hist_ans = task_memory.answer_from_local_memory(
                data_dir,
                vault_dir,
                "what did we talk about",
                bot_id="atlas",
            )
            self.assertIsNotNone(hist_ans)
            self.assertIn("Staging cluster deployed", hist_ans)

    def test_code_doctor_diagnose_and_fix_and_seeding(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            vault_dir = Path(tmp) / "vault"
            data_dir.mkdir(parents=True, exist_ok=True)
            vault_dir.mkdir(parents=True, exist_ok=True)

            seeded = code_doctor.seed_coding_knowledge(data_dir, vault_dir)
            self.assertGreaterEqual(seeded, 3)

            # 1. Python ModuleNotFoundError
            py_fix = code_doctor.diagnose_and_fix("ModuleNotFoundError: No module named 'fastapi'", data_dir, vault_dir)
            self.assertIsNotNone(py_fix)
            self.assertIn("pip install fastapi", py_fix)

            # 2. JS TypeError
            js_fix = code_doctor.diagnose_and_fix(
                "TypeError: Cannot read properties of undefined (reading 'map')",
                data_dir,
                vault_dir,
            )
            self.assertIsNotNone(js_fix)
            self.assertIn("optional chaining", js_fix.lower())

            # 3. Port conflict
            port_fix = code_doctor.diagnose_and_fix("Error: listen EADDRINUSE: address already in use :::9120", data_dir, vault_dir)
            self.assertIsNotNone(port_fix)
            self.assertIn("9120", port_fix)

            # 4. Coding recipe offline generation
            recipe = code_doctor.diagnose_and_fix("how to write a python http server api", data_dir, vault_dir)
            self.assertIsNotNone(recipe)
            self.assertIn("ThreadingHTTPServer", recipe)

            # 5. Video knowledge distillation into Code Doctor & KnowledgeStore
            video_trainer._index_into_bot_knowledge(
                "Build a Desktop App in Electron",
                "Electron Channel",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "## Architecture\nUse preload.js with contextBridge.\n## Fix Error\nFix CORS and CSP errors in Electron.",
                "Coding Electron",
                data_dir=data_dir,
                vault=vault_dir,
            )
            ks = KnowledgeStore(data_dir)
            rel_ch = ks.relevant("code-helper", "Electron preload contextBridge", require_match=True)
            self.assertTrue(len(rel_ch.get("items", [])) >= 1)

    def test_jarvis_local_response_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            vault_dir = Path(tmp) / "vault"
            data_dir.mkdir(parents=True, exist_ok=True)
            vault_dir.mkdir(parents=True, exist_ok=True)
            with patch.object(server, "DATA", data_dir), patch.object(server, "VAULT", vault_dir):
                rep, kind = server.local_response("jarvis report", {})
                self.assertEqual(kind, "status")
                self.assertIn("Jarvis Diagnostics & Brain Report", rep)

                heal, hkind = server.local_response("self heal", {})
                self.assertEqual(hkind, "status")
                self.assertIn("Self-Heal & Log Doctor", heal)

                fix_ans, fkind = server.local_response(
                    "fix this error: KeyError: 'access_token'",
                    {},
                )
                self.assertEqual(fkind, "code_doctor")
                self.assertIn("data.get('access_token'", fix_ans)

    def test_youtube_id_and_playlist_extraction(self):
        vid = video_trainer.extract_youtube_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(vid, "dQw4w9WgXcQ")
        pid = video_trainer.extract_playlist_id(
            "https://www.youtube.com/playlist?list=PLlrxD0HtieHhS8VzuMCfQD4uJ9yne1mE6"
        )
        self.assertEqual(pid, "PLlrxD0HtieHhS8VzuMCfQD4uJ9yne1mE6")

    def test_connected_apps_status_includes_browser_sessions(self):
        st = oauth_apps.handle_get("/api/oauth/status", {})
        self.assertIn("installed", st)
        self.assertIn("browser", st)
        for app_id in oauth_apps.INSTALLABLE:
            self.assertIn(app_id, st["browser"])
            self.assertIn("connected", st["browser"][app_id])

    def test_screen_capture_and_audio_telemetry(self):
        frame = screen_context.capture_screen(monitor=0, max_width=640, quality=60)
        self.assertTrue(frame.get("image_url", "").startswith("data:image/jpeg;base64,"))
        self.assertIn("capture_ms", frame)
        audio = screen_context.device_audio_status(start_if_needed=False)
        self.assertIn("ok", audio)
        self.assertIn("peak", audio)

    def test_dashboard_index_html_contains_new_features(self):
        html_path = Path(r"D:\Atlas\atlas-dashboard\index.html")
        text = html_path.read_text(encoding="utf-8")
        self.assertIn('id="page-screen"', text)
        self.assertIn('id="setAutoSwitch"', text)
        self.assertIn("renderScreenPage", text)
        self.assertIn("openGroupChatDialog", text)
        self.assertIn("/api/training/queue", text)
        self.assertIn("/api/training/seed-coding", text)
        self.assertIn("/api/chat/history", text)
        self.assertIn("/api/reminders", text)
        self.assertIn("/api/screen/audio", text)
        self.assertIn("renderGrokReaHub", text)
        self.assertEqual(len(re.findall(r"<script\b", text)), len(re.findall(r"</script>", text)))

    def test_grok_features_rea_automations_canvases_drafts_and_templates(self):
        import grok_features
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            st = grok_features.rea_status(data_dir)
            self.assertTrue(st["installed"])
            self.assertEqual(st["version"], "6.5.0")

            # Automations CRUD + run
            autos = grok_features.list_automations(data_dir)
            self.assertGreaterEqual(len(autos), 3)
            saved = grok_features.save_automation(data_dir, {"name": "Test Auto", "prompt": "status", "trigger": "interval", "interval_minutes": 15})
            self.assertEqual(saved["name"], "Test Auto")
            ran = grok_features.run_automation(data_dir, saved["id"], executor=lambda b, p: "OK-" + p)
            self.assertEqual(ran["run"]["output"], "OK-status")

            # Canvases & Drafts
            cv = grok_features.save_canvas(data_dir, {"title": "Demo Canvas", "html": "<h1>Hi</h1>"})
            self.assertEqual(cv["title"], "Demo Canvas")
            dr = grok_features.create_draft(data_dir, {"kind": "slack", "recipient": "#eng", "body": "Ship it"})
            self.assertEqual(dr["status"], "pending")
            res_dr = grok_features.resolve_draft(data_dir, dr["id"], action="approve")
            self.assertEqual(res_dr["status"], "approved")

            # Natural language chat command
            bp_md = grok_features.handle_chat_command(data_dir, "show grok bot blueprint")
            self.assertIsNotNone(bp_md)
            self.assertIn("REA Reverse-Engineering Blueprint", bp_md)

    def test_voice_wake_normalization_and_direct_commands(self):
        import voice
        self.assertEqual(voice.normalize_wake_text("atla"), "Atlas")
        self.assertEqual(voice.normalize_wake_text("atla open youtube"), "Atlas open youtube")
        self.assertEqual(voice.normalize_wake_text("at last what time is it"), "Atlas what time is it")
        self.assertEqual(voice.normalize_wake_text("hey jarvis open notepad"), "hey Atlas open notepad")

        cmd, follow = voice.accept("atla", 0.0)
        self.assertEqual(cmd, "")
        self.assertGreater(follow, 0.0)

        cmd2, _ = voice.accept("atla open youtube", 0.0)
        self.assertEqual(cmd2, "open youtube")

        cmd3, _ = voice.accept("open youtube atla", 0.0)
        self.assertEqual(cmd3, "open youtube")

        cmd4, _ = voice.accept("youtube open karo", 0.0)
        self.assertEqual(cmd4, "youtube open karo")

        cmd5, _ = voice.accept("baat karta hun", 0.0)
        self.assertIsNone(cmd5)

        self.assertEqual(server.browser_url("youtube open karo"), "https://www.youtube.com/")
        self.assertIn("youtube.com/results", server.browser_url("search youtube for python") or "")
        ans, kind = server.local_response("time kya hua hai", {})
        self.assertEqual(kind, "local")
        self.assertIn("It is ", ans)


if __name__ == "__main__":
    unittest.main()


