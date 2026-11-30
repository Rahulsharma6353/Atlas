import json
import tempfile
import unittest
from pathlib import Path

from recovery import checkpoint, mark_validated, recent_validated_backup, restore, validate


class RecoveryTests(unittest.TestCase):
    def test_invalid_code_restores_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            core = root / "atlas-core"
            hud = root / "atlas-dashboard"
            core.mkdir()
            hud.mkdir()
            source = core / "server.py"
            source.write_text("value = 1\n", encoding="utf-8")
            (hud / "index.html").write_text("<html><script>const a = 1;</script></html>", encoding="utf-8")
            backup = checkpoint(root)
            source.write_text("value = (\n", encoding="utf-8")
            with self.assertRaises(Exception):
                validate(root)
            self.assertEqual(restore(root, backup), 1 + 1)
            validate(root)
            self.assertEqual(source.read_text(encoding="utf-8"), "value = 1\n")

    def test_only_recent_validated_checkpoint_is_eligible(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "atlas-core").mkdir()
            (root / "atlas-dashboard").mkdir()
            (root / "atlas-core" / "server.py").write_text("pass\n", encoding="utf-8")
            (root / "atlas-dashboard" / "index.html").write_text("</html>", encoding="utf-8")
            backup = checkpoint(root)
            self.assertIsNone(recent_validated_backup(root))
            mark_validated(backup)
            self.assertEqual(recent_validated_backup(root), backup)
            manifest = backup / "manifest.json"
            content = json.loads(manifest.read_text(encoding="utf-8"))
            content["validated_at"] = 0
            manifest.write_text(json.dumps(content), encoding="utf-8")
            self.assertIsNone(recent_validated_backup(root))


if __name__ == "__main__":
    unittest.main()
