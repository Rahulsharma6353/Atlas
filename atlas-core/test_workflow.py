import tempfile
import time
import unittest
from pathlib import Path
from action_engine import ActionEngine, parse_workflow_request

class WorkflowTests(unittest.TestCase):
    def test_mixed_context(self):
        steps = parse_workflow_request("open example.com then verify text Ready in browser then open notepad then press Tab", lambda s: "https://example.com" if s == "open example.com" else None)
        self.assertEqual([s["action"] for s in steps], ["open", "verify_text", "launch_app", "desktop_press"])
        self.assertEqual(steps[-1]["app"], "notepad")

    def test_failure_skips_later_actions(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = ActionEngine(Path(folder), Path(folder)/"chrome.exe")
            calls=[]
            def execute(step):
                calls.append(step["action"])
                raise RuntimeError("Expected text missing")
            engine._execute=execute
            engine.submit("test", [{"action":"verify_text","target":"Ready"},{"action":"launch_app","target":"notepad"}])
            deadline=time.monotonic()+2
            while engine.snapshot()["state"] in ("queued","running") and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertEqual(calls,["verify_text"])
            self.assertEqual(engine.snapshot()["steps"][1]["state"],"skipped")

    def test_permission_checked_before_each_step(self):
        with tempfile.TemporaryDirectory() as folder:
            engine=ActionEngine(Path(folder),Path(folder)/"chrome.exe")
            engine._settings=lambda: {"system_control_enabled":False}
            engine._execute=lambda step: self.fail("Disabled control executed")
            engine.submit("test",[{"action":"launch_app","target":"notepad"}])
            deadline=time.monotonic()+2
            while engine.snapshot()["state"] in ("queued","running") and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertEqual(engine.snapshot()["state"],"failed")

if __name__ == "__main__":
    unittest.main()
