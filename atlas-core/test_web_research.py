"""Unit tests for Atlas web research engine."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import web_research


class TestWebResearch(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.vault = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_search_results_structure(self):
        fake_html = """
        <div class="result">
          <h2 class="result__title">
            <a class="result__url" href="https://example.com/growth">Alex Hormozi Business Framework</a>
          </h2>
          <a class="result__snippet" href="https://example.com/growth">Learn the core scaling principles and grand slam offers.</a>
        </div>
        """
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.read.return_value = fake_html.encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp

            results = web_research.search_duckduckgo("Alex Hormozi")
            self.assertEqual(len(results), 1)
            self.assertIn("Hormozi", results[0]["title"])
            self.assertEqual(results[0]["url"], "https://example.com/growth")
            self.assertIn("scaling principles", results[0]["snippet"])

    def test_fetch_page_text_cleaning(self):
        html_input = """
        <html>
          <head><style>.hidden { display: none; }</style></head>
          <body>
            <header><nav>Home About Contact</nav></header>
            <h1>Key Takeaways</h1>
            <p>This is the core content of the page.</p>
            <script>console.log("tracking");</script>
            <footer>Copyright 2026</footer>
          </body>
        </html>
        """
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.read.return_value = html_input.encode("utf-8")
            mock_resp.__enter__.return_value = mock_resp
            mock_open.return_value = mock_resp

            text = web_research.fetch_page_text("https://example.com/test")
            self.assertIn("Key Takeaways", text)
            self.assertIn("core content", text)
            self.assertNotIn("console.log", text)
            self.assertNotIn("display: none", text)
            self.assertNotIn("Home About Contact", text)
            self.assertNotIn("Copyright 2026", text)

    def test_synthesize_and_save_research(self):
        results = [
            {"title": "Naval Ravikant on Leverage", "url": "https://navallab.com/leverage", "snippet": "Code and media are permissionless leverage."}
        ]
        pages = {
            "https://navallab.com/leverage": "Leverage is the ultimate multiplier for judgment."
        }
        report = web_research.synthesize_research("Naval Leverage", results, pages)
        self.assertIn("# Research: Naval Leverage", report)
        self.assertIn("Naval Ravikant on Leverage", report)
        self.assertIn("permissionless leverage", report)
        self.assertIn("multiplier for judgment", report)

        saved = web_research.save_research_to_vault(self.vault, "Naval Leverage", report)
        self.assertTrue(saved.exists())
        self.assertEqual(saved.parent.name, "Research")
        self.assertIn("multiplier for judgment", saved.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
