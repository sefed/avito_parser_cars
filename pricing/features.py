"""One feature contract for archive training and local inference (no target leakage)."""

import math
import re
from datetime import date
from urllib.parse import urlsplit


CATEGORICAL = ("brand", "model", "region", "transmission", "fuel", "drive", "body", "steering")
NUMERIC = ("year", "age", "mileage_log", "engine_volume", "power", "market_month")


def text(value):
    return re.sub(r"\s+", " ", str(value or "").strip().lower().replace("ё", "е").replace("_", " "))


def number(value):
    try:
        result = float(str(value).replace(" ", "").replace(",", "."))
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def vector_values(car):
    observed = date.fromisoformat(car["as_of"])
    year = number(car.get("year"))
    mileage = number(car.get("mileage_km"))
    return [year, observed.year - year if year is not None else None,
            math.log1p(mileage) if mileage is not None and mileage >= 0 else None,
            number(car.get("engine_volume")), number(car.get("power")),
            (observed.year - 2020) * 12 + observed.month - 1]


def archive_row(raw):
    try:
        observed = date.fromisoformat(raw.get("Дата размещения объявления", ""))
        url = urlsplit(raw.get("Ссылка", ""))
    except ValueError:
        return None
    parts = url.path.strip("/").split("/")
    if url.hostname != "auto.drom.ru" or len(parts) != 4:
        return None
    listing_id = parts[-1].removesuffix(".html")
    if not listing_id.isascii() or not listing_id.isdigit():
        return None
    if raw.get("Тип техники") or raw.get("Рефрижератор") or raw.get("Моточасы"):
        return None
    condition = text(raw.get("Состояние")) + " " + text(raw.get("Особые отметки"))
    if any(mark in condition for mark in ("битый", "битая", "не на ходу", "после дтп", "аварийн", "без документов")):
        return None
    price = number(raw.get("Цена"))
    year = number(raw.get("Год"))
    mileage = number(raw.get("Пробег"))
    volume, power = number(raw.get("Объем двигателя")), number(raw.get("Мощность"))
    if price is None or not 50_000 <= price <= 50_000_000:
        return None
    if year is None or year != int(year) or not 1960 <= year <= observed.year + 1:
        return None
    if mileage is not None and not 0 <= mileage <= 1_500_000:
        return None
    if volume is not None and not 0 <= volume <= 9:
        return None
    if power is not None and not 10 <= power <= 1500:
        return None
    region = text(raw.get("Регион"))
    if not region:
        return None
    return {"id": "drom:" + listing_id, "as_of": observed.isoformat(), "price_rub": price,
            "brand": text(parts[1]), "model": text(parts[2]), "region": region,
            "transmission": text(raw.get("Коробка передач")), "fuel": text(raw.get("Тип двигателя")),
            "drive": text(raw.get("Привод")), "body": text(raw.get("Тип кузова")).split("//")[0],
            "steering": text(raw.get("Руль")), "year": int(year), "mileage_km": mileage,
            "engine_volume": volume, "power": power}


def validate_car(car):
    result = dict(car)
    for field in CATEGORICAL:
        result[field] = text(result.get(field))
    for field in ("brand", "model", "region"):
        if not result[field]:
            raise ValueError(f"Обязательное поле: {field}")
    bounds = {"year": (1960, date.today().year + 1), "mileage_km": (0, 1_500_000),
              "engine_volume": (0, 9), "power": (10, 1500)}
    for field, (low, high) in bounds.items():
        value = result.get(field)
        if value in (None, "") and field != "year":
            result[field] = None
            continue
        parsed = number(value)
        if parsed is None or not low <= parsed <= high or (field == "year" and parsed != int(parsed)):
            raise ValueError(f"Некорректное поле {field}: ожидается число от {low} до {high}")
        result[field] = parsed
    return result
