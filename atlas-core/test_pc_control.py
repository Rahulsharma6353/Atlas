"""Unit tests for Atlas PC control utilities."""
import unittest
from unittest.mock import patch, MagicMock

import pc_control


class TestPcControl(unittest.TestCase):
    def test_allowed_apps_structure(self):
        self.assertIn("notepad", pc_control.ALLOWED_APPS)
        self.assertIn("calc", pc_control.ALLOWED_APPS)
        self.assertIn("explorer", pc_control.ALLOWED_APPS)
        self.assertIn("vscode", pc_control.ALLOWED_APPS)

    def test_launch_unknown_app(self):
        msg, ok = pc_control.launch_app("random_malware_unknown")
        self.assertFalse(ok)
        self.assertIn("Unknown app", msg)

    @patch("subprocess.Popen")
    def test_launch_allowed_app(self, mock_popen):
        msg, ok = pc_control.launch_app("notepad")
        self.assertTrue(ok)
        self.assertIn("Launched notepad", msg)
        mock_popen.assert_called_once()

    @patch("subprocess.run")
    def test_minimize_all_windows(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0)
        msg, ok = pc_control.minimize_all_windows()
        self.assertTrue(ok)
        self.assertEqual(msg, "Minimized all windows.")

    @patch("subprocess.run")
    def test_get_clipboard_text(self, mock_run):
        mock_run.return_value = MagicMock(stdout="Hello Atlas\n", returncode=0)
        text = pc_control.get_clipboard_text()
        self.assertEqual(text, "Hello Atlas")

    @patch("subprocess.Popen")
    def test_set_clipboard_text(self, mock_popen):
        mock_proc = MagicMock()
        mock_proc.communicate.return_value = ("", "")
        mock_popen.return_value = mock_proc
        msg, ok = pc_control.set_clipboard_text("Test clipboard")
        self.assertTrue(ok)
        self.assertEqual(msg, "Copied to clipboard.")


if __name__ == "__main__":
    unittest.main()
