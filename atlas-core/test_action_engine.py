import tempfile
import time
import unittest
from pathlib import Path

from action_engine import ActionEngine, parse_browser_request, parse_desktop_request
from task_memory import save_procedure, procedure_for


def url_for_message(text):
    return "https://example.com/" if text.lower() == "open example.com" else None


class ActionEngineTests(unittest.TestCase):
    def test_explicit_multistep_browser_request(self):
        self.assertEqual(parse_browser_request("open example.com then click Sign in", url_for_message), [
            {"action": "open", "target": "https://example.com/"},
            {"action": "click", "target": "Sign in"}])
        self.assertIsNone(parse_browser_request("click Delete", url_for_message))
        self.assertEqual(parse_browser_request("click the control to create a design in browser", url_for_message),
                         [{"action": "semantic_click", "target": "create a design"}])

    def test_desktop_request_requires_active_window(self):
        self.assertEqual(parse_desktop_request("click Save in active window"),
                         [{"action": "desktop_click", "target": "Save"}])
        self.assertIsNone(parse_desktop_request("click Save"))

    def test_task_runs_steps_and_reports_result(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = ActionEngine(Path(folder), Path(folder) / "chrome.exe")
            engine._execute = lambda step: "done " + step["target"]
            task = engine.submit("check", [{"action": "click", "target": "Check"}])
            self.assertEqual(task["state"], "queued")
            deadline = time.monotonic() + 2
            while engine.snapshot()["state"] in ("queued", "running") and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(engine.snapshot()["state"], "completed")
            self.assertEqual(engine.snapshot()["steps"][0]["state"], "done")

    def test_invalid_browser_address_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = ActionEngine(Path(folder), Path(folder) / "chrome.exe")
            with self.assertRaises(ValueError):
                engine.submit("bad", [{"action": "open", "target": "file:///secret"}])

    def test_sensitive_click_waits_for_matching_approval(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = ActionEngine(Path(folder), Path(folder) / "chrome.exe")
            engine._execute = lambda step: "clicked"
            engine.submit("delete", [{"action": "click", "target": "Delete account"}])
            deadline = time.monotonic() + 2
            while engine.snapshot()["state"] != "awaiting_approval" and time.monotonic() < deadline:
                time.sleep(0.01)
            snapshot = engine.snapshot()
            self.assertEqual(snapshot["state"], "awaiting_approval")
            with self.assertRaises(ValueError):
                engine.approve("000000" if snapshot["approval_code"] != "000000" else "111111")
            engine.approve(snapshot["approval_code"])
            while engine.snapshot()["state"] in ("awaiting_approval", "running") and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(engine.snapshot()["state"], "completed")

    def test_saved_procedure_excludes_typed_values(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "data"
            vault = Path(folder) / "vault"
            vault.mkdir()
            save_procedure(data, vault, "open work", [{"action": "open", "target": "https://example.com"}])
            self.assertEqual(procedure_for(data, "open work"), [{"action": "open", "target": "https://example.com"}])
            with self.assertRaises(ValueError):
                save_procedure(data, vault, "private", [{"action": "fill", "target": "Password", "value": "secret"}])

    def test_demonstration_records_navigation_and_named_clicks(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = ActionEngine(Path(folder), Path(folder) / "chrome.exe")
            engine.demo = {"state": "recording", "steps": []}
            engine._record_demo("open", "https://example.com/")
            engine._record_demo("click", "Create")
            engine._record_demo("click", "Create")
            engine._record_demo("open", "file:///private")
            self.assertEqual(engine.demo_snapshot()["steps"], [
                {"action": "open", "target": "https://example.com/"},
                {"action": "click", "target": "Create"}])
            engine.demo["state"] = "draft"
            self.assertEqual(engine.discard_demo()["state"], "idle")


if __name__ == "__main__":
    unittest.main()
