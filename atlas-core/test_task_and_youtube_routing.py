"""Regression tests for voice punctuation, direct YouTube playback, ordinal result clicks, and memory-dump guards."""
from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import bot_computer
import core_router
import llm_finetuner
import request_policy
import server
import task_memory


class TaskAndYoutubeRoutingTests(unittest.TestCase):
    def setUp(self):
        self._orig_session = dict(server._LAST_BROWSER_SESSION)
        self._orig_results = dict(server._LAST_SEARCH_RESULTS)

    def tearDown(self):
        server._LAST_BROWSER_SESSION.clear()
        server._LAST_BROWSER_SESSION.update(self._orig_session)
        server._LAST_SEARCH_RESULTS.clear()
        server._LAST_SEARCH_RESULTS.update(self._orig_results)

    def test_whisper_comma_punctuation_routes_deterministically(self):
        self.assertEqual(server.clean_command("open, YouTube,"), "open YouTube")
        self.assertEqual(server.clean_command("Play, Ordinary Music"), "Play Ordinary Music")
        self.assertEqual(core_router.literal_launch("open, YouTube,"), ("browser", "open youtube"))

        intent = server.browser_intent("open, YouTube,")
        self.assertIsNotNone(intent)
        self.assertEqual(intent["site"], "youtube")
        self.assertEqual(intent["url"], "https://www.youtube.com/")

    def test_youtube_play_variants_resolve_direct_watch_url_not_search_prompt(self):
        fake_videos = [
            {
                "video_id": "byxFUKxhT3s",
                "title": "Alex Warren - Ordinary (Lyrics)",
                "url": "https://www.youtube.com/watch?v=byxFUKxhT3s",
            }
        ]
        launched = []

        def fake_launch(url, selected_profile=None, *, new_tab=False, site_hint="", allow_any_open_tab=False):
            launched.append((url, site_hint, new_tab, allow_any_open_tab))
            return "Default"

        with patch.object(bot_computer, "resolve_youtube_results", return_value=fake_videos), patch.object(
            server, "launch_browser", side_effect=fake_launch
        ):
            for phrase in (
                "play ordinary music that you open on YouTube.",
                "Open YouTube and Play Ordinary Music",
                "Play, Ordinary Music",
                "play ordinary music on YouTube",
            ):
                res = server.quick_action(phrase)
                self.assertIsNotNone(res, msg=phrase)
                answer, kind = res
                self.assertEqual(kind, "browser")
                self.assertIn("Alex Warren - Ordinary (Lyrics)", answer)
                self.assertNotIn("Choose a result to start playback", answer)
                self.assertEqual(launched[-1][0], "https://www.youtube.com/watch?v=byxFUKxhT3s")

    def test_bare_search_after_open_youtube_searches_youtube_in_place(self):
        server._LAST_BROWSER_SESSION.update(url="https://www.youtube.com/", site="youtube", ts=time.time())
        intent = server.browser_intent("Search Ordinary Music")
        self.assertIsNotNone(intent)
        self.assertEqual(intent["site"], "youtube")
        self.assertIn("youtube.com/results?search_query=Ordinary+Music", intent["url"])
        self.assertTrue(intent["contextual"])

    def test_ordinal_click_first_result_and_video_execute_without_local_memory_dump(self):
        fake_videos = [
            {
                "video_id": "byxFUKxhT3s",
                "title": "Alex Warren - Ordinary (Lyrics)",
                "url": "https://www.youtube.com/watch?v=byxFUKxhT3s",
            },
            {
                "video_id": "u2ah9tWTkmk",
                "title": "Alex Warren - Ordinary (Official Video)",
                "url": "https://www.youtube.com/watch?v=u2ah9tWTkmk",
            },
        ]
        server._LAST_SEARCH_RESULTS.update(site="youtube", query="Ordinary Music", items=fake_videos, ts=time.time())

        for phrase, expected_idx in (
            ("Can you click one first result?", 1),
            ("can you click one first video?", 1),
            ("click the second video", 2),
        ):
            self.assertEqual(bot_computer.parse_ordinal_result_intent(phrase), expected_idx)

        launched = []
        with patch.object(server, "launch_browser", side_effect=lambda u, **kw: (launched.append(u) or "Default")), patch(
            "pc_control.extract_browser_search_context",
            return_value={"hwnd": 101, "pid": 202, "site": "youtube", "query": "Ordinary Music", "title": "Ordinary Music - YouTube"},
        ):
            out1 = server.local_response("Can you click one first result?", {"engine": "direct", "action": "local"})
            self.assertIsNotNone(out1)
            self.assertIn("Playing #1 result", out1[0])
            self.assertNotIn("[Local Memory]", out1[0])
            self.assertEqual(launched[-1], "https://www.youtube.com/watch?v=byxFUKxhT3s")

            out2 = server.local_response("can you click one first video?", {"engine": "direct", "action": "local"})
            self.assertIsNotNone(out2)
            self.assertIn("Playing #1 result", out2[0])
            self.assertNotIn("[Local Memory]", out2[0])

    def test_action_requests_never_dump_local_memory_or_task_history(self):
        self.assertTrue(request_policy.is_action_request("Can you click one first result?"))
        self.assertTrue(request_policy.is_action_request("can you click one first video?"))
        self.assertTrue(request_policy.is_action_request("open, YouTube,"))
        self.assertFalse(request_policy.is_action_request("what is gravity"))
        self.assertFalse(request_policy.is_action_request("can you tell me why the sky is blue"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            data = root / "data"
            (vault / "Atlas Memory" / "Task History").mkdir(parents=True)
            data.mkdir(parents=True)
            (vault / "Atlas Memory" / "Task History" / "2026-09-25.md").write_text(
                "# Atlas task history\n- Request: open youtube\n- Result: video result\n",
                encoding="utf-8",
            )
            ans = task_memory.answer_from_local_memory(data, vault, "Can you click one first video?", bot_id="atlas")
            self.assertIsNone(ans)

    def test_played_that_music_verifies_honestly_instead_of_faking_playback(self):
        server._LAST_SEARCH_RESULTS.update(site="", query="", items=[], ts=0.0)
        with patch("pc_control.extract_browser_search_context", return_value=None), patch(
            "pc_control.list_open_windows", return_value=[{"title": "Notepad", "hwnd": 1, "pid": 1, "active": True}]
        ):
            out = server.local_response("played that music.", {"engine": "direct", "action": "local"})
            self.assertIsNotNone(out)
            self.assertIn("No active music or YouTube video is loaded", out[0])
            self.assertNotEqual(out[0], "Music is playing now.")

    def test_finetuner_rejects_poisoned_hallucinations(self):
        self.assertTrue(llm_finetuner._is_poisoned_example("played that music.", "Music is playing now."))
        self.assertTrue(
            llm_finetuner._is_poisoned_example(
                "Can you click one first result?",
                "[Local Memory]\n• Lesson: task history",
            )
        )
        self.assertTrue(
            llm_finetuner._is_poisoned_example(
                "play ordinary music",
                "Opened YouTube search results using Chrome profile Default. Choose a result to start playback.",
            )
        )
        self.assertFalse(
            llm_finetuner._is_poisoned_example(
                "What is the capital of Japan?",
                '{"kind": "reply", "answer": "The capital of Japan is Tokyo.", "steps": [], "command": "", "memory": ""}',
            )
        )


if __name__ == "__main__":
    unittest.main()
