import unittest
from request_policy import clarification,is_information_question,unsupported_action_reply
class RequestPolicyTests(unittest.TestCase):
    def test_incomplete_questions_clarify(self):
        self.assertIsNotNone(clarification("can you tell me"))
        self.assertEqual(clarification("can you tell me which one"),"Which options are you comparing?")
        self.assertIsNone(clarification("can you tell me what gravity is"))
    def test_complete_questions_get_information(self):
        for text in ["tell me about gravity", "can you tell me why the sky is blue", "which browser is faster"]:
            self.assertTrue(is_information_question(text))
        self.assertFalse(is_information_question("click Save in active window"))
    def test_unknown_action_does_not_claim_teaching_or_execution(self):
        text=unsupported_action_reply("drag a card")
        self.assertIn("Nothing was changed",text)
        self.assertNotIn("saved",text)
        self.assertNotIn("GPT",text)
