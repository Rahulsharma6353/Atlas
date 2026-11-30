import unittest
import tempfile
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock

import reminders
import server


class RemindersTests(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp())
        self.data_dir = self.test_dir / "data"
        self.data_dir.mkdir(parents=True)
        self.vault_dir = self.test_dir / "Vault"
        self.vault_dir.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_parse_reminder_text_relative(self):
        ref_time = datetime(2026, 10, 8, 10, 0, 0)
        
        # Leading "in X minutes"
        text, due = reminders.parse_reminder_text("remind me in 15 minutes to take a walk", now=ref_time)
        self.assertEqual(text, "take a walk")
        self.assertEqual(due, ref_time + timedelta(minutes=15))

        # Trailing "in X hours"
        text, due = reminders.parse_reminder_text("remind me to check oven in 2 hours", now=ref_time)
        self.assertEqual(text, "check oven")
        self.assertEqual(due, ref_time + timedelta(hours=2))

        # "in X seconds"
        text, due = reminders.parse_reminder_text("set a reminder to stretch in 30 seconds", now=ref_time)
        self.assertEqual(text, "stretch")
        self.assertEqual(due, ref_time + timedelta(seconds=30))

    def test_parse_reminder_text_absolute(self):
        ref_time = datetime(2026, 10, 8, 10, 0, 0)

        # "at 5pm to call doctor"
        text, due = reminders.parse_reminder_text("remind me at 5pm to call doctor", now=ref_time)
        self.assertEqual(text, "call doctor")
        self.assertEqual(due, datetime(2026, 10, 8, 17, 0, 0))

        # "to submit paper at 11:30 am"
        text, due = reminders.parse_reminder_text("remind me to submit paper at 11:30 am", now=ref_time)
        self.assertEqual(text, "submit paper")
        self.assertEqual(due, datetime(2026, 10, 8, 11, 30, 0))

        # Time earlier today -> rolls over to tomorrow
        text, due = reminders.parse_reminder_text("remind me at 8am to wake up", now=ref_time)
        self.assertEqual(text, "wake up")
        self.assertEqual(due, datetime(2026, 10, 9, 8, 0, 0))

        # Explicit "tomorrow"
        text, due = reminders.parse_reminder_text("remind me tomorrow at 9am to review pull request", now=ref_time)
        self.assertEqual(text, "review pull request")
        self.assertEqual(due, datetime(2026, 10, 9, 9, 0, 0))

    def test_reminder_crud(self):
        due = datetime.now() + timedelta(minutes=10)
        item = reminders.add_reminder(self.data_dir, "Buy coffee", due)
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["text"], "Buy coffee")

        # List pending
        pending = reminders.list_reminders(self.data_dir, status="pending")
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["id"], item["id"])

        # Cancel reminder
        cancelled = reminders.cancel_reminder(self.data_dir, "coffee")
        self.assertTrue(cancelled)

        pending_after = reminders.list_reminders(self.data_dir, status="pending")
        self.assertEqual(len(pending_after), 0)

    def test_get_due_reminders(self):
        past_time = datetime.now() - timedelta(minutes=5)
        future_time = datetime.now() + timedelta(minutes=10)

        item_past = reminders.add_reminder(self.data_dir, "Past task", past_time)
        item_future = reminders.add_reminder(self.data_dir, "Future task", future_time)

        due = reminders.get_due_reminders(self.data_dir)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["id"], item_past["id"])

        # Check status was updated to completed
        all_reminders = reminders.list_reminders(self.data_dir, status="all")
        for r in all_reminders:
            if r["id"] == item_past["id"]:
                self.assertEqual(r["status"], "completed")
            elif r["id"] == item_future["id"]:
                self.assertEqual(r["status"], "pending")

    def test_server_local_response_reminders_and_briefing(self):
        with patch.object(server, "DATA", self.data_dir), patch.object(server, "VAULT", self.vault_dir):
            # Create reminder via local_response
            resp, kind = server.local_response("remind me in 30 minutes to drink water", {})
            self.assertEqual(kind, "reminders")
            self.assertIn("drink water", resp)

            # Query reminders
            resp, kind = server.local_response("what are my reminders", {})
            self.assertEqual(kind, "reminders")
            self.assertIn("drink water", resp)

            # Briefing
            resp, kind = server.local_response("brief me", {})
            self.assertEqual(kind, "briefing")
            self.assertIn("briefing", resp.lower())
            self.assertIn("drink water", resp)

            # Cancel reminder
            resp, kind = server.local_response("cancel reminder drink water", {})
            self.assertEqual(kind, "reminders")
            self.assertIn("Cancelled", resp)

            # Query reminders after cancellation
            resp, kind = server.local_response("show reminders", {})
            self.assertEqual(kind, "reminders")
            self.assertIn("no pending reminders", resp.lower())

    def test_proactive_island_event_and_morning_briefing(self):
        past_time = datetime.now() - timedelta(minutes=2)
        reminders.add_reminder(self.data_dir, "Stand up and stretch", past_time)
        fired = []
        with patch.object(reminders, "trigger_toast"):
            due = reminders.trigger_due_reminders(self.data_dir, on_due=lambda r: fired.append(r["text"]))
        self.assertEqual(len(due), 1)
        self.assertEqual(fired, ["Stand up and stretch"])
        island_event = self.data_dir / "island-event.json"
        self.assertTrue(island_event.exists())
        self.assertIn("Reminder: Stand up and stretch", island_event.read_text(encoding="utf-8"))

        # First morning briefing fires once per day
        first = reminders.check_first_morning_briefing(self.vault_dir, self.data_dir)
        self.assertIsNotNone(first)
        second = reminders.check_first_morning_briefing(self.vault_dir, self.data_dir)
        self.assertIsNone(second)

    def test_focus_mode_and_daily_wrapup_routines(self):
        with patch.object(server, "DATA", self.data_dir), patch.object(server, "VAULT", self.vault_dir), \
             patch("pc_control.minimize_all_windows", return_value=("Minimized all windows.", True)):
            resp, kind = server.local_response("start focus mode for 25 minutes", {})
            self.assertEqual(kind, "routine")
            self.assertIn("25 minutes", resp)
            pending = reminders.list_reminders(self.data_dir, status="pending")
            self.assertEqual(len(pending), 1)

            resp_stop, kind_stop = server.local_response("stop focus mode", {})
            self.assertEqual(kind_stop, "routine")
            self.assertEqual(len(reminders.list_reminders(self.data_dir, status="pending")), 0)

            wrap_resp, wrap_kind = server.local_response("wrap up work", {})
            self.assertEqual(wrap_kind, "routine")
            self.assertIn("End-of-Day Wrap-Up", wrap_resp)
            summaries = list((self.vault_dir / "Atlas Memory" / "Daily Summaries").glob("*.md"))
            self.assertEqual(len(summaries), 1)


if __name__ == "__main__":
    unittest.main()

