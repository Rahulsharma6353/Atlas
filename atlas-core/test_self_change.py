"""Chat code edits stay on the Codex executor when another model is selected."""
import unittest
from types import SimpleNamespace

from server import MODEL, codex_edit_model, support_mode


class SelfChangeTests(unittest.TestCase):
    def test_grok_chat_uses_the_codex_editor_when_signed_in(self):
        grok = SimpleNamespace(mode='connected', provider='grok', model='grok-4.7')
        self.assertEqual(codex_edit_model(grok, True), MODEL)
        self.assertIsNone(codex_edit_model(grok, False))

    def test_selected_codex_model_is_kept(self):
        codex = SimpleNamespace(mode='connected', provider='codex', model='gpt-6-luna')
        self.assertEqual(codex_edit_model(codex, False), 'gpt-6-luna')

    def test_modify_her_code_is_a_code_edit(self):
        self.assertEqual(support_mode('modify her code to add a clock', {}, 'atlas'), 'self-change')
        self.assertEqual(support_mode('change the code in atlas', {}, 'atlas'), 'self-change')
        self.assertNotEqual(support_mode('how do I change atlas code', {}, 'atlas'), 'self-change')
        self.assertNotEqual(support_mode('what is the weather', {}, 'atlas'), 'self-change')


if __name__ == '__main__':
    unittest.main()
