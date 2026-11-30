"""Each bot keeps its own lessons and fed knowledge."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_memory import AgentMemory
from bot_knowledge import KnowledgeStore
from bot_planner import configure_bots, configured_bots
from bot_registry import BotDefinition
from core_runtime import CoreRuntime, lesson_alias
from model_contract import ProviderSnapshot
import atlas_context
import server


def _bots():
    return {
        'atlas': BotDefinition('atlas', 'Atlas', None, 'main_manager', ('coordinate',), '', 1),
        'helper': BotDefinition('helper', 'Helper', 'atlas', 'notes', ('notes',), '', 1),
    }


class BotTrainingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.vault = root / 'vault'
        self.data = root / 'data'
        self.vault.mkdir()
        self.data.mkdir()
        self.previous = dict(configured_bots())
        configure_bots(_bots())

    def tearDown(self):
        if 'atlas' in self.previous:
            configure_bots(self.previous)
        self.tmp.cleanup()

    def test_lesson_alias(self):
        self.assertEqual(lesson_alias('learn: be brief'), 'remember: be brief')
        self.assertEqual(lesson_alias('Train: use INR'), 'remember: use INR')
        self.assertEqual(lesson_alias('hello'), 'hello')

    def test_lessons_stay_on_their_bot(self):
        memory = AgentMemory(self.vault, self.data)
        memory.save_lesson('atlas', 'Always answer in one sentence.')
        memory.save_lesson('helper', 'Refunds take 14 days.')
        atlas = memory.recent_lessons('atlas')
        helper = memory.recent_lessons('helper')
        self.assertIn('one sentence', atlas[0]['excerpt'])
        self.assertNotIn('14 days', atlas[0]['excerpt'])
        self.assertIn('14 days', helper[0]['excerpt'])
        self.assertTrue(atlas[0]['path'].startswith('Agents/atlas/'))
        self.assertTrue(helper[0]['path'].startswith('Agents/helper/'))

    def test_context_includes_only_that_bots_lesson(self):
        AgentMemory(self.vault, self.data).save_lesson('atlas', 'Always answer in one sentence.')
        AgentMemory(self.vault, self.data).save_lesson('helper', 'Refunds take 14 days.')
        with patch.object(server, 'VAULT', self.vault), patch.object(server, 'DATA', self.data):
            state = atlas_context.build_context('atlas', 'hello', [], None, [])
        text = state['owned_lessons'][0]['excerpt']
        self.assertIn('one sentence', text)
        self.assertNotIn('14 days', text)

    def test_fed_knowledge_is_private(self):
        store = KnowledgeStore(self.data)
        store.add('helper', {'kind': 'text', 'title': 'Policy', 'text': 'Refund window is 14 days.'})
        self.assertIsNone(store.relevant('atlas', 'refund window', require_match=True))
        found = store.relevant('helper', 'what is the refund window?')
        self.assertIn('14 days', found['items'][0]['excerpt'])

    def test_learn_and_feed_do_not_cross_bots(self):
        snapshot = ProviderSnapshot(1, 'local_only', 'none', 'none', None)
        runtime = CoreRuntime(provider_snapshot=snapshot, memory_search=lambda bot, query: [])
        with patch.object(server, 'DATA', self.data), patch.object(server, 'VAULT', self.vault):
            learned = runtime.prepare('helper', 'learn: answer in one sentence', [], None)
            runtime.prepare('helper', 'feed: The refund window is 14 days.', [], None)
        self.assertEqual(learned.teaching, {'kind': 'lesson', 'text': 'answer in one sentence'})
        store = KnowledgeStore(self.data)
        self.assertIsNone(store.relevant('atlas', 'refund', require_match=True))
        self.assertIn('14 days', store.relevant('helper', 'refund')['items'][0]['excerpt'])


if __name__ == '__main__':
    unittest.main()
