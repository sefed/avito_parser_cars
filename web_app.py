"""Локальный каталог. Чтение снимка SQLite без запуска парсера."""
import argparse
import html
import logging
import os
import re
import sqlite3
import webbrowser
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from advice import service as advice

try:
    from pricing.listing import estimate_listings
except ModuleNotFoundError as exc:
    if exc.name not in {"pricing", "pricing.listing"}:
        raise
    estimate_listings = None

ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("AUTOSCOPE_DATABASE", ROOT / "output" / "cars.sqlite3")).resolve()
HOST = "127.0.0.1"
PORT = 8766
FILES = {"index.html", "style.css", "details.css", "prototype.js", "details.js", "search.js"}
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=[HOST, "localhost"])

# Блок двигателя и коробки обычно стоит в конце первой части заголовка.
ENGINE = re.compile(r"\s+(?:\d+[.,]\d+\s+)?(?:AT|MT|AMT|CVT|DCT|АКПП|МКПП)$", re.I)
POWER = re.compile(r"(\d{2,4})\s*л\.?\s*[сc]\.?", re.I)
MULTI_WORD = ("Lynk & Co", "Land Rover", "Great Wall", "Alfa Romeo", "Aston Martin",
              "Geely Galaxy", "FAW Bestune")


def vehicle_name(title, brand, model):
    name = ENGINE.sub("", html.unescape(title).split(",")[0].strip())
    if not brand:
        brand = next((s for s in MULTI_WORD if name.startswith(s + " ")), name.partition(" ")[0])
    if not model and name.casefold().startswith(brand.casefold() + " "):
        model = name[len(brand):].strip()
    return brand, model or ""


def avito_link(url, photo=False):
    """Выдаём браузеру только публичные HTTPS-ссылки объявления и фотографий."""
    if not url:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme != "https" or "\\" in url or any(ch.isspace() for ch in url):
        return None
    if parts.netloc in {"www.avito.ru", "avito.ru", "m.avito.ru"}:
        if not photo or parts.path.startswith("/img/"):
            return url
    if photo and re.fullmatch(r"[\da-z]+\.img\.avito\.st", parts.netloc):
        return url
    return None


@contextmanager
def database():
    with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db


def photo_lists(db, listing_id=None):
    sql = "SELECT listing_id, url FROM car_photos"
    if listing_id is not None:
        sql += " WHERE listing_id=?"
    result = {}
    placeholders = set()
    for key, url in db.execute(sql + " ORDER BY listing_id, position",
                               (listing_id,) if listing_id is not None else ()):
        if url and url.endswith(".svg"):
            placeholders.add(key)
        elif avito_link(url, photo=True):
            result.setdefault(key, []).append(url)
    # В снимках Авито для карусели до основного кадра часто загружен
    # предыдущий (последний) кадр или SVG-заглушка. Сохраняем все ракурсы.
    for key, urls in result.items():
        full = [u for u in urls if ".img.avito.st/" in u]
        previews = [u for u in urls if u not in full]
        if len(full) in (2, 3) and previews and key not in placeholders:
            full = full[1:] + full[:1]
        result[key] = full + previews
    return result


MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
MOSCOW = timezone(timedelta(hours=3))


def publication_date(label, fetched_at):
    """Относительные даты Авито относятся к дню чтения карточки."""
    if not label or not fetched_at:
        return None
    try:
        fetched = datetime.fromisoformat(fetched_at)
        day = fetched.astimezone(MOSCOW).date() if fetched.tzinfo else fetched.date()
        text = label.strip().lower().partition(" в ")[0]
        if text in ("сегодня", "вчера"):
            return (day - timedelta(days=int(text == "вчера"))).isoformat()
        match = re.fullmatch(r"(\d{1,2}) (\w+)(?: (\d{4}))?", text)
        if not match:
            return None
        num, month = int(match[1]), MONTHS.index(match[2]) + 1
        year = int(match[3]) if match[3] else day.year - int((month, num) > (day.month, day.day))
        return date(year, month, num).isoformat()
    except ValueError:
        return None


def catalog(db):
    images = photo_lists(db)
    equipment = {}
    for key, section, option in db.execute("SELECT listing_id,section,option FROM car_options"):
        equipment.setdefault(key, {}).setdefault(section, []).append(option)
    tracked = any(row[1] == "is_active" for row in db.execute("PRAGMA table_info(cars)"))
    tracking_fields = """(SELECT old_price_rub FROM listing_price_history AS h
                WHERE h.listing_id=cars.id ORDER BY h.id DESC LIMIT 1) AS previous_price,
               first_seen_at, last_seen_at, is_active""" if tracked else """NULL AS previous_price,
               detail_fetched_at AS first_seen_at, detail_fetched_at AS last_seen_at, NULL AS is_active"""
    rows = db.execute(f"""
        SELECT id, title, brand, model, price_rub AS price, year, mileage_km AS km,
               location, body, drive, fuel, transmission AS gearbox, engine_volume AS engine,
               modification, power, generation, trim, color, owners, condition, seller_type,
               steering_wheel, vehicle_passport, seller_rating, published_at, detail_fetched_at,
               {tracking_fields}
        FROM cars ORDER BY first_seen_at DESC, id DESC
    """)
    cars = []
    for row in rows:
        car = dict(row)
        car["brand"], car["model"] = vehicle_name(car.pop("title"), car["brand"], car["model"])
        car["region"] = (car["location"] or "").partition(",")[0].strip()
        power = POWER.search(car["modification"] or "")
        if not car["power"] and power:
            car["power"] = power[1] + " л.с."
        urls = images.get(car["id"], [])
        car["cover"] = urls[0] if urls else None
        car["fallback"] = urls[1] if len(urls) > 1 else None
        car["preview"] = urls[:5]
        car["photo_count"] = len(urls)
        car["equipment"] = equipment.get(car["id"], {})
        car["published_on"] = publication_date(car.pop("published_at"), car.pop("detail_fetched_at"))
        cars.append(car)
    return cars


def detail(db, listing_id):
    args = (listing_id,)
    tracked = any(row[1] == "is_active" for row in db.execute("PRAGMA table_info(listings)"))
    last_checked = "last_checked_at" if tracked else "NULL AS last_checked_at"
    row = db.execute(f"SELECT url, description, published_at, views, detail_fetched_at, {last_checked} "
                     "FROM listings WHERE id=?", args).fetchone()
    if not row:
        raise HTTPException(404, "Объявление не найдено")
    result = dict(row)
    result["url"] = avito_link(result["url"])
    result["photos"] = photo_lists(db, listing_id).get(listing_id, [])
    result["parameters"] = dict(db.execute("SELECT name,value FROM car_parameters WHERE listing_id=?", args))
    equipment = {}
    for section, option in db.execute("SELECT section,option FROM car_options WHERE listing_id=? "
                                      "ORDER BY section,option", args):
        equipment.setdefault(section, []).append(option)
    result["equipment"] = equipment
    seller = db.execute("SELECT name,type,rating,reviews,url,contact_person FROM car_sellers "
                        "WHERE listing_id=?", args).fetchone()
    result["seller"] = dict(seller) if seller else {}
    if seller:
        result["seller"]["url"] = avito_link(seller["url"])
    result["history"] = [dict(record) for record in db.execute(
        "SELECT observed_at,old_price_rub,price_rub FROM listing_price_history "
        "WHERE listing_id=? ORDER BY id DESC", args)] if tracked else []
    return result


def advice_car(db, listing_id):
    row = db.execute("""
        SELECT title, brand, model, generation, modification, engine_volume,
               fuel, power, transmission, body, drive, trim, year, mileage_km, description
        FROM cars WHERE id=?
    """, (listing_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Объявление не найдено")
    parameters = dict(db.execute("SELECT name,value FROM car_parameters WHERE listing_id=?",
                                 (listing_id,)))
    car = dict(row)
    car["brand"], car["model"] = vehicle_name(car["title"], car["brand"], car["model"])
    return car, parameters


@app.middleware("http")
async def headers(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; "
        "img-src 'self' data: https://*.avito.ru https://avito.ru https://*.avito.st")
    return response


@app.exception_handler(sqlite3.Error)
async def database_error(request, exc):
    return JSONResponse({"detail": "Не удаётся прочитать output/cars.sqlite3. Проверьте выгрузку парсера."},
                        status_code=503)


@app.get("/api/cars")
def get_catalog():
    with database() as db:
        cars = catalog(db)
        raw = [dict(row) for row in db.execute(
            "SELECT id,title,price_rub,year,mileage_km,location,characteristics,parameters FROM listings")]
    if raw and estimate_listings is not None:
        estimates = estimate_listings(raw)
        for car in cars:
            car["ai_assessment"] = estimates.get(car["id"])
    elif estimate_listings is None:
        for car in cars:
            car["ai_assessment"] = {"unavailable": "Компонент pricing.listing не установлен."}
    return cars


@app.get("/api/cars/{listing_id}")
def get_detail(listing_id: str):
    buyer_advice = advice.enabled()
    with database() as db:
        result = detail(db, listing_id)
        if buyer_advice:
            car, parameters = advice_car(db, listing_id)
    if buyer_advice:
        result["advice"] = advice.checklist(car, parameters)
    return result


class AdviceRequest(BaseModel):
    query: str = Field(default="", max_length=200)


@app.post("/api/cars/{listing_id}/advice")
def car_advice(listing_id: str, body: AdviceRequest = AdviceRequest()):
    if not advice.enabled():
        raise HTTPException(404, "Помощник покупателя отключён")
    with database() as db:
        car, parameters = advice_car(db, listing_id)
    return advice.explain(car, parameters, body.query.strip())


@app.get("/health")
def health():
    return {"service": "autoscope"}


@app.get("/")
@app.get("/{file}")
def asset(file: str = "index.html"):
    if file not in FILES:
        raise HTTPException(404)
    return FileResponse(ROOT / "design" / file)


def main():
    parser = argparse.ArgumentParser(description="Автоскоп")
    parser.add_argument("--open", action="store_true", help="Открыть каталог в браузере")
    args = parser.parse_args()
    url = f"http://{HOST}:{PORT}/"
    if args.open:
        try:
            with urlopen(url + "health", timeout=1) as response:
                if response.read(100) == b'{"service":"autoscope"}':
                    webbrowser.open(url)
                    return
        except OSError:
            pass
    print(f"Автоскоп — {url}\nДля остановки сервера нажмите Ctrl+C.", flush=True)
    if estimate_listings is None:
        logging.warning("Каталог запущен без pricing.listing; историческая оценка недоступна.")
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, access_log=False))
    if args.open:
        import threading
        import time

        def launch():
            for _ in range(100):
                if server.started:
                    webbrowser.open(url)
                    return
                time.sleep(0.1)

        threading.Thread(target=launch, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
