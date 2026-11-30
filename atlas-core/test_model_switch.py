"""Auto-switch picks another signed-in model after a limit, and Codex limit text stays classified."""
import tempfile
import unittest

from model_codex import limit_error
from model_http import ProviderFailure
from model_switch import cooled, note_limit, pick_next


class SwitchTests(unittest.TestCase):
    def setUp(self):
        from model_switch import _cool
        _cool.clear()

    def test_limit_moves_to_another_providers_closest_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            nxt = pick_next(tmp, 'grok', 'grok-4.7', {'grok', 'openai'})
        self.assertEqual(nxt, ('openai', 'gpt-6-astra'))

    def test_same_provider_is_next_only_when_nothing_else_is_signed_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            nxt = pick_next(tmp, 'grok', 'grok-4.7', {'grok'})
        self.assertEqual(nxt, ('grok', 'grok-4.6'))

    def test_a_provider_that_just_failed_is_skipped_for_a_third_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            nxt = pick_next(tmp, 'grok', 'grok-4.7', {'grok', 'openai', 'anthropic'}, blocked={'openai'})
        self.assertEqual(nxt, ('anthropic', 'claude-fable-5-1'))

    def test_cooled_model_and_vision_are_not_chosen(self):
        note_limit('openai', 'gpt-6-astra', now=10)
        self.assertTrue(cooled('openai', 'gpt-6-astra', now=11))
        with tempfile.TemporaryDirectory() as tmp:
            nxt = pick_next(tmp, 'grok', 'grok-4.7', {'grok', 'openai'}, now=11)
            self.assertEqual(nxt, ('openai', 'gpt-6.1-sol'))
            self.assertIsNone(pick_next(tmp, 'grok', 'grok-4.7', {'grok'}, need_vision=True, now=11))

    def test_codex_limit_text_is_a_rate_limit_and_auth_text_is_not(self):
        self.assertTrue(limit_error("ERROR: You've hit your usage limit. Try again later."))
        self.assertTrue(limit_error('rate limit exceeded'))
        self.assertFalse(limit_error('Your access token could not be refreshed'))
        self.assertEqual(ProviderFailure('rate_limit').category, 'rate_limit')


if __name__ == '__main__':
    unittest.main()
