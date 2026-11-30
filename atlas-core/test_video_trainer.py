import unittest
import tempfile
import shutil
from pathlib import Path
from unittest.mock import patch, MagicMock

import video_trainer
import server


class VideoTrainerTests(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp())
        self.data_dir = self.test_dir / "data"
        self.data_dir.mkdir(parents=True)
        self.queue_file = self.data_dir / "training_queue.json"

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_queue_management(self):
        with patch.object(video_trainer, "QUEUE_FILE", self.queue_file):
            self.assertEqual(video_trainer.load_queue(), [])
            video_trainer.queue_target("creator", "Alex Hormozi", limit=2)
            video_trainer.queue_target("skill", "negotiation", limit=3)
            
            queue = video_trainer.load_queue()
            self.assertEqual(len(queue), 2)
            self.assertEqual(queue[0]["type"], "creator")
            self.assertEqual(queue[0]["value"], "Alex Hormozi")
            self.assertEqual(queue[1]["type"], "skill")
            self.assertEqual(queue[1]["value"], "negotiation")

    def test_status_structure(self):
        st = video_trainer.get_status()
        self.assertIn("running", st)
        self.assertIn("total_distilled_videos", st)
        self.assertIn("channels_tracked", st)
        self.assertIn("top_channels", st)

    def test_server_local_response_video_training_commands(self):
        with patch.object(video_trainer, "QUEUE_FILE", self.queue_file):
            # Training status
            resp, kind = server.local_response("training status", {})
            self.assertEqual(kind, "training")
            self.assertIn("Training Status", resp)

            # Train on creator
            resp, kind = server.local_response("train on alex hormozi", {})
            self.assertEqual(kind, "training")
            self.assertIn("alex hormozi", resp.lower())

            # Train skill
            resp, kind = server.local_response("train skill copywriting", {})
            self.assertEqual(kind, "training")
            self.assertIn("copywriting", resp.lower())

            # Stop training
            resp, kind = server.local_response("stop training", {})
            self.assertEqual(kind, "training")
            self.assertIn("paused", resp.lower())


if __name__ == "__main__":
    unittest.main()
