import tempfile
import unittest
from pathlib import Path

import antigravity_link as ag


class AntigravityLinkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.launched = []
        ag._LAST.update(path="", at=0.0)

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, folder):
        self.launched.append(str(folder))
        return "Antigravity IDE"

    def run_handle(self, message, **settings):
        return ag.handle(message, settings, self.root, self.root, launcher=self.fake)

    def test_intent_detection(self):
        for text in ("build a landing page with Antigravity", "use Antigravity to write a todo app",
                     "Atlas, make a snake game using anti gravity", "open the calculator project in Antigravity",
                     "ask antigravity to create a CLI tool"):
            self.assertTrue(ag.is_request(text), text)
        for text in ("what is antigravity", "tell me about antigravity physics", "build a landing page", "open chrome", "hello"):
            self.assertFalse(ag.is_request(text), text)

    def test_task_extraction(self):
        self.assertEqual(ag.extract_task("Atlas, build a landing page with Antigravity"), "build a landing page")
        self.assertEqual(ag.extract_task("use Antigravity to write a todo app"), "write a todo app")
        self.assertEqual(ag.extract_task("please make a snake game using anti gravity."), "make a snake game")

    def test_slug(self):
        self.assertEqual(ag.slugify("build a landing page for my bakery"), "landing-page-bakery")
        self.assertTrue(ag.slugify("??").startswith("project-"))

    def test_off_by_default(self):
        result = self.run_handle("build a landing page with Antigravity")
        self.assertIn("link is off", result["answer"])
        self.assertEqual(self.launched, [])
        self.assertFalse((self.root / "projects").exists())

    def test_non_request_is_ignored(self):
        self.assertIsNone(self.run_handle("what is antigravity", antigravity_link_enabled=True))

    def test_enabled_creates_folder_brief_and_launches(self):
        result = self.run_handle("Atlas, build a landing page with Antigravity", antigravity_link_enabled=True)
        self.assertEqual(result["routing"]["state"], "opened")
        folder = Path(result["routing"]["folder"])
        self.assertEqual(folder.parent, self.root / "projects")
        for name in ("ANTIGRAVITY_TASK.md", "AGENTS.md", ".agents/rules/atlas.md"):
            self.assertTrue((folder / name).is_file(), name)
        task = (folder / "ANTIGRAVITY_TASK.md").read_text(encoding="utf-8")
        self.assertIn("build a landing page", task)
        self.assertIn("Ask the user before any destructive", task)
        self.assertEqual(self.launched, [str(folder)])
        self.assertIn("Opened Antigravity IDE", result["answer"])
        self.assertTrue((self.root / "antigravity-last.json").exists())

    def test_secret_in_request_is_scrubbed(self):
        fake_tok = "sk-" + ("abcd" * 5) + "1234"
        result = self.run_handle(f"build an app with Antigravity using api_key={fake_tok}", antigravity_link_enabled=True)
        folder = Path(result["routing"]["folder"])
        text = (folder / "ANTIGRAVITY_TASK.md").read_text(encoding="utf-8")
        self.assertNotIn("abcdabcd", text)

    def test_existing_folder_is_not_overwritten(self):
        first = self.run_handle("build a landing page with Antigravity", antigravity_link_enabled=True)
        ag._LAST.update(path="", at=0.0)
        second = self.run_handle("build a landing page with Antigravity", antigravity_link_enabled=True)
        self.assertNotEqual(first["routing"]["folder"], second["routing"]["folder"])

    def test_system_control_off_blocks(self):
        result = self.run_handle("build a landing page with Antigravity", antigravity_link_enabled=True, system_control_enabled=False)
        self.assertEqual(result["routing"]["state"], "blocked")
        self.assertEqual(self.launched, [])

    def test_needs_task(self):
        result = self.run_handle("open Antigravity", antigravity_link_enabled=True)
        self.assertEqual(result["routing"]["state"], "needs-task")
        self.assertEqual(self.launched, [])

    def test_launch_failure_is_reported(self):
        def boom(folder):
            raise RuntimeError("no cli")
        result = ag.handle("build a landing page with Antigravity", {"antigravity_link_enabled": True}, self.root, self.root, launcher=boom)
        self.assertEqual(result["routing"]["state"], "error")
        self.assertIn("couldn't open Antigravity", result["answer"])

    def test_custom_projects_dir(self):
        custom = self.root / "mine"
        result = self.run_handle("build a landing page with Antigravity", antigravity_link_enabled=True, antigravity_projects_dir=str(custom))
        self.assertEqual(Path(result["routing"]["folder"]).parent, custom)

    def test_validate_projects_dir(self):
        self.assertEqual(ag.validate_projects_dir(""), "")
        self.assertEqual(ag.validate_projects_dir("D:\\Atlas\\projects"), "D:\\Atlas\\projects")
        for bad in ("projects", "..\\x", "D:\\a\\..\\b", "\\\\server\\share", "D:\\a|b"):
            with self.assertRaises(ValueError, msg=bad):
                ag.validate_projects_dir(bad)


if __name__ == "__main__":
    unittest.main()
