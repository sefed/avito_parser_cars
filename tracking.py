"""SQLite observations, recorded in the same transaction as the listing snapshot."""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from avito import Listing, ParseError


INACTIVE_SOURCES = {"http_404_410", "archive"}

ACTIVITY_FIELDS = {
    "first_seen_at": "Первое наблюдение, UTC",
    "last_seen_at": "Последнее наблюдение, UTC",
    "last_checked_at": "Последняя проверка, UTC",
    "is_active": "Активно (1/0)",
    "removed_at": "Обнаружено снятие, UTC",
}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def initialize_tracking(db, columns):
    if "is_active" not in columns:
        for name in ACTIVITY_FIELDS:
            definition = "INTEGER CHECK(is_active IN (0,1))" if name == "is_active" else "TEXT"
            db.execute(f"ALTER TABLE listings ADD COLUMN {name} {definition}")
        # Old detail timestamps don't establish the current status or the date of a price.
        db.execute("""UPDATE listings SET first_seen_at=detail_fetched_at,
                      last_seen_at=detail_fetched_at WHERE detail_fetched_at IS NOT NULL""")
        db.execute("""CREATE TABLE listing_price_history (
            id INTEGER PRIMARY KEY,
            listing_id TEXT NOT NULL REFERENCES listings(id),
            observed_at TEXT,
            old_price_rub INTEGER,
            price_rub INTEGER NOT NULL,
            source TEXT NOT NULL
        )""")
        db.execute("""INSERT INTO listing_price_history(listing_id,price_rub,source)
                      SELECT id,price_rub,'legacy' FROM listings WHERE price_rub IS NOT NULL""")
        db.execute("""CREATE TABLE listing_activity_history (
            id INTEGER PRIMARY KEY,
            listing_id TEXT NOT NULL REFERENCES listings(id),
            observed_at TEXT NOT NULL,
            is_active INTEGER NOT NULL CHECK(is_active IN (0,1)),
            source TEXT NOT NULL
        )""")
        for table in ("listing_price_history", "listing_activity_history"):
            db.execute(f"CREATE INDEX {table}_listing ON {table}(listing_id,id)")
        db.execute("CREATE INDEX listings_checked ON listings(last_checked_at,id)")
        db.execute("DROP VIEW IF EXISTS cars")


def record_observation(db, ad, previous, stamp):
    old_price, old_active, _ = previous
    if ad.price_rub is not None and old_price != ad.price_rub:
        db.execute("""INSERT INTO listing_price_history
                      (listing_id,observed_at,old_price_rub,price_rub,source) VALUES (?,?,?,?,?)""",
                   (ad.id, stamp, old_price, ad.price_rub, ad.source))
    if ad.source == "html":
        return
    active = ad.source not in INACTIVE_SOURCES
    if old_active != active:
        db.execute("""INSERT INTO listing_activity_history
                      (listing_id,observed_at,is_active,source) VALUES (?,?,?,?)""",
                   (ad.id, stamp, active, ad.source))
    if active:
        db.execute("""UPDATE listings SET first_seen_at=COALESCE(first_seen_at,?),
                      last_seen_at=?, last_checked_at=?, is_active=1, removed_at=NULL WHERE id=?""",
                   (stamp, stamp, stamp, ad.id))
    else:
        db.execute("""UPDATE listings SET last_checked_at=?, is_active=0,
                      removed_at=COALESCE(removed_at,?) WHERE id=?""", (stamp, stamp, ad.id))


def listings_to_check(directory, limit):
    path = (directory / "cars.sqlite3").resolve()
    if not path.is_file():
        raise ParseError("Для --check-activity нужна существующая cars.sqlite3.")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(listings)")}
            order = "last_checked_at,id" if "last_checked_at" in columns else "id"
            rows = db.execute(f"SELECT id,url,title FROM listings ORDER BY {order} LIMIT ?",
                              (limit if limit is not None else -1,))
            return [Listing(*row) for row in rows]
    except sqlite3.Error as exc:
        raise ParseError(f"Ошибка чтения SQLite: {exc}") from exc
