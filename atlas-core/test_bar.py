"""The screen bar switch writes one field and leaves the rest of the bar config."""
import json
import tempfile
import unittest
from pathlib import Path

from server import bar_config


class BarConfigTests(unittest.TestCase):
    def test_missing_means_on_and_other_keys_stay(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "island-config.json"
            path.write_text(json.dumps({"hotkey": "Control+Alt+A", "keepVisible": False}), encoding="utf-8")
            self.assertEqual(bar_config(path=path), {"enabled": True})
            self.assertEqual(bar_config(False, path), {"enabled": False})
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["hotkey"], "Control+Alt+A")
            self.assertIs(saved["keepVisible"], False)
            self.assertIs(saved["enabled"], False)
            with self.assertRaises(ValueError):
                bar_config("no", path)


if __name__ == "__main__":
    unittest.main()
