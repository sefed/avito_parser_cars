"""Opt-in real PostgreSQL tests in a disposable local cluster, never a user DB."""

from contextlib import closing
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from avito import Listing
from postgres_storage import PostgresStorageError, postgres_writer, sync_postgres
from storage import save


@unittest.skipUnless(os.environ.get("AVITO_POSTGRES_TEST_BIN"), "requires PostgreSQL server binaries")
class PostgresIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.bin_dir = Path(os.environ["AVITO_POSTGRES_TEST_BIN"]).resolve()
        cls.output = (Path(__file__).resolve().parents[1] / "output").resolve()
        cls.output.mkdir(exist_ok=True)
        cls.temporary = tempfile.TemporaryDirectory(dir=cls.output, prefix="postgres-test-")
        cls.root = Path(cls.temporary.name).resolve()
        if not cls.root.is_relative_to(cls.output):
            raise RuntimeError("Unexpected test directory")
        cls.data = cls.root / "pgdata"
        cls.addClassCleanup(cls.cleanup_cluster)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.command("initdb", "-D", str(cls.data), "-U", "parser_test", "-A", "trust", "--encoding=UTF8", "--no-locale")
        cls.command("pg_ctl", "-D", str(cls.data), "-l", str(cls.root / "postgres.log"),
                    "-o", f"-h 127.0.0.1 -p {cls.port} -F", "-w", "-t", "30", "start")
        cls.dsn = f"host=127.0.0.1 port={cls.port} dbname=postgres user=parser_test"

    @classmethod
    def command(cls, name, *args):
        # Windows server descendants may inherit stdout handles. A pipe makes
        # communicate() wait for the server to exit even after pg_ctl returns.
        with tempfile.TemporaryFile() as output:
            result = subprocess.run([str(cls.bin_dir / f"{name}.exe"), *args],
                                    stdout=output, stderr=subprocess.STDOUT,
                                    timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                output.seek(0)
                message = output.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"{name} failed: {message}")

    @classmethod
    def cleanup_cluster(cls):
        if (cls.data / "postmaster.pid").exists():
            cls.command("pg_ctl", "-D", str(cls.data), "-w", "-t", "30", "-m", "fast", "stop")
        cls.temporary.cleanup()

    def setUp(self):
        with self.psycopg.connect(self.dsn, autocommit=True) as connection:
            connection.execute("DROP SCHEMA IF EXISTS avito CASCADE")

    def test_setup_local_database(self):
        import setup_postgres
        with self.psycopg.connect(self.dsn, autocommit=True) as connection:
            connection.execute("CREATE ROLE postgres LOGIN SUPERUSER")
        path = self.root / ".env.postgres"
        with patch.dict(os.environ), patch.object(setup_postgres, "POSTGRES_FILE", path), \
                patch("builtins.input", side_effect=[str(self.port), "1", "да"]), \
                patch("setup_postgres.getpass", side_effect=["p'@ ss", "p'@ ss", "admin-test"]):
            os.environ.pop("AVITO_POSTGRES_DSN", None)
            setup_postgres.configure()
        dsn = path.read_text(encoding="utf8")
        self.assertNotIn("admin-test", dsn)
        with self.psycopg.connect(dsn) as conn:
            self.assertEqual(conn.execute("SELECT current_user, current_database()").fetchone(),
                             ("avito_user", "avito_cars"))
        with patch.dict(os.environ), patch.object(setup_postgres, "POSTGRES_FILE", path), \
                patch("builtins.input", side_effect=[str(self.port), "2", "", "", "да"]), \
                patch("setup_postgres.getpass", return_value="p'@ ss"):
            os.environ.pop("AVITO_POSTGRES_DSN", None)
            setup_postgres.configure()
        self.assertEqual(path.read_text(encoding="utf8"), dsn)

    def ad(self, item_id="car'1"):
        return Listing(item_id, "https://www.avito.ru/moskva/avtomobili/car_1", "Машина ' тест",
                       price_rub=999999999999, year=2021, mileage_km=0, description="Описание\nс абзацем",
                       characteristics={"brand": "Тест", "vehicle_passport": "Электронный"},
                       parameters={"Неизвестное ' поле": "Значение"},
                       equipment={"Безопасность": ["ABS", "ESP", "ABS"]},
                       photo_urls=["https://example.com/1.jpg", "https://example.com/2.jpg"],
                       seller={"name": "Продавец", "rating": "4.9"}, views=0, latitude=0,
                       detail_fetched_at="2026-11-28T12:00:00+00:00")

    def test_roundtrip_structured_data_and_idempotence(self):
        root = self.root / "roundtrip"
        save([self.ad()], root)
        first = sync_postgres(root / "cars.sqlite3", self.dsn)
        second = sync_postgres(root / "cars.sqlite3", self.dsn)
        self.assertEqual((first.processed, second.total), (1, 1))
        with self.psycopg.connect(self.dsn) as connection:
            row = connection.execute("SELECT price_rub,mileage_km,views,latitude,description FROM avito.cars").fetchone()
            self.assertEqual(row[:4], (999999999999, 0, 0, 0))
            self.assertEqual(row[4], "Описание\nс абзацем")
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM avito.car_options").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM avito.car_photos").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT value FROM avito.car_parameters").fetchone()[0], "Значение")
            self.assertEqual(connection.execute("SELECT name FROM avito.car_sellers").fetchone()[0], "Продавец")

    def test_streaming_commits_before_writer_closes_and_preserves_richer_details(self):
        with postgres_writer(self.dsn) as write:
            write(self.ad("1"))
            with self.psycopg.connect(self.dsn) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM avito.listings").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM avito.car_photos").fetchone()[0], 2)
            write(Listing("1", self.ad().url, "Новая цена", price_rub=1000000))
            with self.psycopg.connect(self.dsn) as connection:
                self.assertEqual(connection.execute(
                    "SELECT price_rub,description,photo_count FROM avito.cars").fetchone(),
                    (1000000, "Описание\nс абзацем", 2))

    def test_streaming_failure_rolls_back_only_current_listing(self):
        with self.assertRaises(PostgresStorageError):
            with postgres_writer(self.dsn) as write:
                write(self.ad("committed"))
                invalid = self.ad("invalid")
                invalid.parameters = {"Пустое значение": None}
                write(invalid)
        with self.psycopg.connect(self.dsn) as connection:
            self.assertEqual(connection.execute("SELECT id FROM avito.listings").fetchall(), [("committed",)])

    def test_summary_from_another_snapshot_keeps_remote_details(self):
        root = self.root / "detailed"
        save([self.ad("1")], root)
        sync_postgres(root / "cars.sqlite3", self.dsn)
        summary = self.root / "summary"
        save([Listing("1", self.ad().url, "Новая цена", price_rub=1000000)], summary)
        sync_postgres(summary / "cars.sqlite3", self.dsn)
        with self.psycopg.connect(self.dsn) as connection:
            row = connection.execute("SELECT price_rub,description,photo_count FROM avito.cars").fetchone()
            self.assertEqual(row, (1000000, "Описание\nс абзацем", 2))
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM avito.car_options").fetchone()[0], 2)

    def test_corrupt_snapshot_rolls_back_all_postgres_writes(self):
        root = self.root / "rollback"
        save([], root)
        sync_postgres(root / "cars.sqlite3", self.dsn)
        save([self.ad("a"), self.ad("z")], root)
        with closing(sqlite3.connect(root / "cars.sqlite3")) as database, database:
            database.execute("UPDATE listings SET parameters='invalid JSON' WHERE id='z'")
        with self.assertRaises(PostgresStorageError):
            sync_postgres(root / "cars.sqlite3", self.dsn)
        with self.psycopg.connect(self.dsn) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM avito.listings").fetchone()[0], 0)
