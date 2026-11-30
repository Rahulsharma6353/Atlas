import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

PLUGIN_API = Path(r"D:\Atlas\home\plugins\atlas-core\dashboard\plugin_api.py")


def load_plugin_api():
    spec = importlib.util.spec_from_file_location("atlas_core_plugin_api", PLUGIN_API)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AtlasCoreHermesPluginTests(unittest.TestCase):
    def test_plugin_api_exposes_complete_dashboard_routes(self):
        module = load_plugin_api()
        paths = {route.path for route in module.router.routes}
        self.assertTrue({
            "/ui/",
            "/voice-assistant.mjs",
            "/wake-word.mjs",
            "/health",
            "/history",
            "/chat",
            "/tts",
            "/stt",
        }.issubset(paths))

    def test_chat_route_uses_atlas_core_without_starting_a_server(self):
        module = load_plugin_api()
        expected = {"answer": "Paris.", "session_id": "atlas_dashboard_voice"}
        with patch.object(module.core, "ask_shared_session", return_value=expected) as ask:
            result = module.chat({"message": "Capital of France?", "language": "English"})
        self.assertEqual(result, expected)
        ask.assert_called_once_with("Capital of France?", "English")

    def test_embedded_ui_forwards_parent_dashboard_auth(self):
        module = load_plugin_api()
        response = module.ui()
        html = response.body.decode("utf-8")
        self.assertIn("X-Hermes-Session-Token", html)
        self.assertIn("window.parent.__HERMES_SESSION_TOKEN__", html)


if __name__ == "__main__":
    unittest.main()
