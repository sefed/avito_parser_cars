"""Transactional PostgreSQL synchronization from the durable SQLite snapshot."""

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from avito import ParseError
from storage import CAR_FIELDS, COLUMNS
from run_logging import logger


JSON_COLUMNS = {"characteristics", "photo_urls", "parameters", "equipment", "seller"}
SCHEMA_PATH = Path(__file__).resolve().parent / "sql" / "postgres.sql"
SCHEMA_LOCK = 718363220


class PostgresStorageError(ParseError):
    pass


@dataclass(frozen=True)
class SyncResult:
    processed: int
    total: int


def _driver():
    try:
        import psycopg
        from psycopg.rows import dict_row
        from psycopg.types.json import Jsonb
    except ImportError as error:
        raise PostgresStorageError(
            "Установите поддержку PostgreSQL: python -m pip install -r requirements-postgres.txt."
        ) from error
    return psycopg, dict_row, Jsonb


def validate_dsn(dsn):
    if not isinstance(dsn, str) or not dsn.strip():
        raise PostgresStorageError("Переменная подключения PostgreSQL пуста или не задана.")
    psycopg, _, _ = _driver()
    try:
        from psycopg.conninfo import conninfo_to_dict
        conninfo_to_dict(dsn)
    except psycopg.Error:
        raise PostgresStorageError("Некорректная строка подключения PostgreSQL.") from None


def _source_rows(source):
    path = Path(source).resolve()
    if not path.is_file():
        raise PostgresStorageError("Для синхронизации нужна существующая локальная cars.sqlite3.")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as database:
            database.row_factory = sqlite3.Row
            for row in database.execute("SELECT " + ", ".join(COLUMNS) + " FROM listings ORDER BY id"):
                result = dict(row)
                for name in JSON_COLUMNS:
                    raw = result[name]
                    decoded = json.loads(raw) if raw else None
                    expected = list if name == "photo_urls" else dict
                    if decoded is not None and not isinstance(decoded, expected):
                        raise ValueError("Invalid JSON container")
                    result[name] = decoded or None
                stamp = result["detail_fetched_at"]
                if stamp:
                    stamp = datetime.fromisoformat(stamp)
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=timezone.utc)
                    result["detail_fetched_at"] = stamp
                yield result
    except (sqlite3.Error, ValueError, TypeError):
        raise PostgresStorageError("Не удалось прочитать локальные данные для PostgreSQL; проверьте cars.sqlite3.") from None


def _create_view(cursor):
    fields = [f"l.{name}" for name in COLUMNS if name not in JSON_COLUMNS]
    fields += [f"l.characteristics ->> '{name}' AS {name}" for name in CAR_FIELDS]
    fields += [f"s.{name} AS seller_{name}" for name in ("name", "type", "rating", "reviews")]
    fields += ["(SELECT COUNT(*) FROM avito.car_photos p WHERE p.listing_id=l.id) AS photo_count"]
    cursor.execute("CREATE OR REPLACE VIEW avito.cars AS SELECT " + ", ".join(fields)
                   + " FROM avito.listings l LEFT JOIN avito.car_sellers s ON s.listing_id=l.id")


def _replace_related(cursor, row):
    item_id = row["id"]
    for table in ("car_parameters", "car_characteristics", "car_options", "car_photos", "car_sellers"):
        cursor.execute(f"DELETE FROM avito.{table} WHERE listing_id=%s", (item_id,))
    for table, field in (("car_parameters", "parameters"), ("car_characteristics", "characteristics")):
        values = [(item_id, name, value) for name, value in (row[field] or {}).items()]
        if values:
            cursor.executemany(f"INSERT INTO avito.{table} (listing_id,name,value) VALUES (%s,%s,%s)", values)
    options = [(item_id, section, option) for section, values in (row["equipment"] or {}).items()
               for option in dict.fromkeys(values)]
    if options:
        cursor.executemany("INSERT INTO avito.car_options (listing_id,section,option) VALUES (%s,%s,%s)", options)
    photos = [(item_id, position, url) for position, url in enumerate(row["photo_urls"] or [], 1)]
    if photos:
        cursor.executemany("INSERT INTO avito.car_photos (listing_id,position,url) VALUES (%s,%s,%s)", photos)
    seller = row["seller"]
    if seller:
        cursor.execute(
            "INSERT INTO avito.car_sellers (listing_id,name,type,rating,reviews,url,contact_person) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (item_id, *(seller.get(key) for key in ("name", "type", "rating", "reviews", "url", "contact_person"))),
        )


def _upsert_sql():
    updates = ", ".join(f"{name}=COALESCE(EXCLUDED.{name},stored.{name})" for name in COLUMNS if name != "id")
    return ("INSERT INTO avito.listings AS stored (" + ", ".join(COLUMNS) + ") VALUES ("
              + ", ".join(["%s"] * len(COLUMNS)) + ") ON CONFLICT (id) DO UPDATE SET "
              + updates + " RETURNING *")


def _write_row(cursor, row, Jsonb):
    values = [Jsonb(row[name]) if name in JSON_COLUMNS and row[name] is not None else row[name]
              for name in COLUMNS]
    cursor.execute(_upsert_sql(), values)
    _replace_related(cursor, cursor.fetchone())


@contextmanager
def postgres_writer(dsn):
    """Initialize before browsing; commit each collected listing independently."""
    validate_dsn(dsn)
    psycopg, dict_row, Jsonb = _driver()
    try:
        with psycopg.connect(dsn, connect_timeout=10, row_factory=dict_row, autocommit=True) as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout='10s'")
                cursor.execute("SET LOCAL statement_timeout='30s'")
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
                cursor.execute(SCHEMA_PATH.read_text(encoding="utf-8"), prepare=False)
                _create_view(cursor)

            def write(listing):
                row = asdict(listing)
                for name in JSON_COLUMNS:
                    row[name] = row[name] or None
                if row["detail_fetched_at"]:
                    stamp = datetime.fromisoformat(row["detail_fetched_at"])
                    row["detail_fetched_at"] = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
                with connection.transaction(), connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout='10s'")
                    cursor.execute("SET LOCAL statement_timeout='30s'")
                    cursor.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
                    _write_row(cursor, row, Jsonb)
                logger.info("Объявление сохранено в PostgreSQL: id=%s", listing.id)

            yield write
    except psycopg.Error as error:
        state = error.sqlstate or "connection"
        raise PostgresStorageError(f"PostgreSQL: запись не выполнена ({state}).") from None


def sync_postgres(source, dsn):
    """Upsert every local listing; keep unrelated remote listings and richer details."""
    validate_dsn(dsn)
    psycopg, dict_row, Jsonb = _driver()
    try:
        with psycopg.connect(dsn, connect_timeout=10, row_factory=dict_row) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout='10s'")
                cursor.execute("SET LOCAL statement_timeout='30s'")
                # Serializes schema creation and child-table updates between parser runs.
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
                cursor.execute(SCHEMA_PATH.read_text(encoding="utf-8"), prepare=False)
                _create_view(cursor)
                count = 0
                for row in _source_rows(source):
                    _write_row(cursor, row, Jsonb)
                    count += 1
                cursor.execute("SELECT COUNT(*) AS total FROM avito.listings")
                total = cursor.fetchone()["total"]
        return SyncResult(count, total)
    except psycopg.Error as error:
        # Driver errors may include the DSN, server text or row data. Report only a code.
        state = error.sqlstate or "connection"
        raise PostgresStorageError(f"PostgreSQL: операция не выполнена ({state}); локальная копия сохранена.") from None
