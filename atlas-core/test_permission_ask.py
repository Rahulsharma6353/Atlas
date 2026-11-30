"""Permission asks follow the switch that is off, and allowlist refusals stay refusals."""
import unittest
from unittest.mock import patch

from server import permission_key, permission_response_for


OFF = {"system_control_enabled": False, "browser_launch_enabled": False, "screen_access_enabled": False, "self_modification_enabled": False}


class PermissionAskTests(unittest.TestCase):
    def test_system_before_browser_when_both_are_off(self):
        self.assertEqual(permission_key("Enable browser and system control in Settings first", OFF), "system_control_enabled")

    def test_browser_when_system_is_already_on(self):
        settings = dict(OFF, system_control_enabled=True)
        self.assertEqual(permission_key("Enable browser and system control in Settings first", settings), "browser_launch_enabled")
        self.assertEqual(permission_key("Computer launching is off in Atlas Settings.", settings), "browser_launch_enabled")
        self.assertEqual(permission_key("Computer launching is off in Atlas Settings.", OFF), "system_control_enabled")

    def test_screen_and_code_changes(self):
        self.assertEqual(permission_key("Screen access is off in Atlas Settings.", OFF), "screen_access_enabled")
        self.assertEqual(permission_key("Code changes are off. Enable the switch.", OFF), "self_modification_enabled")

    def test_allowlist_and_ordinary_text_are_not_asks(self):
        self.assertIsNone(permission_key("This app is outside the System control list in Settings", OFF))
        self.assertIsNone(permission_response_for("Open the browser please", "open the browser"))
        with patch("server.read_json_file", return_value=OFF):
            blocked = permission_response_for("System control is off in Atlas Settings.", "open notepad")
        self.assertEqual(blocked["permission_request"]["key"], "system_control_enabled")
        self.assertNotIn("notepad", blocked["answer"])


if __name__ == "__main__":
    unittest.main()
