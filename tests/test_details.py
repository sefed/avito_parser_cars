import csv
from contextlib import closing
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from avito import Listing, ParseError, parse_detail, parse_search
from browser import expand_detail_sections
from main import main
from storage import save


URL = "https://www.avito.ru/moskva/avtomobili/demo_1000000001"
RICH_HTML = '''<!doctype html><html><head>
<meta property="og:title" content="Учебный автомобиль, 2021">
<meta property="product:price:amount" content="1230000">
<meta property="og:image" content="https://example.com/car.jpg">
</head><body><h1 data-marker="item-view/title-info">Учебный автомобиль</h1>
<div data-marker="item-view/item-params"><h2>Характеристики</h2><ul>
<li><span>Год выпуска<span>: </span></span>2021</li>
<li>Пробег: 43 210 км</li><li>Объём двигателя: 1,6 л</li>
<li>ПТС: Электронный</li><li>VIN или номер кузова: ABC**************</li>
<li>Комплектация: Comfort</li><li>Неизвестное новое поле: Значение: с двоеточием</li>
<li>Цвет: Серебристый</li><li>Руль: Левый</li></ul>
<a data-marker="item-specification-button" href="/catalog/auto/demo/specs?token=secret">Все характеристики</a></div>
<div data-marker="item-view/item-description"><p>Полное описание.</p><p>Второй абзац.</p></div>
<div data-marker="item-view/item-advanced-params">
<li data-marker="item-view/item-advanced-params-group">
 <div data-marker="item-view/item-advanced-params-group-title">Безопасность</div>
 <ul data-marker="item-view/item-advanced-params-group-list"><li>ABS</li><li>ESP</li><li>ABS</li></ul>
</li></div>
<div><h2>Расположение</h2><div><span>Москва, Учебная улица, 1</span><span>Метро</span></div></div>
<div data-marker="item-map-wrapper" data-map-lat="55.7" data-map-lon="37.5"></div>
<div data-marker="item-view/seller-info">
<div data-marker="seller-info/name"><a data-marker="seller-link/link" href="/user/demo?tracking=1">Учебный продавец</a></div>
<div data-marker="seller-info/label">Частное лицо</div><meta itemprop="ratingValue" content="4.9">
<a data-marker="rating-caption/rating">12 отзывов</a>
<div data-marker="seller-info/contact-person"><p>Контактное лицо</p><p>Продавец</p></div>
</div><span data-marker="item-view/item-date">· Сегодня в 12:00</span>
<span data-marker="item-view/total-views">1 234 просмотра</span>
</body></html>'''


class SearchTitleTests(unittest.TestCase):
    def test_gallery_link_before_explicit_title_does_not_become_car_name(self):
        html = f'''<div data-marker="item" data-item-id="1000000001">
        <a itemprop="url" href="{URL}">Ещё 30 фото</a>
        <a data-marker="item-title" href="{URL}" title="Mercedes-Benz, 2025">
        <h3>Mercedes-Benz, 2025</h3></a></div>'''
        listings, _ = parse_search(html, "https://www.avito.ru/moskva/avtomobili")
        self.assertEqual(listings[0].title, "Mercedes-Benz, 2025")
        self.assertEqual(listings[0].year, 2025)

    def test_name_link_has_priority_over_gallery_without_explicit_marker(self):
        html = f'''<div data-marker="item" data-item-id="1000000001">
        <a itemprop="url" href="{URL}">Ещё 30 фото</a>
        <a itemprop="url" href="{URL}"><span itemprop="name">LADA Vesta, 2019</span></a>
        </div>'''
        listings, _ = parse_search(html, "https://www.avito.ru/moskva/avtomobili")
        self.assertEqual(listings[0].title, "LADA Vesta, 2019")

    def test_photo_count_alone_is_not_saved_as_car_name(self):
        html = f'''<div data-marker="item" data-item-id="1000000001">
        <a itemprop="url" href="{URL}">Ещё 30 фото</a></div>'''
        with self.assertRaises(ParseError):
            parse_search(html, "https://www.avito.ru/moskva/avtomobili")


class DetailTests(unittest.TestCase):
    def test_current_markup_preserves_all_parameters_and_expanded_data(self):
        ad = parse_detail(RICH_HTML, Listing("1000000001", URL, "Из выдачи", mileage_km=999))
        self.assertEqual(ad.title, "Учебный автомобиль, 2021")
        self.assertEqual(ad.price_rub, 1230000)
        self.assertEqual(ad.year, 2021)
        self.assertEqual(ad.mileage_km, 43210)
        self.assertEqual(len(ad.parameters), 9)
        self.assertEqual(ad.parameters["Неизвестное новое поле"], "Значение: с двоеточием")
        self.assertEqual(ad.characteristics["vin"], "ABC**************")
        self.assertEqual(ad.characteristics["vehicle_passport"], "Электронный")
        self.assertEqual(ad.equipment, {"Безопасность": ["ABS", "ESP"]})
        self.assertEqual(ad.description, "Полное описание.\nВторой абзац.")
        self.assertEqual(ad.location, "Москва, Учебная улица, 1")
        self.assertEqual((ad.latitude, ad.longitude), (55.7, 37.5))
        self.assertEqual(ad.seller["name"], "Учебный продавец")
        self.assertEqual(ad.seller["url"], "https://www.avito.ru/user/demo")
        self.assertEqual(ad.seller["contact_person"], "Продавец")
        self.assertEqual(ad.seller["rating"], "4.9")
        self.assertEqual(ad.published_at, "Сегодня в 12:00")
        self.assertEqual(ad.views, 1234)
        self.assertEqual(ad.specification_url, "https://www.avito.ru/catalog/auto/demo/specs")
        self.assertEqual(ad.photo_urls, ["https://example.com/car.jpg"])
        self.assertTrue(ad.detail_fetched_at.endswith("+00:00"))

    def test_missing_values_keep_search_data_and_do_not_invent_zeroes(self):
        base = Listing("1", URL, "Car", year=2020, mileage_km=500, description="Known")
        ad = parse_detail('<h1 data-marker="item-view/title-info">Car</h1>', base)
        self.assertEqual(ad.year, 2020)
        self.assertEqual(ad.mileage_km, 500)
        self.assertEqual(ad.description, "Known")
        self.assertIsNone(ad.views)
        self.assertEqual(ad.parameters, {})

    def test_definition_list_and_zero_mileage(self):
        html = '''<h1 data-marker="item-view/title-info">Car</h1>
        <dl data-marker="item-view/item-params"><dt>Пробег:</dt><dd>0 км</dd>
        <dt>Гарантия:</dt><dd>Да</dd></dl>'''
        ad = parse_detail(html, Listing("1", URL, "Car", mileage_km=99))
        self.assertEqual(ad.mileage_km, 0)
        self.assertEqual(ad.parameters["Гарантия"], "Да")

    def test_description_from_meta_content(self):
        html = '<meta itemprop="description" content="Описание из метаданных">'
        ad = parse_detail(html, Listing("1", URL, "Car"))
        self.assertEqual(ad.description, "Описание из метаданных")

    def test_equipment_expansion_clicks_only_expected_section(self):
        page = MagicMock()
        button = page.locator.return_value.get_by_role.return_value.first
        button.is_visible.side_effect = [True, False]
        expand_detail_sections(page, RuntimeError)
        button.click.assert_called_once_with(timeout=5000)
        self.assertIn("item-view/item-advanced-params", page.locator.call_args_list[0].args[0])

    def test_failed_expansion_does_not_stop_extraction(self):
        page = MagicMock()
        button = page.locator.return_value.get_by_role.return_value.first
        button.is_visible.side_effect = [True, False]
        button.click.side_effect = RuntimeError("closed")
        expand_detail_sections(page, RuntimeError)


class ExtendedStorageTests(unittest.TestCase):
    def test_existing_database_is_migrated_and_old_data_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with closing(sqlite3.connect(root / "cars.sqlite3")) as database, database:
                database.execute('''CREATE TABLE listings (
                    id TEXT PRIMARY KEY NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL,
                    price_rub INTEGER, year INTEGER, mileage_km INTEGER, location TEXT,
                    description TEXT, characteristics TEXT, photo_urls TEXT)''')
                database.execute("INSERT INTO listings (id,url,title,description) VALUES (?,?,?,?)",
                                 ("old", URL, "Old car", "Old description"))
            ad = parse_detail(RICH_HTML, Listing("new", URL, "Car"))
            self.assertEqual(save([ad], root), 2)
            with closing(sqlite3.connect(root / "cars.sqlite3")) as database:
                self.assertEqual(database.execute("SELECT description FROM listings WHERE id='old'").fetchone()[0],
                                 "Old description")
                raw = database.execute("SELECT parameters,equipment,detail_fetched_at FROM listings WHERE id='new'").fetchone()
                self.assertIn("Неизвестное новое поле", json.loads(raw[0]))
                self.assertEqual(json.loads(raw[1]), {"Безопасность": ["ABS", "ESP"]})
                self.assertIsNotNone(raw[2])
            with (root / "cars.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = {row["ID"]: row for row in csv.DictReader(stream, delimiter=";")}
            self.assertEqual(rows["new"]["ПТС"], "Электронный")
            self.assertEqual(rows["new"]["Рейтинг продавца"], "4.9")
            self.assertNotIn("parameters", rows["new"])
            with (root / "car_parameters.csv").open(encoding="utf-8-sig", newline="") as stream:
                params = {row["Параметр"]: row["Значение"] for row in csv.DictReader(stream, delimiter=";")}
            self.assertEqual(params["Неизвестное новое поле"], "Значение: с двоеточием")
            with closing(sqlite3.connect(root / "cars.sqlite3")) as database:
                self.assertEqual(database.execute("SELECT name FROM car_sellers WHERE listing_id='new'").fetchone()[0], "Учебный продавец")
                self.assertEqual(database.execute("SELECT COUNT(*) FROM car_options WHERE listing_id='new'").fetchone()[0], 2)
                self.assertEqual(database.execute("SELECT vehicle_passport FROM cars WHERE id='new'").fetchone()[0], "Электронный")
                self.assertEqual(database.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(len(list((root / "backups").glob("*.sqlite3"))), 1)

    def test_summary_update_does_not_erase_saved_details(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ad = parse_detail(RICH_HTML, Listing("1", URL, "Car"))
            save([ad], root)
            save([Listing("1", URL, "New title", price_rub=1500000)], root)
            with closing(sqlite3.connect(root / "cars.sqlite3")) as database:
                row = database.execute("SELECT price_rub,parameters,description,detail_fetched_at FROM listings").fetchone()
            self.assertEqual(row[0], 1500000)
            self.assertEqual(json.loads(row[1]), ad.parameters)
            self.assertEqual(row[2], ad.description)
            self.assertIsNotNone(row[3])

    def test_expanded_csv_cells_do_not_become_formulas(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ad = Listing("1", URL, "Car", parameters={"Комментарий": "=HYPERLINK()"})
            save([ad], root)
            with (root / "car_parameters.csv").open(encoding="utf-8-sig", newline="") as stream:
                row = next(csv.DictReader(stream, delimiter=";"))
            self.assertEqual(row["Значение"], "'=HYPERLINK()")


class DetailCliTests(unittest.TestCase):
    def test_users_working_command_remains_compatible(self):
        from contextlib import contextmanager
        captured = {}
        @contextmanager
        def loader(channel, **options):
            captured.update(channel=channel, **options)
            def load(url, listing=None):
                path = Path("examples") / (f"{listing.id}.html" if listing else "search.html")
                return path.read_text(encoding="utf-8"), url
            yield load
        with tempfile.TemporaryDirectory() as directory:
            args = ["main.py", "--no-postgres", "--browser", "msedge", "--stealth", "--manual-challenge",
                    "--interval", "6", "--debug", "--output-dir", directory,
                    "--log-dir", str(Path(directory) / "logs")]
            with patch("sys.argv", args), patch("main.browser_loader", loader), \
                    patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(main(), 0)
            self.assertEqual(captured["channel"], "msedge")
            self.assertEqual(captured["interval"], 6)
            self.assertTrue(captured["manual_challenge"])
            self.assertTrue(captured["debug"])

    def test_export_only_preserves_data_without_opening_browser(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save([parse_detail(RICH_HTML, Listing("1", URL, "Car"))], root)
            args = ["main.py", "--export-only", "--output-dir", str(root), "--log-dir", str(root / "logs")]
            with patch("sys.argv", args), patch("main.browser_loader") as browser, \
                    patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(main(), 0)
            browser.assert_not_called()
            with (root / "cars.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream, delimiter=";"))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["Цена, ₽"], "1230000")
            self.assertEqual(rows[0]["VIN (как на сайте)"], "ABC**************")

    def test_details_enabled_by_default_and_can_be_disabled(self):
        for extra, expected in (([], True), (["--no-details"], False)):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                args = ["main.py", "--html", "examples/search.html", "--output-dir", str(root),
                        "--log-dir", str(root / "logs"), *extra]
                with patch("sys.argv", args), patch("sys.stdout", new_callable=io.StringIO), \
                        patch("sys.stderr", new_callable=io.StringIO):
                    self.assertEqual(main(), 0)
                with closing(sqlite3.connect(root / "cars.sqlite3")) as database:
                    rows = database.execute("SELECT description,detail_fetched_at FROM listings").fetchall()
                self.assertTrue(all(bool(row[1]) == expected for row in rows))
