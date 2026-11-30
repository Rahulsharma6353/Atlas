"""Plain English requests start the existing tool. Questions do not."""
import unittest

from bot_execution import plain_task_executor
from core_router import literal_launch
from server import planned_followup


class PlainTaskTests(unittest.TestCase):
    def test_polite_open_starts_the_existing_launcher(self):
        self.assertEqual(literal_launch('can you please open youtube?'), ('browser', 'open youtube'))
        self.assertIsNone(literal_launch('can you tell me about youtube'))

    def test_a_request_starts_and_a_question_waits(self):
        self.assertEqual(plain_task_executor('open the downloads folder'), 'core')
        self.assertIsNone(plain_task_executor('what is gravity'))
        self.assertEqual(plain_task_executor('what is gravity', 'jev'), 'jev')

    def test_plain_code_and_file_plans_use_existing_tools(self):
        self.assertEqual(planned_followup('make the title blue', {'kind': 'task', 'command': 'edit atlas'}),
                         ('code', 'modify atlas code: make the title blue'))
        self.assertIsNone(planned_followup('how do I change the title', {'kind': 'task', 'command': 'edit atlas'}))
        self.assertEqual(planned_followup('sort those files', {'kind': 'task', 'command': 'organize my downloads'}),
                         ('tool', 'organize my downloads'))


if __name__ == '__main__':
    unittest.main()
