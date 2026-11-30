import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bot_api import BotApi
from bot_registry import BotDefinition
import bot_planner


CATALOG = {
    'atlas': {
        'id': 'atlas',
        'name': 'Atlas',
        'role': 'main_manager',
        'manager': None,
        'responsibilities': ['personal assistant', 'coordination'],
        'instructions': '',
    },
    'axl-3': {
        'id': 'axl-3',
        'name': 'AXL',
        'role': 'automation_agent',
        'manager': 'atlas',
        'responsibilities': ['SOPs', 'automation workflows'],
        'instructions': '',
    },
}


class GroupChatTargetingTests(unittest.TestCase):
    def test_single_bot_address_axl_id_and_name(self):
        parts = ['atlas', 'axl-3']
        self.assertEqual(BotApi.select_room_responders('axl tell me what you do', parts, CATALOG), ['axl-3'])
        self.assertEqual(BotApi.select_room_responders('AXL, what can you do?', parts, CATALOG), ['axl-3'])
        self.assertEqual(BotApi.select_room_responders('Hey @axl what are your skills?', parts, CATALOG), ['axl-3'])

    def test_single_bot_address_excel_voice_alias(self):
        parts = ['atlas', 'axl-3']
        self.assertEqual(BotApi.select_room_responders('Excel, what can you do?', parts, CATALOG), ['axl-3'])
        self.assertEqual(BotApi.select_room_responders("I'm asking to Excel, what can you do?", parts, CATALOG), ['axl-3'])
        self.assertEqual(BotApi.select_room_responders('hey axel help me automate this', parts, CATALOG), ['axl-3'])

    def test_single_bot_address_atlas_only(self):
        parts = ['atlas', 'axl-3']
        self.assertEqual(BotApi.select_room_responders('Atlas, what is my schedule today?', parts, CATALOG), ['atlas'])
        self.assertEqual(BotApi.select_room_responders('Atlas, what does AXL do?', parts, CATALOG), ['atlas'])
        self.assertEqual(BotApi.select_room_responders('ask Atlas what AXL handles', parts, CATALOG), ['atlas'])

    def test_multi_bot_and_broadcast_queries(self):
        parts = ['atlas', 'axl-3']
        self.assertEqual(BotApi.select_room_responders('say hi each other', parts, CATALOG), ['atlas', 'axl-3'])
        self.assertEqual(BotApi.select_room_responders('Hello everyone!', parts, CATALOG), ['atlas', 'axl-3'])
        self.assertEqual(BotApi.select_room_responders('Atlas and AXL, introduce yourselves', parts, CATALOG), ['atlas', 'axl-3'])
        self.assertEqual(BotApi.select_room_responders('say hi to Atlas and Excel', parts, CATALOG), ['atlas', 'axl-3'])

    def test_strip_leading_vocative(self):
        aliases = BotApi._participant_aliases(['atlas', 'axl-3'], CATALOG)['axl-3']
        self.assertEqual(BotApi._strip_leading_vocative('AXL, what can you do?', aliases), 'what can you do?')
        self.assertEqual(BotApi._strip_leading_vocative('Hey Excel open youtube', aliases), 'open youtube')

    def test_non_atlas_planner_persona_override(self):
        bots = {
            'atlas': BotDefinition('atlas', 'Atlas', None, 'main_manager', ('manage',), '', 0),
            'axl-3': BotDefinition('axl-3', 'AXL', 'atlas', 'automation_agent', ('SOPs',), '', 1),
        }
        bot_planner.configure_bots(bots)
        captured = {}
        import server
        orig = server.make_llm_plan
        try:
            def fake_plan(message, conversation=None, *, prompt=None, **kw):
                captured['prompt'] = prompt
                return {'kind': 'reply', 'answer': 'I am AXL.', 'steps': [], 'command': '', 'memory': '', 'image': {}}
            server.make_llm_plan = fake_plan
            res = bot_planner.plan_for_bot('axl-3', 'what can you do?', [])
            self.assertEqual(res['answer'], 'I am AXL.')
            self.assertIn('Your name is AXL (id=axl-3), NOT Atlas', captured['prompt'])
            self.assertNotIn("You are Atlas's primary intelligence.", captured['prompt'])
        finally:
            server.make_llm_plan = orig


if __name__ == '__main__':
    unittest.main()
