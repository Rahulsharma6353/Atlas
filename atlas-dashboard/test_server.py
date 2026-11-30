import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import server


class FakeResponse:
    def __init__(self, body, content_type="application/json"):
        self.body = body
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


class SharedSessionTests(unittest.TestCase):
    def make_db(self):
        temp = tempfile.TemporaryDirectory()
        path = Path(temp.name) / "state.db"
        db = sqlite3.connect(path)
        db.executescript("""
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY, title TEXT, model TEXT, model_config TEXT,
                started_at REAL, last_active REAL
            );
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT,
                content TEXT, display_kind TEXT, active INTEGER, compacted INTEGER,
                timestamp REAL
            );
        """)
        db.execute(
            "INSERT INTO sessions VALUES (?,?,?,?,?,?)",
            ("atlas-1", "Atlas", "gpt-test", json.dumps({"provider": "openai-codex", "model": "gpt-test"}), 1, 2),
        )
        db.execute("INSERT INTO messages(session_id,role,content,display_kind,active,compacted,timestamp) VALUES (?,?,?,?,?,?,?)", ("atlas-1", "user", "Remember this", None, 1, 0, 1))
        db.execute("INSERT INTO messages(session_id,role,content,display_kind,active,compacted,timestamp) VALUES (?,?,?,?,?,?,?)", ("atlas-1", "assistant", "I will", None, 1, 0, 2))
        db.execute("INSERT INTO messages(session_id,role,content,display_kind,active,compacted,timestamp) VALUES (?,?,?,?,?,?,?)", ("atlas-1", "tool", "hidden tool", None, 1, 0, 3))
        db.commit()
        db.close()
        return temp, path

    def test_shared_snapshot_returns_one_session_messages_and_model(self):
        temp, path = self.make_db()
        self.addCleanup(temp.cleanup)
        result = server.load_shared_session(path, "atlas-1")
        self.assertEqual(result["session_id"], "atlas-1")
        self.assertEqual(result["model"], "gpt-test")
        self.assertEqual(result["provider"], "openai-codex")
        self.assertEqual([m["content"] for m in result["messages"]], ["Remember this", "I will"])

    def test_validate_chat_payload_rejects_empty_message(self):
        with self.assertRaisesRegex(ValueError, "message"):
            server.validate_chat_payload({"message": "   "})

    def test_synthesize_elevenlabs_uses_selected_voice_without_exposing_key(self):
        captured = {}

        def opener(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse(b"mp3-data", "audio/mpeg")

        audio = server.synthesize_elevenlabs(
            "Hello from Atlas",
            api_key="server-secret",
            voice_id="voice-123",
            opener=opener,
        )

        request = captured["request"]
        payload = json.loads(request.data)
        self.assertEqual(audio, b"mp3-data")
        self.assertTrue(request.full_url.endswith("/voice-123?output_format=mp3_44100_128"))
        self.assertEqual(payload["text"], "Hello from Atlas")
        self.assertEqual(payload["model_id"], "eleven_v3")
        self.assertNotIn("server-secret", request.full_url)

    def test_transcribe_elevenlabs_uploads_browser_audio_to_scribe(self):
        captured = {}

        def opener(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse(json.dumps({"text": "Hello Atlas"}).encode("utf-8"))

        transcript = server.transcribe_elevenlabs(
            b"webm-audio",
            "audio/webm;codecs=opus",
            api_key="server-secret",
            opener=opener,
        )

        request = captured["request"]
        body = request.data
        self.assertEqual(transcript, "Hello Atlas")
        self.assertTrue(request.full_url.endswith("/speech-to-text"))
        self.assertIn(b'name="model_id"', body)
        self.assertIn(b"scribe_v2", body)
        self.assertIn(b'name="file"; filename="recording.webm"', body)
        self.assertIn(b"Content-Type: audio/webm", body)
        self.assertIn(b"webm-audio", body)
        self.assertNotIn(b"server-secret", body)

    def test_dashboard_transcription_falls_back_to_local_stt_when_cloud_permission_is_missing(self):
        denied = urllib.error.HTTPError(
            "https://api.elevenlabs.io/v1/speech-to-text",
            401,
            "Unauthorized",
            {},
            None,
        )
        with patch("server.transcribe_elevenlabs", side_effect=denied), \
             patch("server.transcribe_local", return_value="Local transcript") as local:
            transcript = server.transcribe_dashboard_audio(
                b"voice-data",
                "audio/webm",
                api_key="server-secret",
            )

        self.assertEqual(transcript, "Local transcript")
        local.assert_called_once_with(b"voice-data", "audio/webm")

    def test_tts_endpoint_returns_audio_from_server_side_provider(self):
        app = ThreadingHTTPServer(("127.0.0.1", 0), server.AtlasHandler)
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(app.server_close)
        self.addCleanup(app.shutdown)
        url = f"http://127.0.0.1:{app.server_port}/api/tts"
        request = urllib.request.Request(
            url,
            data=json.dumps({"text": "Speak this"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with patch("server.resolve_elevenlabs_key", return_value="server-secret"), \
             patch("server.synthesize_elevenlabs", return_value=b"mp3-data") as synthesize:
            with urllib.request.urlopen(request, timeout=5) as response:
                body = response.read()
                content_type = response.headers.get_content_type()

        self.assertEqual(body, b"mp3-data")
        self.assertEqual(content_type, "audio/mpeg")
        synthesize.assert_called_once_with("Speak this", api_key="server-secret")

    def test_stt_endpoint_returns_transcript_for_browser_recording(self):
        app = ThreadingHTTPServer(("127.0.0.1", 0), server.AtlasHandler)
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(app.server_close)
        self.addCleanup(app.shutdown)
        url = f"http://127.0.0.1:{app.server_port}/api/stt"
        request = urllib.request.Request(
            url,
            data=b"webm-audio",
            headers={"Content-Type": "audio/webm;codecs=opus"},
            method="POST",
        )

        with patch("server.resolve_elevenlabs_key", return_value="server-secret"), \
             patch("server.transcribe_elevenlabs", return_value="Hello Atlas") as transcribe:
            with urllib.request.urlopen(request, timeout=5) as response:
                payload = json.loads(response.read())

        self.assertEqual(payload, {"transcript": "Hello Atlas"})
        transcribe.assert_called_once_with(
            b"webm-audio",
            "audio/webm;codecs=opus",
            api_key="server-secret",
        )

    @patch("server.subprocess.run")
    def test_ask_shared_session_resumes_without_forcing_model(self, mocked_run):
        mocked_run.return_value.returncode = 0
        mocked_run.return_value.stdout = "Hello from the shared chat\n"
        mocked_run.return_value.stderr = ""
        result = server.ask_shared_session("Hello", "English")
        self.assertEqual(result["answer"], "Hello from the shared chat")
        command = mocked_run.call_args.args[0]
        self.assertIn("--resume", command)
        self.assertIn(server.SHARED_SESSION_ID, command)
        self.assertNotIn("--model", command)
        self.assertNotIn("--provider", command)
        self.assertNotIn("-t", command)
        self.assertIn("--max-turns", command)
        self.assertIn(str(server.ATLAS_MAX_TURNS), command)
        self.assertIn("--toolsets", command)
        self.assertIn(server.ATLAS_TOOLSETS, command)
        self.assertEqual(mocked_run.call_args.kwargs["timeout"], server.CHAT_TIMEOUT_SECONDS)
        child_env = mocked_run.call_args.kwargs["env"]
        self.assertEqual(
            child_env["HERMES_EPHEMERAL_SYSTEM_PROMPT"],
            server.DASHBOARD_SYSTEM_PROMPT,
        )
        self.assertNotIn("TERMINAL_CWD", child_env)
        self.assertNotIn("MESSAGING_CWD", child_env)

    def test_busy_dashboard_rejects_duplicate_request_without_starting_another_agent(self):
        class BusyLock:
            def acquire(self, blocking=True):
                return False

        with patch.object(server, "CHAT_LOCK", BusyLock()), \
             patch("server.subprocess.run") as run:
            with self.assertRaisesRegex(RuntimeError, "already handling"):
                server.ask_shared_session("Hello")

        run.assert_not_called()

    def test_ensure_dashboard_session_creates_an_isolated_persistent_session(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.db"
            session_id = server.ensure_dashboard_session(path, "atlas-voice-test")
            connection = sqlite3.connect(path)
            row = connection.execute(
                "SELECT source,model,title FROM sessions WHERE id=?",
                (session_id,),
            ).fetchone()
            connection.close()

        self.assertEqual(session_id, "atlas-voice-test")
        self.assertEqual(row, ("atlas-dashboard", server.MODEL, "Atlas Voice"))

    def test_json_response_ignores_client_disconnect(self):
        handler = object.__new__(server.AtlasHandler)
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = Mock()
        handler.wfile.write.side_effect = ConnectionAbortedError("client closed")

        handler.send_json(503, {"error": "request timed out"})

    def test_concurrent_memory_mirror_writes_use_independent_temp_files(self):
        with tempfile.TemporaryDirectory() as directory:
            mirror = Path(directory) / "chat-memory.json"
            snapshots = [{"value": value} for value in range(20)]
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda item: server.write_memory_mirror(item, mirror), snapshots))
            final = json.loads(mirror.read_text(encoding="utf-8"))

        self.assertIn(final, snapshots)


if __name__ == "__main__":
    unittest.main()
