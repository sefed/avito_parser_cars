import csv
import io
import sqlite3
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import patch

from avito import AccessBlocked, Listing
from main import main
from storage import save


URL = "https://www.avito.ru/moskva/avtomobili/car_1"


class TrackingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "cars.sqlite3"

    def rows(self, query):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(query).fetchall()

    def run_cli(self, load, *args):
        argv = ["main.py", "--output-dir", str(self.root), "--log-dir", str(self.root / "logs"), *args]
        with patch("sys.argv", argv), patch("main.browser_loader", return_value=nullcontext(load)), \
                patch("main.postgres_dsn_for") as dsn, patch("sys.stderr", io.StringIO()), \
                patch("sys.stdout", io.StringIO()):
            code = main()
            dsn.assert_not_called()
            return code

    def test_price_transitions_and_exports(self):
        for price in (None, 200, 200, None, 150, 200):
            save([Listing("1", URL, "Car", price)], self.root)
        self.assertEqual(self.run_cli(None, "--export-only"), 0)
        self.assertEqual(self.rows("SELECT old_price_rub,price_rub FROM listing_price_history ORDER BY id"),
                         [(None, 200), (200, 150), (150, 200)])
        self.assertEqual(self.rows("SELECT is_active FROM listing_activity_history"), [(1,)])
        with (self.root / "listing_price_history.csv").open(encoding="utf-8-sig", newline="") as stream:
            changes = [r["Изменение, ₽"] for r in csv.DictReader(stream, delimiter=";")]
            self.assertEqual(changes, ["", "-50", "50"])

    def test_existing_snapshot_is_backed_up_and_seeded_once(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE listings (id TEXT PRIMARY KEY, url TEXT, title TEXT, price_rub INTEGER,
                          year INTEGER,mileage_km INTEGER,location TEXT,description TEXT,characteristics TEXT,
                          photo_urls TEXT,detail_fetched_at TEXT)""")
            db.execute("INSERT INTO listings(id,url,title,price_rub) VALUES ('1',?,'Car',300)", (URL,))
            db.execute("CREATE VIEW cars AS SELECT id FROM listings")
        save([], self.root)
        self.assertEqual(self.rows("SELECT is_active,last_checked_at FROM cars"), [(None, None)])
        save([Listing("1", URL, "Car", 250)], self.root)
        save([], self.root)
        self.assertEqual(len(list((self.root / "backups").glob("*.sqlite3"))), 1)
        self.assertEqual(self.rows("SELECT source,old_price_rub,price_rub FROM listing_price_history ORDER BY id"),
                         [("legacy", None, 300), ("search", 300, 250)])
        self.assertEqual(self.rows("SELECT observed_at FROM listing_price_history WHERE source='legacy'"), [(None,)])

    def test_check_removal_and_reactivation(self):
        save([Listing("1", URL, "Car", 200, description="Original")], self.root)
        first = self.rows("SELECT first_seen_at FROM cars")[0][0]
        self.assertEqual(self.run_cli(lambda url, ad: (None, url), "--check-activity"), 0)
        removed = self.rows("SELECT removed_at FROM cars")[0][0]
        self.assertTrue(removed)
        archive = '<h1>Объявление снято с публикации</h1><meta itemprop="price" content="999">'
        self.assertEqual(self.run_cli(lambda url, ad: (archive, url), "--check-activity"), 0)
        self.assertEqual(self.rows("SELECT last_seen_at,removed_at,is_active,price_rub FROM cars"),
                         [(first, removed, 0, 200)])
        detail = '<h1 data-marker="item-view/title-info">Car</h1><meta itemprop="price" content="180">'
        self.assertEqual(self.run_cli(lambda url, ad: (detail, url), "--check-activity"), 0)
        self.assertEqual(self.rows("SELECT first_seen_at,removed_at,is_active,price_rub,description FROM cars"),
                         [(first, None, 1, 180, "Original")])
        self.assertEqual(self.rows("SELECT is_active,source FROM listing_activity_history ORDER BY id"),
                         [(1, "search"), (0, "http_404_410"), (1, "detail")])

    def test_limit_rotates_and_failure_keeps_previous_checks(self):
        save([Listing(str(i), URL[:-1] + str(i), "Car") for i in range(1, 4)], self.root)
        seen = []
        def load(url, ad):
            seen.append(ad.id)
            if ad.id == "3":
                raise AccessBlocked("CAPTCHA")
            return None, url
        self.assertEqual(self.run_cli(load, "--check-activity", "--limit", "1"), 0)
        self.assertEqual(self.run_cli(load, "--check-activity", "--limit", "2"), 1)
        self.assertEqual(seen, ["1", "2", "3"])
        self.assertEqual(self.rows("SELECT is_active FROM cars ORDER BY id"), [(0,), (0,), (1,)])

    def test_unrecognized_card_and_redirect_do_not_close_listing(self):
        save([Listing("1", URL, "Car", 200)], self.root)
        before = self.rows("SELECT * FROM cars")
        other = '<div data-marker="item" data-item-id="2"><meta itemprop="price" content="10"></div>'
        for response in [("unknown", URL), (None, URL + "2"), (other, URL)]:
            self.assertEqual(self.run_cli(lambda url, ad: response, "--check-activity"), 1)
            self.assertEqual(self.rows("SELECT * FROM cars"), before)

    def test_archive_event_is_saved_and_next_card_checked(self):
        save([Listing("1", URL, "Car", 100), Listing("2", URL[:-1] + "2", "Car", 200)], self.root)

        def load(url, ad):
            if ad.id == "1":
                return '<div data-marker="item-view/closed-block">Объявление в архиве</div>', url
            return '<h1 data-marker="item-view/title-info">Car</h1>', url

        self.assertEqual(self.run_cli(load, "--check-activity"), 0)
        self.assertEqual(self.rows("SELECT source FROM listing_activity_history WHERE is_active=0"), [("archive",)])
        self.assertEqual(self.rows("SELECT price_rub,is_active FROM cars ORDER BY id"), [(100, 0), (200, 1)])

    def test_older_run_does_not_overwrite_newer_snapshot(self):
        save([Listing("1", URL, "Car", 100, observed_at="2026-12-14T10:00:00+00:00")], self.root)
        save([Listing("1", URL, "Car", 200, observed_at="2026-12-14T09:00:00+00:00")], self.root)
        self.assertEqual(self.rows("SELECT price_rub FROM cars"), [(100,)])
        self.assertEqual(self.rows("SELECT price_rub FROM listing_price_history"), [(100,)])

    def test_search_and_local_import_do_not_close_missing_items(self):
        save([Listing("1", URL, "Car", 200)], self.root)
        before = self.rows("SELECT last_checked_at FROM cars WHERE id='1'")
        self.assertEqual(self.run_cli(None, "--html", "examples/search.html"), 0)
        self.assertEqual(self.rows("SELECT count(*) FROM cars WHERE is_active IS NULL"), [(2,)])
        search = Path("examples/search.html").read_text(encoding="utf-8")
        self.assertEqual(self.run_cli(lambda url: (search, url), "--limit", "1", "--no-details"), 0)
        self.assertEqual(self.rows("SELECT last_checked_at FROM cars WHERE id='1'"), before)
        self.assertEqual(self.rows("SELECT count(*) FROM cars WHERE is_active=1"), [(2,)])

    def test_rollback_includes_both_histories(self):
        save([Listing("1", URL, "Car", 100)], self.root)
        with patch("storage.structure_tables", side_effect=sqlite3.DatabaseError("failure")):
            with self.assertRaises(ValueError):
                save([Listing("1", URL, "Car", 50, source="archive")], self.root)
        self.assertEqual(self.rows("SELECT price_rub,is_active FROM cars"), [(100, 1)])
        self.assertEqual(self.rows("SELECT price_rub FROM listing_price_history"), [(100,)])
        self.assertEqual(self.rows("SELECT is_active FROM listing_activity_history"), [(1,)])
