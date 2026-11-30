"""Unit & integration tests for Atlas Computer-Use, WinRT OCR, Set-of-Marks, Safety Gate, Operator & MCP."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

import atlas_pc_mcp
import computer_use
import pc_control


class ComputerUseTests(unittest.TestCase):
    def test_windows_winrt_ocr_extracts_text_and_coordinates(self):
        img = Image.new("RGB", (720, 180), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 28)
        except Exception:
            font = ImageFont.load_default()
        draw.text((40, 50), "Atlas Operator Mark Test", fill=(10, 10, 10), font=font)
        res = computer_use.run_windows_ocr(image=img, origin=(100, 200))
        self.assertTrue(res["ok"])
        self.assertIn("Atlas", res["text"])
        self.assertGreaterEqual(len(res["lines"]), 1)
        first = res["lines"][0]
        # Coordinates must include the monitor origin offset (100, 200)
        self.assertGreaterEqual(first["x"], 120)
        self.assertGreaterEqual(first["y"], 220)
        self.assertGreater(first["cx"], first["x"])

    def test_som_badge_rendering_and_safety_tiers(self):
        img = Image.new("RGB", (640, 360), (20, 24, 32))
        marks = [
            {"id": 1, "source": "uia", "kind": "button", "label": "Search", "x": 120, "y": 80, "bounds": [80, 60, 160, 100], "is_password": False},
            {"id": 2, "source": "ocr", "kind": "text", "label": "Buy Now", "x": 300, "y": 180, "bounds": [250, 160, 350, 200], "is_password": False},
        ]
        url = computer_use._render_som_jpeg(img, [0, 0, 640, 360], marks, max_width=640)
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))

        # Green action
        self.assertEqual(computer_use.classify_pc_action("click_mark", "Search")[0], "green")
        # Yellow action (high-impact checkout/payment button)
        self.assertEqual(computer_use.classify_pc_action("click_mark", "Buy Now")[0], "yellow")
        # Red action (typing into password field or destructive command)
        self.assertEqual(computer_use.classify_pc_action("type_mark", "Password", "secret", is_password=True)[0], "red")
        self.assertEqual(computer_use.classify_pc_action("type", "", "format C:")[0], "red")

    def test_closed_loop_operator_and_yellow_approval(self):
        op = computer_use.ComputerUseOperator()
        fake_obs = {
            "ok": True, "at": time.time(), "elapsed_ms": 20, "bounds": [0, 0, 1920, 1080],
            "width": 1920, "height": 1080, "active_window": "Test App",
            "open_windows": [{"title": "Test App", "active": True, "minimized": False}],
            "marks": [{"id": 1, "source": "uia", "kind": "button", "label": "Buy Now", "x": 200, "y": 200, "bounds": [180, 180, 220, 220], "is_password": False}],
            "mark_count": 1, "ocr_text": "Buy Now", "som_image_url": "",
        }
        with computer_use._OBS_LOCK:
            computer_use._LAST_OBS.update(fake_obs, mark_map={1: fake_obs["marks"][0]})

        calls = {"n": 0}

        def fake_llm(_sys, _state, _obs):
            calls["n"] += 1
            if calls["n"] == 1:
                return '{"thought":"Click Buy Now","action":"click_mark","mark":1}'
            return '{"thought":"Finished","action":"done","summary":"Purchase button clicked after approval."}'

        with patch.object(computer_use, "observe_screen_som", return_value=fake_obs), \
             patch.object(pc_control, "is_failsafe_triggered", return_value=False), \
             patch.object(pc_control, "click_at", return_value=("Clicked left at (200, 200).", True)):
            op.start_goal("Click Buy Now", max_steps=4, llm_completer=fake_llm)
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline and op.snapshot()["state"] != "awaiting_approval":
                time.sleep(0.05)
            self.assertEqual(op.snapshot()["state"], "awaiting_approval")
            op.approve(True)
            while time.monotonic() < deadline and op.snapshot()["state"] not in ("completed", "failed", "stopped"):
                time.sleep(0.05)
            snap = op.snapshot()
            self.assertEqual(snap["state"], "completed")
            self.assertEqual(snap["step_count"], 1)
            self.assertIn("approval", snap["summary"].lower())

    def test_macro_save_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            macro = computer_use.save_recorded_macro(data_dir, "Demo Workflow", steps=[{"action": "wait", "seconds": 0.2}])
            self.assertEqual(macro["name"], "Demo Workflow")
            self.assertEqual(len(computer_use.list_macros(data_dir)), 1)
            with patch.object(pc_control, "is_failsafe_triggered", return_value=False):
                rep = computer_use.replay_macro(data_dir, "Demo Workflow")
            self.assertTrue(rep["ok"])

    def test_pc_control_windows_and_hotkeys(self):
        self.assertEqual(pc_control._translate_hotkey("ctrl+s"), "^s")
        self.assertEqual(pc_control._translate_hotkey("alt+tab"), "%{TAB}")
        self.assertEqual(pc_control._translate_hotkey("Enter"), "{ENTER}")
        wins = pc_control.list_open_windows()
        self.assertIsInstance(wins, list)

    def test_mcp_server_json_rpc_protocol(self):
        init_resp = atlas_pc_mcp.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "atlas-pc-operator")
        list_resp = atlas_pc_mcp.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = [t["name"] for t in list_resp["result"]["tools"]]
        self.assertIn("screen_observe_som", tool_names)
        self.assertIn("screen_ocr", tool_names)
        self.assertIn("pc_click_mark", tool_names)
        self.assertIn("pc_launch_app", tool_names)


if __name__ == "__main__":
    unittest.main()
