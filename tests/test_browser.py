import sys
import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch, call

from avito import AccessBlocked, Listing, ParseError, checked_page
from browser import browser_loader, retry_delay

URL = "https://www.avito.ru/moskva/avtomobili"
HTML = '<div data-marker="catalog-serp/empty"></div>'


class BrowserError(Exception):
    pass


class BrowserTimeout(BrowserError):
    pass


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.page = MagicMock()
        self.page.url = URL
        self.page.evaluate.side_effect = lambda script: self.page.url
        self.page.content.return_value = HTML
        self.context = MagicMock()
        self.context.pages = [self.page]
        self.runtime = MagicMock()
        self.runtime.chromium.launch_persistent_context.return_value = self.context
        manager = MagicMock()
        manager.__enter__.return_value = self.runtime
        api = SimpleNamespace(Error=BrowserError, TimeoutError=BrowserTimeout, sync_playwright=lambda: manager)
        self.enterContext(patch.dict(sys.modules, {"playwright.sync_api": api}))
        self.configure = self.enterContext(patch("browser.configure_context"))
        self.sleep = self.enterContext(patch("browser.time.sleep"))

    def response(self, status, headers=None):
        return SimpleNamespace(status=status, headers=headers or {})

    def test_working_edge_configuration_and_cleanup(self):
        self.page.goto.return_value = self.response(200)
        with browser_loader() as load:
            self.configure.assert_called_once_with(self.context)
            self.assertEqual(load(URL), (HTML, URL))
        options = self.runtime.chromium.launch_persistent_context.call_args.kwargs
        self.assertEqual(options["channel"], "msedge")
        self.assertFalse(options["headless"])
        self.assertEqual(options["ignore_default_args"], ["--enable-automation"])
        self.assertIn("msedge", options["user_data_dir"])
        self.context.close.assert_called_once()

    def test_rate_limit_honors_retry_after(self):
        self.page.goto.side_effect = [self.response(429, {"retry-after": "30"}), self.response(200)]
        with browser_loader() as load:
            self.assertEqual(load(URL), (HTML, URL))
        self.assertIn(call(30), self.sleep.call_args_list)

    def test_retries_are_bounded(self):
        self.page.goto.return_value = self.response(503)
        with browser_loader(retries=1) as load:
            with self.assertRaisesRegex(ParseError, "исчерпаны"):
                load(URL)
        self.assertEqual(self.page.goto.call_count, 2)

    def test_timeout_then_success(self):
        self.page.goto.side_effect = [BrowserTimeout(), self.response(200)]
        with browser_loader() as load:
            self.assertEqual(load(URL)[0], HTML)

    def test_439_manual_check_reloads_original_url(self):
        self.page.goto.side_effect = [self.response(439), self.response(200)]
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input") as prompt:
            with browser_loader(manual_challenge=True) as load:
                self.assertEqual(load(URL), (HTML, URL))
        prompt.assert_called_once()
        self.assertEqual([entry.args[0] for entry in self.page.goto.call_args_list], [URL, URL])

    def test_unresolved_block_stops_without_manual_mode(self):
        self.page.goto.return_value = self.response(403)
        with browser_loader() as load:
            with self.assertRaises(AccessBlocked):
                load(URL)
        self.page.goto.assert_called_once()

    def test_manual_mode_requires_terminal(self):
        with patch("sys.stdin.isatty", return_value=False):
            with self.assertRaises(ParseError):
                with browser_loader(manual_challenge=True):
                    pass
        self.runtime.chromium.launch_persistent_context.assert_not_called()

    def test_removed_card_and_external_redirect(self):
        self.page.goto.return_value = self.response(410)
        with browser_loader() as load:
            self.assertEqual(load(URL, Listing("1", URL, "Car")), (None, URL))
        self.page.goto.return_value = self.response(200)
        self.page.url = "https://example.com"
        with browser_loader() as load:
            with self.assertRaises(ParseError):
                load(URL)

    def test_setup_failure_closes_context(self):
        self.configure.side_effect = ParseError("failed")
        with self.assertRaises(ParseError):
            with browser_loader():
                pass
        self.context.close.assert_called_once()

    def test_selected_filters_are_loaded_once_and_preserved_for_pagination(self):
        selected = "https://www.avito.ru/kazan/avtomobili/toyota?f=encoded&priceMax=1500000"
        next_page = selected + "&p=2"
        self.page.goto.return_value = self.response(200)

        def choose():
            self.page.url = selected

        with patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", side_effect=choose) as prompt:
            with browser_loader(select_filters=True) as load:
                self.assertEqual(load(URL), (HTML, selected))
                load(next_page)
                load(URL + "/car_1", Listing("1", URL + "/car_1", "Car"))
        prompt.assert_called_once()
        self.assertEqual([entry.args[0] for entry in self.page.goto.call_args_list],
                         [URL, selected, next_page, URL + "/car_1"])
        self.context.close.assert_called_once()

    def test_filter_selection_requires_terminal(self):
        with patch("sys.stdin.isatty", return_value=False):
            with self.assertRaisesRegex(ParseError, "выбора фильтров"):
                with browser_loader(select_filters=True):
                    pass
        self.runtime.chromium.launch_persistent_context.assert_not_called()

    def test_filter_selection_rejects_external_url_or_other_category(self):
        self.page.goto.return_value = self.response(200)
        for target in ("https://example.com", "https://www.avito.ru/moskva/kvartiry"):
            self.page.url = URL
            with self.subTest(target=target), patch("sys.stdin.isatty", return_value=True), \
                    patch("builtins.input", side_effect=lambda: setattr(self.page, "url", target)):
                with browser_loader(select_filters=True) as load:
                    with self.assertRaises(ParseError):
                        load(URL)
        self.assertEqual(self.page.goto.call_count, 2)

    def test_filter_selection_rejects_non_search_page(self):
        self.page.goto.return_value = self.response(200)
        self.page.content.return_value = "<h1>Карточка автомобиля</h1>"
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input"):
            with browser_loader(select_filters=True) as load:
                with self.assertRaisesRegex(ParseError, "Карточки автомобилей не найдены"):
                    load(URL)

    def test_filter_selection_handles_closed_terminal(self):
        self.page.goto.return_value = self.response(200)
        with patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", side_effect=EOFError):
            with browser_loader(select_filters=True) as load:
                with self.assertRaisesRegex(ParseError, "Терминал закрыт"):
                    load(URL)
        self.context.close.assert_called_once()


class DelayTests(unittest.TestCase):
    def test_retry_after_date_and_long_wait(self):
        future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=90), usegmt=True)
        self.assertGreater(retry_delay(future, 0), 85)
        with self.assertRaises(ParseError):
            retry_delay("900", 0)

    def test_invalid_settings(self):
        for interval in (float("inf"), float("nan"), -1):
            with self.assertRaises(ValueError):
                with browser_loader(interval=interval):
                    pass

    def test_blocked_heading(self):
        with self.assertRaises(AccessBlocked):
            checked_page("<h1>Доступ ограничен</h1>")
