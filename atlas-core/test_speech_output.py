"""Spoken reply shaping. Does not play audio."""
import unittest
from speech_output import is_echo, is_stop, spoken_text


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


if __name__ == "__main__":
    unittest.main()
