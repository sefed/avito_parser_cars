import io
from pathlib import Path
import tempfile
import os
import time
import unittest
from unittest.mock import patch

from main import main
from run_logging import RunLog, logger, safe_url, prune_logs


class RunLoggingTests(unittest.TestCase):
    def invoke(self, directory, extra):
        with patch("sys.argv", ["main.py", "--log-dir", str(directory), *extra]), \
                patch("sys.stdout", new_callable=io.StringIO), \
                patch("sys.stderr", new_callable=io.StringIO):
            return main()

    def test_each_successful_run_has_a_unique_utf8_log(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            logs = root / "logs"
            args = ["--html", "examples/search.html", "--details", "--output-dir", str(root / "data")]
            self.assertEqual(self.invoke(logs, args), 0)
            self.assertEqual(self.invoke(logs, args), 0)
            paths = list(logs.glob("run_*.log"))
            self.assertEqual(len(paths), 2)
            for path in paths:
                text = path.read_text(encoding="utf-8")
                self.assertEqual(text.count("Начало запуска"), 1)
                self.assertIn("режим=HTML", text)
                self.assertIn("Выдача разобрана", text)
                self.assertIn("Карточка разобрана", text)
                self.assertIn("собрано=2", text)
                self.assertIn("Завершение запуска: код=0", text)
                self.assertIn("длительность=", text)

    def test_missing_html_is_logged_and_finishes_with_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(self.invoke(root / "logs", ["--html", str(root / "missing.html")]), 1)
            text = next((root / "logs").glob("*.log")).read_text(encoding="utf-8")
            self.assertIn("Сбор остановлен", text)
            self.assertIn("Завершение запуска: код=1", text)

    def test_http_status_is_logged_without_debug_or_query_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            from contextlib import contextmanager
            from avito import AccessBlocked
            @contextmanager
            def loader(*args, **kwargs):
                def load(url, listing=None):
                    logger.info("Ответ браузера: HTTP=439 URL=%s", url)
                    raise AccessBlocked("Авито ограничил доступ (HTTP 439).")
                yield load
            with patch("main.browser_loader", loader):
                code = self.invoke(root, ["--no-postgres", "--retries", "0", "--url",
                                         "https://www.avito.ru/moskva/avtomobili?token=QUERY_SECRET"])
            self.assertEqual(code, 1)
            text = next(root.glob("*.log")).read_text(encoding="utf-8")
            self.assertIn("HTTP=439", text)
            self.assertIn("Сбор остановлен", text)
            self.assertIn("Завершение запуска: код=1", text)
            self.assertNotIn("QUERY_SECRET", text)

    def test_cli_validation_error_is_logged_without_raw_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(self.invoke(root, ["--limit", "0"]), 2)
            text = next(root.glob("*.log")).read_text(encoding="utf-8")
            self.assertIn("Ошибка аргументов", text)
            self.assertIn("Завершение запуска: код=2", text)

    def test_filter_selection_rejects_offline_sources_before_browser_launch(self):
        for source in (["--html", "examples/search.html"], ["--export-only"]):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as directory:
                with patch("main.browser_loader") as loader:
                    self.assertEqual(self.invoke(directory, ["--select-filters", *source]), 2)
                loader.assert_not_called()

    def test_unexpected_error_logs_locations_without_secret_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("main._run", side_effect=RuntimeError("cookie=TOP_SECRET")):
                self.assertEqual(self.invoke(root, []), 1)
            text = next(root.glob("*.log")).read_text(encoding="utf-8")
            self.assertIn("RuntimeError", text)
            self.assertNotIn("TOP_SECRET", text)
            self.assertIn("Завершение запуска: код=1", text)

    def test_keyboard_interrupt_and_handler_cleanup(self):
        previous = logger.handlers[:]
        with tempfile.TemporaryDirectory() as directory:
            with patch("main._run", side_effect=KeyboardInterrupt):
                self.assertEqual(self.invoke(directory, []), 130)
            text = next(Path(directory).glob("*.log")).read_text(encoding="utf-8")
            self.assertIn("Завершение запуска: код=130", text)
        self.assertEqual(logger.handlers, previous)

    def test_log_creation_failure_prevents_collection(self):
        with tempfile.TemporaryDirectory() as directory:
            blocked = Path(directory) / "file"
            blocked.write_text("not a directory", encoding="utf-8")
            with patch("main._run") as run:
                self.assertEqual(self.invoke(blocked, []), 1)
            run.assert_not_called()

    def test_secrets_are_removed_after_formatting(self):
        with tempfile.TemporaryDirectory() as directory:
            with RunLog(directory) as run:
                logger.info("URL=%s", "https://user:PASS_SECRET@provider.example/token-in-path?key=QUERY_SECRET")
                logger.error("Ошибка: Cookie: ft=COOKIE_SECRET; session=ANOTHER_SECRET")
                logger.warning("Authorization: Bearer AUTH_SECRET")
                logger.error("token=TOKEN_SECRET")
                logger.info("URL=%s", "https://www.avito.ru/moskva/avtomobili?token=URL_SECRET#FRAGMENT_SECRET")
            text = run.path.read_text(encoding="utf-8")
            for secret in ("PASS_SECRET", "QUERY_SECRET", "COOKIE_SECRET", "ANOTHER_SECRET", "AUTH_SECRET",
                           "TOKEN_SECRET", "URL_SECRET", "FRAGMENT_SECRET", "token-in-path"):
                self.assertNotIn(secret, text)
            self.assertIn("https://www.avito.ru/moskva/avtomobili", text)

    def test_safe_url_handles_malformed_ports_and_ipv6(self):
        self.assertEqual(safe_url("http://user:pass@host:bad/path"), "<URL>")
        self.assertEqual(safe_url("socks5://[::1]:1080"), "socks5://[::1]:1080")

    def test_retention_keeps_ten_logs_and_preserves_other_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            other = root / "run_notes.log"
            other.write_text("user notes", encoding="utf-8")
            for _ in range(15):
                with RunLog(root):
                    logger.info("test")
            paths = sorted(root.glob("run_2*.log"))
            self.assertEqual(len(paths), 10)
            self.assertTrue(other.exists())
            old = paths[0]
            os.utime(old, (time.time() - 8 * 86400,) * 2)
            self.assertEqual(prune_logs(root), 1)
            self.assertFalse(old.exists())
            self.assertEqual(other.read_text(encoding="utf-8"), "user notes")
