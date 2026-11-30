import unittest
from unittest.mock import patch
from PIL import Image
from screen_context import capture_screen, local_screen_question

class ScreenTests(unittest.TestCase):
    def test_local_questions_avoid_model_and_report_partial_count(self):
        inventory={"browsers":[{"tabs":3},{"tabs":2},{"tabs":None}],"windows":[{"title":"Editor"}]}
        with patch("screen_context.desktop_inventory",return_value=inventory):
            answer=local_screen_question("tell me how many tab are open in my computer")
            self.assertIn("5 browser tab",answer)
            self.assertIn("incomplete",answer)
            self.assertIn("1 open desktop windows",local_screen_question("how many screens are open in pc"))
            self.assertIsNone(local_screen_question("open youtube"))
            self.assertIn("off",local_screen_question("how many tabs are open",False))

    def test_negative_monitor_coordinates_and_cursor(self):
        with patch("win32api.EnumDisplayMonitors",return_value=[(1,None,(-1280,0,0,720)),(2,None,(0,0,1920,1080))]), patch("win32api.GetMonitorInfo",return_value={"Flags":1}), patch("win32api.GetCursorPos",return_value=(-100,200)), patch("PIL.ImageGrab.grab",return_value=Image.new("RGB",(3200,1080))) as grab:
            frame=capture_screen()
            grab.assert_called_once_with(bbox=(-1280,0,1920,1080),all_screens=True)
            self.assertEqual(frame["cursor"],{"x":-100,"y":200})
            self.assertEqual(len(frame["monitors"]),2)
            self.assertTrue(frame["image"].startswith("data:image/jpeg;base64,"))
            self.assertLessEqual(frame["preview_size"][0],1600)
    def test_unavailable_monitor_rejected(self):
        with patch("win32api.EnumDisplayMonitors",return_value=[(1,None,(0,0,1920,1080))]), patch("win32api.GetMonitorInfo",return_value={"Flags":1}), patch("PIL.ImageGrab.grab") as grab:
            with self.assertRaises(ValueError):
                capture_screen("99")
            grab.assert_not_called()

    def test_screen_queries_detected_and_answered_for_any_bot(self):
        from screen_context import is_screen_query, describe_live_screen
        for q in (
            "what you see on my screen",
            "what do you see on my screen",
            "can you see my screen",
            "tell me what's open right now",
            "which app open",
            "describe my screen",
        ):
            self.assertTrue(is_screen_query(q), f"Expected is_screen_query({q!r}) to be True")
            ans = describe_live_screen(q, enabled=True)
            self.assertTrue("Live screen view" in ans or "I can see your live screen" in ans)
            self.assertIn("Foreground Window", ans)
            self.assertNotIn("don't have a current view", ans.lower())

if __name__=="__main__":
    unittest.main()

