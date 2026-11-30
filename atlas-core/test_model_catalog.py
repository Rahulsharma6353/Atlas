"""Compact top-model catalog. The Codex cache's instruction text must not come through."""
import json
import tempfile
import unittest
from pathlib import Path

from model_catalog import catalog, codex_models


class CatalogTests(unittest.TestCase):
    def test_codex_list_drops_hidden_and_instructions(self):
        blob = 'DO_NOT_LEAK_' + ('x' * 4000)
        cache = {'models': [
            {'slug': 'gpt-6-astra', 'display_name': 'GPT-6-Astra', 'description': 'Frontier intelligence for the most demanding work.',
             'visibility': 'list', 'priority': 2, 'instructions': blob,
             'supported_reasoning_levels': [{'effort': 'low', 'description': blob}, {'effort': 'max'}, {'effort': 'Not-Valid'}]},
            {'slug': 'gpt-6-luna', 'display_name': 'GPT-6-Luna', 'description': 'Fast and affordable model.', 'visibility': 'list', 'priority': 1,
             'supported_reasoning_levels': [{'effort': 'none'}]},
            {'slug': 'gpt-reserve', 'display_name': 'Reserve', 'description': 'workhorse', 'visibility': 'hide', 'priority': 1},
            {'slug': 'bad|id', 'display_name': 'Nope', 'description': 'workhorse', 'visibility': 'list'},
        ]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'models_cache.json'
            path.write_text(json.dumps(cache), encoding='utf-8')
            rows = codex_models(path)
            self.assertIs(codex_models(path), rows)
        self.assertEqual([row['id'] for row in rows], ['gpt-6-astra', 'gpt-6-luna'])
        self.assertEqual(rows[0]['level'], 'Frontier')
        self.assertEqual(rows[0]['efforts'], ['low', 'max'])
        self.assertEqual(rows[1]['level'], 'Fast')
        text = json.dumps(rows)
        self.assertNotIn('DO_NOT_LEAK', text)
        self.assertLess(len(text), 2000)

    def test_static_flagships_keep_levels(self):
        with tempfile.TemporaryDirectory() as tmp:
            listed = catalog(tmp)
        self.assertEqual([row['id'] for row in listed['grok'] if row['level'] == 'Frontier'], ['grok-4.7', 'grok-4.6', 'grok-4.5'])
        self.assertEqual(listed['openai'][0]['efforts'], ['low', 'medium', 'high', 'xhigh', 'max'])
        self.assertEqual(listed['anthropic'][0]['id'], 'claude-fable-5-1')
        self.assertEqual(listed['anthropic'][-1]['level'], 'Fast')
        self.assertEqual(listed['gemini'][2]['id'], 'gemini-3.8-flash')
        self.assertEqual(listed['codex'], [])

    def test_live_codex_cache_stays_compact(self):
        path = Path(__file__).parent / 'data' / 'codex-home' / 'models_cache.json'
        if not path.is_file():
            return
        rows = codex_models(path)
        ids = [row['id'] for row in rows]
        self.assertIn('gpt-6-astra', ids)
        self.assertIn('gpt-6.1-sol', ids)
        self.assertNotIn('gpt-reserve', ids)
        self.assertTrue(any(row['level'] == 'Frontier' for row in rows))
        self.assertEqual(next(row['level'] for row in rows if row['id'] == 'gpt-6-luna'), 'Fast')
        self.assertEqual(next(row['level'] for row in rows if row['id'] == 'gpt-5.6-terra'), 'Balanced')
        text = json.dumps(rows)
        self.assertLess(len(text), 20000)
        self.assertNotIn('DO_NOT_LEAK', text)
        self.assertTrue(all(len(json.dumps(row)) < 500 for row in rows))


if __name__ == '__main__':
    unittest.main()
