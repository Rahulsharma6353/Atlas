"""Follow-up music requests in the live browser: pronouns, 'on that' tails, named songs, 'play it'."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bot_computer
from bot_computer import clean_media_query, is_play_it_intent, parse_named_song_intent, strip_media_filler


class MediaQueryCleaningTests(unittest.TestCase):
    def test_on_that_tail_is_not_searched_literally(self):
        self.assertEqual(clean_media_query("ap music on that"), "ap music")
        self.assertEqual(clean_media_query("lofi beats in your browser"), "lofi beats")
        self.assertEqual(clean_media_query("lofi beats in your broswer"), "lofi beats")

    def test_pronouns_resolve_to_the_artist_being_discussed(self):
        self.assertEqual(clean_media_query("her music", "A.P. Dhillon"), "A.P. Dhillon songs")
        self.assertEqual(
            clean_media_query("thinking of you her music in your browser", "A.P. Dhillon"),
            "thinking of you A.P. Dhillon",
        )
        self.assertEqual(clean_media_query("thinking of you her music"), "thinking of you")

    def test_named_song_and_play_it_followups(self):
        self.assertEqual(parse_named_song_intent("music name - thinking of you"), "thinking of you")
        self.assertEqual(parse_named_song_intent("the song is Excuses"), "Excuses")
        self.assertEqual(parse_named_song_intent("it's called Brown Munde"), "Brown Munde")
        self.assertIsNone(parse_named_song_intent("why do magnets attract iron"))
        self.assertTrue(is_play_it_intent("then play it"))
        self.assertTrue(is_play_it_intent("open in your broswer and play that music"))
        self.assertFalse(is_play_it_intent("play thinking of you"))
        self.assertEqual(strip_media_filler("ok then search her music on youtube"), "search her music on youtube")


class LiveBrowserFollowupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mgr = bot_computer.BotComputerManager(Path(self.tmp.name)) if hasattr(bot_computer, "BotComputerManager") else bot_computer.manager(Path(self.tmp.name))
        self.navigated = []

        def fake_run_action(bid, action, **_kw):
            self.navigated.append(action.get("url"))
            st = self.mgr._load(bid)
            st["current_url"] = action.get("url") or st.get("current_url")
            self.mgr._save(bid, st)
            return {"ok": True, "url": action.get("url")}

        self.patches = [
            mock.patch.object(self.mgr, "run_action", side_effect=fake_run_action),
            mock.patch.object(self.mgr, "is_browser_open", return_value=True),
            mock.patch.object(
                bot_computer,
                "resolve_youtube_results",
                side_effect=lambda q, limit=5, timeout=4.0: [
                    {"video_id": "abcdefghijk", "title": f"{q} (Official Video)", "url": "https://www.youtube.com/watch?v=abcdefghijk"}
                ],
            ),
        ]
        for p in self.patches:
            p.start()
        st = self.mgr._load("atlas")
        st["current_url"] = "https://www.youtube.com/"
        self.mgr._save("atlas", st)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_full_conversation_plays_the_right_song(self):
        r1 = self.mgr.handle_chat_command("atlas", "search ap music on that")
        self.assertIn("**ap music**", r1["answer"])
        r2 = self.mgr.handle_chat_command("atlas", "ok then search her music on youtube", context_subject="A.P. Dhillon")
        self.assertIn("A.P. Dhillon songs", r2["answer"])
        r3 = self.mgr.handle_chat_command("atlas", "music name - thinking of you")
        self.assertIn("thinking of you A.P. Dhillon", r3["answer"])
        self.assertTrue(r3["answer"].startswith("Playing"))
        r4 = self.mgr.handle_chat_command("atlas", "then play it")
        self.assertTrue(r4["answer"].startswith("Playing"))
        self.assertIn("thinking of you A.P. Dhillon", r4["answer"])


if __name__ == "__main__":
    unittest.main()
