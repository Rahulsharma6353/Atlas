"""Spoken reply shaping. Does not play audio."""
import unittest
from speech_output import is_echo, is_stop, split_speech_clauses, spoken_text


class SpokenTextTest(unittest.TestCase):
    def test_question_keeps_the_answer_only(self):
        raw = "Sure, here's the answer. Paris is the capital of France. Let me know if you need anything else."
        self.assertEqual(spoken_text(raw, "what is the capital of france"), "Paris is the capital of France.")

    def test_plain_question_stops_after_two_sentences(self):
        raw = "It's 3. Friday is the date. You should also check your calendar."
        self.assertEqual(spoken_text(raw, "what time is it"), "It's 3. Friday is the date.")

    def test_how_question_can_keep_a_longer_answer(self):
        raw = "Heat the pan. Add the oil. Cook the eggs. Serve them. Then wash up."
        self.assertEqual(spoken_text(raw, "how do I cook eggs"), "Heat the pan. Add the oil. Cook the eggs. Serve them.")

    def test_stop_phrases(self):
        self.assertTrue(is_stop("stop"))
        self.assertTrue(is_stop("Atlas, stop"))
        self.assertTrue(is_stop("please be quiet"))
        self.assertTrue(is_stop("stop talking"))
        self.assertFalse(is_stop("stop demonstration"))
        self.assertFalse(is_stop("what time is it"))

    def test_echo_of_the_reply_is_ignored(self):
        spoken = "Paris is the capital of France."
        self.assertTrue(is_echo("Paris is the capital of France", spoken))
        self.assertFalse(is_echo("stop", spoken))
        self.assertFalse(is_echo("what about Spain", spoken))

    def test_prefer_ipv4_orders_v4_before_v6(self):
        import socket
        from speech_output import prefer_ipv4
        prefer_ipv4()
        self.assertTrue(getattr(socket.getaddrinfo, "_atlas_ipv4_first", False))
        res = socket.getaddrinfo("localhost", 80, socket.AF_UNSPEC, socket.SOCK_STREAM)
        families = [r[0] for r in res]
        if socket.AF_INET in families and socket.AF_INET6 in families:
            self.assertLess(families.index(socket.AF_INET), families.index(socket.AF_INET6))

    def test_split_speech_clauses_breaks_long_first_sentence_for_instant_first_audio(self):
        clauses = split_speech_clauses("Binary search halves the remaining search space at every step, so its runtime grows logarithmically.")
        self.assertGreaterEqual(len(clauses), 2)
        self.assertTrue(clauses[0].startswith("Binary search"))
        self.assertLess(len(clauses[0]), 70)

    def test_split_speech_clauses_flushes_early_comma_lead_phrase(self):
        clauses = split_speech_clauses("They use hash tables, which map keys straight to memory in constant time.")
        self.assertEqual(clauses[0], "They use hash tables,")
        self.assertTrue(clauses[1].startswith("which map keys"))

    def test_server_voice_first_micro_regex_extracts_lead_and_rest(self):
        import server
        m = server._VOICE_FIRST_MICRO_RE.match("They use hash tables, mapping keys in constant time.")
        self.assertIsNotNone(m)
        lead = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        rest = m.group(4)
        self.assertEqual(lead, "They use hash tables,")
        self.assertEqual(rest, "mapping keys in constant time.")

    def test_voicebox_response_voice_stays_permanently_locked_and_cached(self):
        import voicebox_client
        self.assertTrue(voicebox_client.LOCKED_RESPONSE_VOICE)
        with self.assertRaises(PermissionError):
            voicebox_client.enroll_clone_clip(b"RIFF0000WAVEfmt ")
        p1 = voicebox_client._phrase_cache_path("prof-1", "en", "Yes,   I can hear you.")
        p2 = voicebox_client._phrase_cache_path("prof-1", "en", "Yes, I can hear you.")
        self.assertIsNotNone(p1)
        self.assertEqual(p1, p2)

    def test_voice_continuous_turn_helpers_and_three_minute_followup(self):
        import voice
        self.assertEqual(voice.FOLLOWUP_SECONDS, 180)
        self.assertTrue(voice.is_incomplete_command("can you open a"))
        self.assertFalse(voice.is_incomplete_command("open youtube and play ordinary music"))
        cmd, until = voice.accept("Atlas what time is it", 0.0)
        self.assertEqual(cmd, "what time is it")
        self.assertGreater(until, 0.0)


if __name__ == "__main__":
    unittest.main()
