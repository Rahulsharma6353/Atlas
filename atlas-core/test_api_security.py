"""Local request gate. Does not open the live server or print the API token."""
import unittest
import api_security as sec


class LocalRequestTest(unittest.TestCase):
    def test_loopback_and_same_origin_pass(self):
        self.assertTrue(sec.local_request("127.0.0.1:9120", None, None))
        self.assertTrue(sec.local_request("localhost:9120", "http://localhost:9120", "same-origin"))
        self.assertTrue(sec.local_request("127.0.0.1:9120", "http://127.0.0.1:9120", "none"))

    def test_foreign_host_origin_and_site_fail(self):
        self.assertFalse(sec.local_request("evil.example:9120", None, None))
        self.assertFalse(sec.local_request("127.0.0.1:9120", "http://evil.example", None))
        self.assertFalse(sec.local_request("127.0.0.1:9120", None, "cross-site"))
        self.assertFalse(sec.local_request("127.0.0.1", None, None))

    def test_only_health_is_open(self):
        self.assertTrue(sec.open_api("GET", "/api/health"))
        self.assertFalse(sec.open_api("POST", "/api/health"))
        self.assertFalse(sec.open_api("GET", "/api/health/extra"))
        self.assertFalse(sec.open_api("GET", "/api/state"))
        self.assertFalse(sec.open_api("GET", "/api/settings"))
        self.assertFalse(sec.open_api("GET", "/api/screen/context"))

    def test_missing_token_does_not_match(self):
        self.assertFalse(sec.token_matches(None))
        self.assertFalse(sec.token_matches(""))
        self.assertFalse(sec.token_matches("not-the-token"))


if __name__ == "__main__":
    unittest.main()
