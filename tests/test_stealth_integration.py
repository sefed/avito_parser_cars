"""Opt-in real Edge check; all site responses are fulfilled locally."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from antibot import configure_context
from browser import browser_loader


@unittest.skipUnless(os.environ.get("AVITO_BROWSER_SMOKE") == "1", "requires a visible Edge window")
class StealthIntegrationTests(unittest.TestCase):
    def test_patches_before_page_scripts_and_in_new_tabs(self):
        Path("output").mkdir(exist_ok=True)
        html = '''<script>
            window.observed = {webdriver: navigator.webdriver, languages: navigator.languages,
                               ua: navigator.userAgent, platform: navigator.platform};
            </script><div data-marker="catalog-serp/empty"></div>'''
        captured = {}

        def setup(context):
            captured["context"] = context
            page = context.pages[0]
            captured["native"] = page.evaluate(
                "({ua: navigator.userAgent, platform: navigator.platform})"
            )
            configure_context(context)
            context.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html", body=html))

        with tempfile.TemporaryDirectory(dir="output", prefix="stealth-check-") as profile:
            with patch("browser.configure_context", side_effect=setup):
                with browser_loader("msedge", profile_dir=profile) as load:
                    load("https://www.avito.ru/moskva/avtomobili")
                    context = captured["context"]
                    pages = [context.pages[0], context.new_page()]
                    pages[1].goto("https://www.avito.ru/test")
                    for page in pages:
                        observed = page.evaluate("window.observed")
                        self.assertFalse(observed["webdriver"])
                        self.assertEqual(observed["languages"], ["ru-RU", "ru"])
                        self.assertEqual(observed["ua"], captured["native"]["ua"])
                        self.assertEqual(observed["platform"], captured["native"]["platform"])
                        self.assertNotIn("HeadlessChrome", observed["ua"])


if __name__ == "__main__":
    unittest.main()
