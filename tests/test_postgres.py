from contextlib import closing, contextmanager
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from avito import Listing
from main import main, postgres_dsn_for
from postgres_storage import PostgresStorageError, SyncResult, _source_rows, sync_postgres
from storage import save


class PostgresTests(unittest.TestCase):
    def test_dsn_file_is_only_a_fallback_for_default_name(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            path = Path(directory) / ".env.postgres"
            path.write_text("dbname=test\n", encoding="utf-8-sig")
            with patch("main.POSTGRES_FILE", path):
                self.assertEqual(postgres_dsn_for("AVITO_POSTGRES_DSN"), "dbname=test")
                self.assertIsNone(postgres_dsn_for("OTHER"))
                os.environ["AVITO_POSTGRES_DSN"] = "dbname=preferred"
                self.assertEqual(postgres_dsn_for("AVITO_POSTGRES_DSN"), "dbname=preferred")

    def test_sqlite_snapshot_is_decoded_without_changing_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save([Listing("1", "https://www.avito.ru/moskva/avtomobili/car_1", "Машина",
                          parameters={"ПТС": "Электронный"}, detail_fetched_at="2026-11-28T12:00:00+00:00")], root)
            rows = list(_source_rows(root / "cars.sqlite3"))
            self.assertEqual(rows[0]["parameters"], {"ПТС": "Электронный"})
            self.assertEqual(rows[0]["detail_fetched_at"].utcoffset().total_seconds(), 0)
            self.assertIsNone(rows[0]["seller"])

    def test_driver_error_does_not_expose_dsn_or_password(self):
        class DriverError(Exception):
            sqlstate = "28P01"
        driver = SimpleNamespace(Error=DriverError,
                                 connect=MagicMock(side_effect=DriverError("postgresql://user:SECRET@host/db")))
        with patch("postgres_storage.validate_dsn"), patch("postgres_storage._driver", return_value=(driver, None, None)):
            with self.assertRaises(PostgresStorageError) as raised:
                sync_postgres("unused.sqlite3", "postgresql://user:SECRET@host/db")
        self.assertNotIn("SECRET", str(raised.exception))
        self.assertIn("28P01", str(raised.exception))

    def invoke(self, root, extra):
        args = ["main.py", "--html", "examples/search.html", "--output-dir", str(root),
                "--log-dir", str(root / "logs"), *extra]
        with patch("sys.argv", args), patch("sys.stdout", new_callable=io.StringIO), \
                patch("sys.stderr", new_callable=io.StringIO):
            return main()

    def test_postgres_is_optional(self):
        with tempfile.TemporaryDirectory() as directory, patch("main.sync_postgres") as sync:
            self.assertEqual(self.invoke(Path(directory), []), 0)
        sync.assert_not_called()

    def test_postgres_flag_uses_standard_environment_variable(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"AVITO_POSTGRES_DSN": "postgresql://user:SECRET@localhost/cars"}), \
                    patch("main.validate_dsn") as validate, \
                    patch("main.sync_postgres", return_value=SyncResult(2, 2)) as sync:
                root = Path(directory)
                self.assertEqual(self.invoke(root, ["--postgres"]), 0)
                validate.assert_called_once_with(os.environ["AVITO_POSTGRES_DSN"])
                sync.assert_called_once_with(root / "cars.sqlite3", os.environ["AVITO_POSTGRES_DSN"])

    def test_export_only_sends_existing_database_without_browser(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save([Listing("1", "https://www.avito.ru/moskva/avtomobili/car_1", "Машина")], root)
            with patch.dict(os.environ, {"AVITO_POSTGRES_DSN": "valid"}), \
                    patch("main.validate_dsn"), patch("main.browser_loader") as browser, \
                    patch("main.sync_postgres", return_value=SyncResult(1, 1)) as sync, \
                    patch("sys.argv", ["main.py", "--export-only", "--postgres", "--output-dir", str(root),
                                       "--log-dir", str(root / "logs")]), \
                    patch("sys.stdout", new_callable=io.StringIO), \
                    patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(main(), 0)
                sync.assert_called_once_with(root / "cars.sqlite3", "valid")
                browser.assert_not_called()

    def test_cli_synchronizes_after_local_save(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def sync(source, dsn):
                self.assertTrue(source.is_file())
                self.assertTrue((root / "cars.csv").is_file())
                with closing(sqlite3.connect(source)) as database:
                    self.assertEqual(database.execute("SELECT COUNT(*) FROM listings").fetchone()[0], 2)
                return SyncResult(2, 2)
            with patch.dict(os.environ, {"AVITO_TEST_DSN": "postgresql://user:DB_SECRET@host/db"}), \
                    patch("main.validate_dsn"), patch("main.sync_postgres", side_effect=sync) as sync_mock:
                self.assertEqual(self.invoke(root, ["--postgres-env", "AVITO_TEST_DSN"]), 0)
            sync_mock.assert_called_once()
            text = next((root / "logs").glob("*.log")).read_text(encoding="utf-8")
            self.assertIn("PostgreSQL: обработано=2", text)
            self.assertNotIn("DB_SECRET", text)

    def test_failed_postgres_sync_retains_local_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.dict(os.environ, {"AVITO_TEST_DSN": "valid"}), patch("main.validate_dsn"), \
                    patch("main.sync_postgres", side_effect=PostgresStorageError("PostgreSQL недоступен")):
                self.assertEqual(self.invoke(root, ["--postgres-env", "AVITO_TEST_DSN"]), 1)
            self.assertTrue((root / "cars.csv").is_file())
            with closing(sqlite3.connect(root / "cars.sqlite3")) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM listings").fetchone()[0], 2)

    def test_configuration_error_is_detected_before_browser_start(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = ["main.py", "--postgres-env", "MISSING_DSN", "--log-dir", str(root)]
            with patch.dict(os.environ, {}, clear=True), patch("sys.argv", args), \
                    patch("main.browser_loader") as browser, patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(main(), 1)
            browser.assert_not_called()

    def test_explicit_postgres_writes_each_listing_before_loading_next_card(self):
        events = []

        @contextmanager
        def writer(dsn):
            events.append("postgres-ready")
            yield lambda listing: events.append("saved-" + listing.id)

        @contextmanager
        def loader(*args, **kwargs):
            events.append("browser-open")
            def load(url, listing=None):
                if listing:
                    events.append("load-" + listing.id)
                path = Path("examples") / (f"{listing.id}.html" if listing else "search.html")
                return path.read_text(encoding="utf-8"), url
            yield load

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.dict(os.environ, {"AVITO_POSTGRES_DSN": "valid"}), \
                    patch("main.validate_dsn"), patch("main.postgres_writer", writer), \
                    patch("main.browser_loader", loader), \
                    patch("main.sync_postgres", return_value=SyncResult(2, 2)), \
                    patch("sys.argv", ["main.py", "--postgres", "--output-dir", str(root), "--log-dir", str(root / "logs")]), \
                    patch("sys.stdout", new_callable=io.StringIO), \
                    patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(main(), 0)
        self.assertEqual(events, ["postgres-ready", "browser-open", "load-1000000001", "saved-1000000001",
                                  "load-1000000002", "saved-1000000002"])

    def test_explicit_postgres_requires_connection_before_browser_launch(self):
        with tempfile.TemporaryDirectory() as directory, patch("main.POSTGRES_FILE", Path(directory) / "missing"):
            with patch.dict(os.environ, {}, clear=True), \
                    patch("sys.argv", ["main.py", "--postgres", "--log-dir", directory]), \
                    patch("main.browser_loader") as browser, \
                    patch("sys.stderr", new_callable=io.StringIO) as stderr:
                self.assertEqual(main(), 1)
                self.assertIn("AVITO_POSTGRES_DSN", stderr.getvalue())
                browser.assert_not_called()
