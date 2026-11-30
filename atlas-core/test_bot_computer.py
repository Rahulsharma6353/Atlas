"""Unit tests for per-bot virtual computers (isolated storage, URL normalization, chat commands)."""
from pathlib import Path
import tempfile
import unittest

import bot_computer


class BotComputerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.mgr = bot_computer.BotComputerManager(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def test_url_normalization_and_validation(self):
        self.assertEqual(bot_computer.normalize_url("github"), "https://github.com")
        self.assertEqual(bot_computer.normalize_url("example.com"), "https://example.com")
        self.assertTrue(bot_computer.normalize_url("latest AI news").startswith("https://www.google.com/search?q="))
        with self.assertRaises(ValueError):
            bot_computer.validate_bot_id("../escape")
        with self.assertRaises(ValueError):
            bot_computer.validate_filename("../secret.txt")

    def test_per_bot_isolation_files_and_webview_commands(self):
        self.mgr.write_file("atlas", "brief.md", "# Atlas notes")
        self.mgr.write_file("axl", "script.txt", "AXL only")
        self.assertEqual([f["name"] for f in self.mgr.list_files("atlas")], ["brief.md"])
        self.assertEqual([f["name"] for f in self.mgr.list_files("axl")], ["script.txt"])
        self.assertEqual(self.mgr.read_file("axl", "script.txt")["content"], "AXL only")

        # Simulate live Electron webview sync for AXL
        self.mgr.sync_webview("axl", {"url": "https://github.com", "title": "GitHub", "page_text": "Where software is built"})
        self.assertTrue(self.mgr.has_live_webview("axl"))
        self.assertFalse(self.mgr.has_live_webview("atlas"))

        # Chat command routes into AXL's webview queue
        res = self.mgr.handle_chat_command("axl", "open youtube.com in your computer")
        self.assertIsNotNone(res)
        self.assertTrue(res["open_computer"])
        self.assertEqual(res["bot_computer"]["mode"], "webview")
        self.assertEqual(res["bot_computer"]["queued"]["payload"]["url"], "https://youtube.com")

        # Prompt context includes AXL's own computer state only
        ctx = self.mgr.prompt_context("axl")
        self.assertIn("script.txt", ctx)
        self.assertIn("Where software is built", ctx)
        self.assertNotIn("brief.md", ctx)

    def test_in_place_tab_reuse_and_explicit_new_tab(self):
        # Simulate Atlas Live Browser already open
        self.mgr.sync_webview("atlas", {
            "is_open": True,
            "is_webview": True,
            "tabs": [{"id": "tab-1", "url": "https://www.google.com", "title": "Google"}],
            "active_tab_id": "tab-1",
            "url": "https://www.google.com",
            "title": "Google",
        })
        self.assertTrue(self.mgr.is_browser_open("atlas"))

        # 1. "open YouTube" reuses tab-1 in-place (still 1 tab)
        r1 = self.mgr.handle_chat_command("atlas", "open YouTube")
        self.assertIsNotNone(r1)
        st1 = r1["bot_computer"]["state"]
        self.assertEqual(len(st1["tabs"]), 1)
        self.assertIn("youtube.com", st1["tabs"][0]["url"])

        # 2. "in YouTube, search ordinary music" reuses that exact YouTube tab in-place (still 1 tab)
        r2 = self.mgr.handle_chat_command("atlas", "in YouTube, search ordinary music")
        self.assertIsNotNone(r2)
        st2 = r2["bot_computer"]["state"]
        self.assertEqual(len(st2["tabs"]), 1)
        self.assertIn("youtube.com/results?search_query=ordinary+music", st2["tabs"][0]["url"])

        # 3. "on this, search lofi beats" searches the open YouTube tab in-place (still 1 tab)
        r3 = self.mgr.handle_chat_command("atlas", "on this, search lofi beats")
        self.assertIsNotNone(r3)
        st3 = r3["bot_computer"]["state"]
        self.assertEqual(len(st3["tabs"]), 1)
        self.assertIn("youtube.com/results?search_query=lofi+beats", st3["tabs"][0]["url"])

        # 4. "in new tab open github" explicitly opens a 2nd tab
        r4 = self.mgr.handle_chat_command("atlas", "in new tab open github")
        self.assertIsNotNone(r4)
        st4 = r4["bot_computer"]["state"]
        self.assertEqual(len(st4["tabs"]), 2)
        self.assertIn("github.com", st4["current_url"])

        # 5. Now while on GitHub (tab 2), saying "in YouTube, search jazz" switches back to tab 1 in-place (still 2 tabs!)
        r5 = self.mgr.handle_chat_command("atlas", "in YouTube, search jazz")
        self.assertIsNotNone(r5)
        st5 = r5["bot_computer"]["state"]
        self.assertEqual(len(st5["tabs"]), 2)
        self.assertEqual(st5["active_tab_id"], "tab-1")
        self.assertIn("youtube.com/results?search_query=jazz", st5["tabs"][0]["url"])

        # 6. "connect Gmail" while browser is open uses the open browser directly
        r6 = self.mgr.handle_chat_command("atlas", "connect Gmail")
        self.assertIsNotNone(r6)
        self.assertTrue(r6["open_computer"])
        self.assertTrue(r6["take_control"])
        self.assertEqual(len(r6["bot_computer"]["state"]["tabs"]), 2)


if __name__ == "__main__":
    unittest.main()
