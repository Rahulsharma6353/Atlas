"""Unit tests for Atlas continuous learner module."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from continuous_learner import ContinuousLearner, CURRICULUM


class TestContinuousLearner(unittest.TestCase):
    def setUp(self):
        self.temp_vault = tempfile.TemporaryDirectory()
        self.temp_data = tempfile.TemporaryDirectory()
        self.vault_path = Path(self.temp_vault.name)
        self.data_path = Path(self.temp_data.name)
        self.learner = ContinuousLearner(self.vault_path, self.data_path)

    def tearDown(self):
        self.learner.stop()
        self.temp_vault.cleanup()
        self.temp_data.cleanup()

    def test_curriculum_integrity(self):
        self.assertGreaterEqual(len(CURRICULUM), 8)
        for item in CURRICULUM:
            self.assertIn("category", item)
            self.assertIn("title", item)
            self.assertIn("query", item)
            self.assertIn("key_concepts", item)
            self.assertGreater(len(item["key_concepts"]), 2)

    def test_initial_state(self):
        st = self.learner.get_status()
        self.assertFalse(st["running"])
        self.assertEqual(st["completed_count"], 0)

    @patch("web_research.search_duckduckgo")
    def test_single_curriculum_distillation(self, mock_search):
        mock_search.return_value = [
            {"title": "Hormozi Offers", "url": "https://example.com/offers", "snippet": "Make people feel stupid saying no."}
        ]
        # Simulate processing one item manually
        item = CURRICULUM[0]
        target_dir = self.vault_path / "Atlas" / "Knowledge" / item["category"]
        target_dir.mkdir(parents=True, exist_ok=True)
        file_path = target_dir / f"{item['title']}.md"
        file_path.write_text("# Distilled Note", encoding="utf-8")

        self.learner._log_to_memory(item["title"], item["category"], file_path)

        log_file = self.vault_path / "Atlas" / "Atlas Memory" / "Learning Log.md"
        self.assertTrue(log_file.exists())
        content = log_file.read_text(encoding="utf-8")
        self.assertIn("Learned", content)
        self.assertIn(item["title"], content)

    def test_start_and_stop_lifecycle(self):
        msg = self.learner.start()
        self.assertIn("started", msg)
        st = self.learner.get_status()
        self.assertTrue(st["running"])

        msg_stop = self.learner.stop()
        self.assertIn("stopped", msg_stop)
        st2 = self.learner.get_status()
        self.assertFalse(st2["running"])


if __name__ == "__main__":
    unittest.main()
