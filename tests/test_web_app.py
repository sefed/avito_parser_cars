import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from avito import Listing
from storage import save

try:
    import web_app as web
except ModuleNotFoundError as exc:
    if exc.name not in {"uvicorn", "fastapi"}:
        raise
    web = None


@unittest.skipIf(web is None, "Установите requirements-web.txt для тестов каталога")
class WebCatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = self.folder / "cars.sqlite3"
        self.enterContext(patch.object(web, "DATABASE", self.db))
        self.ad = Listing("123", "https://www.avito.ru/auto/car_123", "Audi 80 1.8 MT, 1991",
                          250000, year=1991, location="Москва, ул. Тестовая")

    def test_only_read_existing_database(self):
        with self.assertRaises(sqlite3.OperationalError):
            web.get_catalog()
        self.assertFalse(self.db.exists())
        save([self.ad], self.folder)
        with web.database() as db, self.assertRaises(sqlite3.OperationalError):
            db.execute("CREATE TABLE forbidden (id INTEGER)")

    def test_catalog_and_optional_fields(self):
        self.ad.characteristics = {"modification": "1.8 MT (90 л.с.)"}
        save([self.ad], self.folder)
        row, = web.get_catalog()
        self.assertEqual((row["brand"], row["model"], row["region"]), ("Audi", "80", "Москва"))
        self.assertEqual(row["power"], "90 л.с.")
        self.assertIsNone(row["km"])
        self.assertIsNone(row["cover"])
        detail = web.get_detail("123")
        self.assertEqual(detail["photos"], [])
        self.assertEqual(detail["seller"], {})
        self.assertEqual(detail["equipment"], {})
        with self.assertRaises(web.HTTPException) as context:
            web.get_detail("missing")
        self.assertEqual(context.exception.status_code, 404)

    def test_vehicle_names(self):
        self.assertEqual(web.vehicle_name("Toyota bZ3X AT, 2026", None, None), ("Toyota", "bZ3X"))
        self.assertEqual(web.vehicle_name("Lynk &amp; Co 06 1.5 AMT, 2026", None, None), ("Lynk & Co", "06"))
        self.assertEqual(web.vehicle_name("Название", "Марка", "Модель"), ("Марка", "Модель"))

    def test_tables_and_updates(self):
        self.ad.photo_urls = ["https://www.avito.ru/img/share/auto/1", "https://30.img.avito.st/image/2",
                              "https://www.avito.ru/dstatic/icon.svg", "https://example.org/3"]
        self.ad.parameters = {"Руль": "Левый"}
        self.ad.equipment = {"Салон": ["Кожа"]}
        self.ad.seller = {"name": "Продавец", "url": "javascript:bad"}
        self.ad.description = "Две строки\nописания"
        save([self.ad], self.folder)
        self.ad.price_rub = 210000
        save([self.ad], self.folder)
        detail = web.get_detail("123")
        self.assertEqual(detail["photos"], self.ad.photo_urls[1::-1])
        card, = web.get_catalog()
        self.assertEqual(card["cover"], detail["photos"][0])
        self.assertEqual(card["preview"], detail["photos"])
        self.assertEqual(card["photo_count"], 2)
        self.assertEqual(card["previous_price"], 250000)
        self.assertEqual(card["equipment"], self.ad.equipment)
        self.assertEqual(detail["parameters"], self.ad.parameters)
        self.assertEqual(detail["description"], self.ad.description)
        self.assertEqual(detail["equipment"], self.ad.equipment)
        self.assertEqual(detail["seller"]["name"], "Продавец")
        self.assertIsNone(detail["seller"]["url"])
        self.assertEqual([r["price_rub"] for r in detail["history"]], [210000, 250000])

    def test_publication_dates_use_snapshot_day(self):
        snapshot = "2026-12-31T22:15:00+00:00"
        self.assertEqual(web.publication_date("сегодня в 00:15", snapshot), "2027-01-01")
        self.assertEqual(web.publication_date("вчера в 17:31", snapshot), "2026-12-31")
        self.assertEqual(web.publication_date("5 декабря в 12:10", snapshot), "2026-12-05")
        self.assertIsNone(web.publication_date("вчера", None))
        self.assertIsNone(web.publication_date("не указано", snapshot))

    def test_only_catalog_assets(self):
        for name in ("../.env.postgres", "cars.sqlite3", "web_app.py"):
            with self.assertRaises(web.HTTPException):
                web.asset(name)
        self.assertEqual(web.asset().path, web.ROOT / "design" / "index.html")
