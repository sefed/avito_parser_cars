import csv
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from datetime import datetime

from tracking import ACTIVITY_FIELDS, initialize_tracking, record_observation, utc_now


COLUMNS = (
    "id", "url", "title", "price_rub", "year", "mileage_km", "location", "description",
    "characteristics", "photo_urls",
    "parameters", "equipment", "seller", "published_at", "views", "latitude", "longitude",
    "specification_url", "detail_fetched_at",
)
NEW_COLUMNS = {
    "parameters": "TEXT", "equipment": "TEXT", "seller": "TEXT", "published_at": "TEXT",
    "views": "INTEGER", "latitude": "REAL", "longitude": "REAL", "specification_url": "TEXT",
    "detail_fetched_at": "TEXT",
}
CAR_FIELDS = {
    "brand": "Марка", "model": "Модель", "generation": "Поколение", "modification": "Модификация",
    "trim": "Комплектация", "fuel": "Тип двигателя", "engine_volume": "Объём двигателя",
    "power": "Мощность", "transmission": "Коробка передач", "drive": "Привод", "body": "Кузов",
    "color": "Цвет", "steering_wheel": "Руль", "vehicle_passport": "ПТС", "vin": "VIN (как на сайте)",
    "owners": "Владельцев", "condition": "Состояние",
}
CAR_EXPORT = {
    "id": "ID", "title": "Название", "price_rub": "Цена, ₽", "year": "Год", "mileage_km": "Пробег, км",
    **CAR_FIELDS, "location": "Расположение", "seller_name": "Продавец", "seller_type": "Тип продавца",
    "seller_rating": "Рейтинг продавца", "seller_reviews": "Отзывы", "published_at": "Дата публикации",
    "views": "Просмотры", "photo_count": "Фотографий", "url": "Ссылка", "description": "Описание",
    "latitude": "Широта", "longitude": "Долгота", "detail_fetched_at": "Карточка получена, UTC",
    "specification_url": "Все характеристики",
    **ACTIVITY_FIELDS,
}


def structure_tables(database):
    for name, definitions in {
        "car_parameters": "name TEXT, value TEXT, PRIMARY KEY(listing_id,name)",
        "car_characteristics": "name TEXT, value TEXT, PRIMARY KEY(listing_id,name)",
        "car_options": "section TEXT, option TEXT, PRIMARY KEY(listing_id,section,option)",
        "car_photos": "position INTEGER, url TEXT, PRIMARY KEY(listing_id,position)",
        "car_sellers": "name TEXT, type TEXT, rating TEXT, reviews TEXT, url TEXT, contact_person TEXT, PRIMARY KEY(listing_id)",
    }.items():
        database.execute(f"CREATE TABLE IF NOT EXISTS {name} (listing_id TEXT NOT NULL REFERENCES listings(id), {definitions})")
    # Rebuild derived tables from the preserved source snapshot, including legacy rows.
    for row in database.execute("SELECT id,parameters,characteristics,equipment,photo_urls,seller FROM listings").fetchall():
        item_id = row[0]
        parameters, characteristics, equipment, photos, seller = (
            json.loads(raw) if raw else ([] if index == 3 else {}) for index, raw in enumerate(row[1:])
        )
        for name in ("car_parameters", "car_characteristics", "car_options", "car_photos", "car_sellers"):
            database.execute(f"DELETE FROM {name} WHERE listing_id=?", (item_id,))
        for table, data in (("car_parameters", parameters), ("car_characteristics", characteristics)):
            database.executemany(f"INSERT INTO {table} VALUES (?,?,?)", ((item_id, key, val) for key, val in data.items()))
        database.executemany("INSERT OR IGNORE INTO car_options VALUES (?,?,?)",
                             ((item_id, section, option) for section, options in equipment.items() for option in options))
        database.executemany("INSERT INTO car_photos VALUES (?,?,?)", ((item_id, index + 1, url) for index, url in enumerate(photos)))
        if seller:
            database.execute("INSERT INTO car_sellers VALUES (?,?,?,?,?,?,?)",
                             (item_id, *(seller.get(key) for key in ("name", "type", "rating", "reviews", "url", "contact_person"))))
    fields = [f"l.{name}" for name in COLUMNS if name not in {"parameters", "characteristics", "equipment", "seller", "photo_urls"}]
    fields += [f"(SELECT value FROM car_characteristics WHERE listing_id=l.id AND name='{name}') AS {name}" for name in CAR_FIELDS]
    fields += [f"s.{name} AS seller_{name}" for name in ("name", "type", "rating", "reviews")]
    fields += ["(SELECT COUNT(*) FROM car_photos WHERE listing_id=l.id) AS photo_count"]
    fields += [f"l.{name}" for name in ACTIVITY_FIELDS]
    database.execute("CREATE VIEW IF NOT EXISTS cars AS SELECT " + ", ".join(fields)
                     + " FROM listings l LEFT JOIN car_sellers s ON s.listing_id=l.id")


def write_csv(database, directory, filename, headers, query):
    pending = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="", dir=directory, suffix=".tmp", delete=False) as stream:
            pending = Path(stream.name)
            writer = csv.writer(stream, delimiter=";")
            writer.writerow(headers)
            for row in database.execute(query):
                writer.writerow(csv_value(value) for value in row)
        pending.replace(directory / filename)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def backup_legacy(database, directory):
    names = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if ("listings" in names and "listing_price_history" not in names
            and database.execute("SELECT 1 FROM listings LIMIT 1").fetchone()):
        backup_dir = directory / "backups"
        backup_dir.mkdir(exist_ok=True)
        backup = backup_dir / f"cars_before_tracking_{datetime.now():%Y%m%d_%H%M%S_%f}.sqlite3"
        with closing(sqlite3.connect(backup)) as target:
            database.backup(target)


def csv_value(value):
    # Spreadsheet apps can interpret these prefixes in externally supplied text as formulas.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def save(listings, directory: Path) -> int:
    directory.mkdir(parents=True, exist_ok=True)
    columns = ", ".join(COLUMNS)
    placeholders = ", ".join("?" for _ in COLUMNS)
    updates = ", ".join(
        f"{column} = COALESCE(excluded.{column}, listings.{column})" for column in COLUMNS[1:]
    )

    def row_values(ad):
        return (
            ad.id, ad.url, ad.title, ad.price_rub, ad.year, ad.mileage_km, ad.location, ad.description,
            json.dumps(ad.characteristics, ensure_ascii=False) if ad.characteristics else None,
            json.dumps(ad.photo_urls, ensure_ascii=False) if ad.photo_urls else None,
            json.dumps(ad.parameters, ensure_ascii=False) if ad.parameters else None,
            json.dumps(ad.equipment, ensure_ascii=False) if ad.equipment else None,
            json.dumps(ad.seller, ensure_ascii=False) if ad.seller else None,
            ad.published_at, ad.views, ad.latitude, ad.longitude, ad.specification_url, ad.detail_fetched_at,
        )

    try:
        with closing(sqlite3.connect(directory / "cars.sqlite3")) as database:
            database.execute("PRAGMA foreign_keys=ON")
            backup_legacy(database, directory)
            with database:
                database.execute("BEGIN IMMEDIATE")
                database.execute("""
                    CREATE TABLE IF NOT EXISTS listings (
                        id TEXT PRIMARY KEY NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL,
                        price_rub INTEGER, year INTEGER, mileage_km INTEGER, location TEXT,
                        description TEXT, characteristics TEXT, photo_urls TEXT
                    )
                """)
                existing_columns = {row[1] for row in database.execute("PRAGMA table_info(listings)")}
                for name, column_type in NEW_COLUMNS.items():
                    if name not in existing_columns:
                        database.execute(f"ALTER TABLE listings ADD COLUMN {name} {column_type}")
                initialize_tracking(database, existing_columns)
                for ad in listings:
                    stamp = ad.observed_at or utc_now()
                    previous = database.execute(
                        "SELECT price_rub,is_active,last_checked_at FROM listings WHERE id=?", (ad.id,)
                    ).fetchone() or (None, None, None)
                    # Another run may already have saved a more recent observation.
                    if previous[2] and stamp < previous[2]:
                        continue
                    database.execute(
                        f"INSERT INTO listings ({columns}) VALUES ({placeholders}) "
                        f"ON CONFLICT(id) DO UPDATE SET {updates}", row_values(ad))
                    record_observation(database, ad, previous, stamp)
                structure_tables(database)

            # Serialize CSV publication with other writers to the same database.
            with database:
                database.execute("BEGIN IMMEDIATE")
                write_csv(database, directory, "cars.csv", CAR_EXPORT.values(),
                          "SELECT " + ", ".join(CAR_EXPORT) + " FROM cars ORDER BY id")
                for filename, headers, query in (
                    ("listing_price_history.csv", ("ID объявления", "Наблюдение, UTC", "Прежняя цена, ₽",
                                                   "Цена, ₽", "Изменение, ₽", "Источник"),
                     "SELECT listing_id,observed_at,old_price_rub,price_rub,price_rub-old_price_rub,source "
                     "FROM listing_price_history ORDER BY listing_id,id"),
                    ("listing_activity_history.csv", ("ID объявления", "Наблюдение, UTC", "Активно (1/0)", "Источник"),
                     "SELECT listing_id,observed_at,is_active,source FROM listing_activity_history ORDER BY listing_id,id"),
                    ("car_parameters.csv", ("ID объявления", "Параметр", "Значение"), "SELECT * FROM car_parameters ORDER BY listing_id,name"),
                    ("car_options.csv", ("ID объявления", "Раздел", "Опция"), "SELECT * FROM car_options ORDER BY listing_id,section,option"),
                    ("car_photos.csv", ("ID объявления", "Номер", "Ссылка на фото"), "SELECT * FROM car_photos ORDER BY listing_id,position"),
                    ("car_sellers.csv", ("ID объявления", "Продавец", "Тип", "Рейтинг", "Отзывы", "Ссылка", "Контактное лицо"), "SELECT * FROM car_sellers ORDER BY listing_id"),
                ):
                    write_csv(database, directory, filename, headers, query)
                total = database.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
        return total
    except sqlite3.Error as error:
        raise ValueError(f"SQLite: {error}") from error
