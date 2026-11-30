import json
import unittest
from unittest.mock import patch
from llm_brain import parse_plan
import server

class BrainTests(unittest.TestCase):
    def test_browser_context_is_not_a_desktop_app(self):
        plan=parse_plan(json.dumps({"kind":"task","steps":[{"action":"open","target":"https://example.com","app":"browser"}]}))
        self.assertEqual(plan["steps"][0]["app"],"")
    def test_reply_cannot_execute(self):
        with self.assertRaises(ValueError):
            parse_plan(json.dumps({"kind":"reply","answer":"done","steps":[{"action":"click","target":"Delete"}]}))
    def test_shell_plan_rejected(self):
        with self.assertRaises(ValueError):
            parse_plan(json.dumps({"kind":"task","steps":[{"action":"shell","target":"remove"}]}))
    def test_new_conversation_uses_llm_not_teacher_or_jev(self):
        plan={"kind":"reply","answer":"Gravity is a force.","steps":[],"command":"","memory":""}
        with patch.object(server,"make_llm_plan",return_value=plan) as llm, patch.object(server,"record_activity"), patch.object(server,"decide_execution",side_effect=AssertionError("conversation routed to executor")), patch.object(server,"teach_unknown",side_effect=AssertionError("unexpected teacher")):
            result=server.chat("can you tell me what gravity is")
            llm.assert_called_once()
            self.assertEqual(result["routing"]["engine"],"llm")
    def test_task_handoff_uses_jev_and_bounded_tools(self):
        plan={"kind":"task","answer":"Starting","steps":[{"action":"open","target":"https://example.com"}],"command":"","memory":""}
        with patch.object(server,"make_llm_plan",return_value=plan),patch.object(server,"decide_execution",return_value="jev") as executor,patch.object(server.BROWSER_ACTIONS,"submit",return_value={"state":"queued"}) as submit,patch.object(server,"record_activity"),patch.object(server,"read_json_file",return_value={}):
            result=server.chat("open example.com and click More information")
            executor.assert_called_once()
            submit.assert_called_once()
            self.assertEqual(result["routing"]["executor"],"jev")
    def test_rejected_plan_does_not_execute(self):
        plan={"kind":"task","answer":"Starting","steps":[{"action":"click","target":"Delete"}],"command":"","memory":""}
        with patch.object(server,"make_llm_plan",return_value=plan),patch.object(server,"decide_execution",return_value=None),patch.object(server.BROWSER_ACTIONS,"submit",side_effect=AssertionError("executed rejected plan")),patch.object(server,"record_activity"),patch.object(server,"read_json_file",return_value={}):
            self.assertIn("Nothing was changed",server.chat("tell me about deletion")["answer"])
