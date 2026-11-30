import importlib.util
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "validate_repo.py"
spec = importlib.util.spec_from_file_location("atlas_validate_repo", MODULE_PATH)
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)
pattern = validator.SECRET_PATTERNS["assigned secret"]


class AssignedSecretPatternTests(unittest.TestCase):
    def test_detects_quoted_literal_secret(self):
        self.assertIsNotNone(pattern.search('api_key="abcdefghijklmnopqrstuvwxyz123456"'))

    def test_ignores_function_based_secret_resolution(self):
        self.assertIsNone(pattern.search("api_key=resolve_elevenlabs_key()"))

    def test_clean_generic_text_has_no_personal_data(self):
        self.assertFalse(validator.contains_personal_data("Atlas AI Desktop OS generic user profile"))


if __name__ == "__main__":
    unittest.main()
