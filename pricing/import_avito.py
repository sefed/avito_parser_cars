"""Read the parser snapshot without modifying it; align Avito labels to Drom."""

import argparse
import hashlib
import html
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from pricing.features import CATEGORICAL, number, text, validate_car


def comparable(value):
    value = text(html.unescape(str(value or ""))).replace("-класс", "-class").replace("-klass", "-class")
    return re.sub(r"[^a-zа-я0-9]+", " ", value).strip()


def numeric_units(value):
    if isinstance(value, (int, float)):
        return number(value)
    match = re.search(r"\d+(?:[.,]\d+)?", str(value or ""))
    return number(match.group()) if match else None


def identify(title, characteristics, metadata):
    title = comparable(title)
    brand = next((candidate for candidate in sorted(metadata["choices"]["brand"], key=len, reverse=True)
                  if title.startswith(comparable(candidate) + " ") or
                  comparable(characteristics.get("brand")) == comparable(candidate)), None)
    if not brand:
        raise ValueError("unsupported_brand")
    prefix = comparable(brand)
    remainder = title[len(prefix):].strip() if title.startswith(prefix) else comparable(characteristics.get("model"))
    candidates = metadata["models_by_brand"].get(brand, [])
    for candidate in sorted(candidates, key=lambda value: len(comparable(value)), reverse=True):
        name = comparable(candidate)
        direct = comparable(characteristics.get("model"))
        if direct == name:
            return brand, candidate
        if remainder == name or remainder.startswith(name + " "):
            suffix = remainder[len(name):].strip()
            # Do not silently turn an unknown model (e.g. Tharu XR) into an
            # older one just because its name starts with the same word.
            if not suffix or re.match(r"^(?:\d|amg\b|turbo\b|s\b|at\b|cvt\b|mt\b|amt\b)", suffix):
                return brand, candidate
    raise ValueError("unsupported_model")


def region_from_location(location, choices):
    normalized = text(location)
    aliases = {"московская обл": "московская область", "ленинградская обл": "ленинградская область",
               "г. москва": "москва", "г. санкт-петербург": "санкт-петербург"}
    for prefix, target in aliases.items():
        if normalized.startswith(prefix) and target in choices:
            return target
    for region in sorted(choices, key=len, reverse=True):
        if normalized == region or normalized.startswith(region + ","):
            return region
    # A city outside a federal city is not a region. Do not guess its region.
    raise ValueError("unknown_region")


def listing_features(raw, metadata):
    if any(word in text(raw.get("title")) for word in ("учебн", "demo", "ещё", "еще")):
        raise ValueError("invalid_title")
    characteristics = raw.get("characteristics") or {}
    parameters = raw.get("parameters") or {}
    if isinstance(characteristics, str):
        characteristics = json.loads(characteristics)
    if isinstance(parameters, str):
        parameters = json.loads(parameters)
    if not isinstance(characteristics, dict) or not isinstance(parameters, dict):
        raise ValueError("invalid_parameters")
    condition = text(characteristics.get("condition") or parameters.get("Состояние"))
    if condition and condition not in {"не битый", "не битая", "отличное", "хорошее", "новый"}:
        raise ValueError("unverified_condition")
    brand, model = identify(raw.get("title"), characteristics, metadata)
    modification = characteristics.get("modification") or ""
    power = numeric_units(characteristics.get("power"))
    if power is None:
        match = re.search(r"(\d+(?:[.,]\d+)?)\s*л\.?\s*с", modification, re.I)
        power = number(match[1]) if match else None
    transmission = text(characteristics.get("transmission"))
    transmission = {"автомат": "акпп", "механика": "мкпп", "вариатор": "cvt", "робот": "ркпп"}.get(transmission, transmission)
    body = text(characteristics.get("body"))
    body = {"внедорожник 5-дверный": "джип/suv 5 дв.", "внедорожник 3-дверный": "джип/suv 3 дв.",
            "хетчбэк 5-дверный": "хэтчбек 5 дв.", "хетчбэк 3-дверный": "хэтчбек 3 дв."}.get(body, body)
    drive = text(characteristics.get("drive"))
    row = {"brand": brand, "model": model,
           "region": region_from_location(raw.get("location"), metadata["choices"]["region"]),
           "transmission": transmission, "body": body, "drive": "4wd" if drive == "полный" else drive,
           "fuel": text(characteristics.get("fuel")), "steering": text(characteristics.get("steering_wheel")),
           "year": raw.get("year"), "mileage_km": raw.get("mileage_km"),
           "engine_volume": numeric_units(characteristics.get("engine_volume")), "power": power}
    return validate_car(row)


def convert_listing(raw, metadata):
    if any(word in text(raw.get("title")) for word in ("учебн", "demo", "ещё", "еще")):
        raise ValueError("invalid_title")
    stamp = raw.get("detail_fetched_at")
    if not stamp:
        raise ValueError("missing_observation_date")
    try:
        observed = datetime.fromisoformat(stamp).date()
    except (ValueError, TypeError):
        raise ValueError("invalid_observation_date") from None
    if observed > datetime.now(timezone.utc).date():
        raise ValueError("future_observation_date")
    price = number(raw.get("price_rub"))
    if price is None or not 50_000 <= price <= 50_000_000:
        raise ValueError("price_out_of_training_range")
    validated = listing_features(raw, metadata)
    validated.update(id="avito:" + str(raw["id"]), as_of=observed.isoformat(), price_rub=price)
    # Group near-identical configurations together, without treating masked VINs
    # as unique identities. Price is excluded from grouping to avoid leakage.
    signature = {key: validated[key] for key in (*CATEGORICAL, "year", "mileage_km", "engine_volume", "power")}
    validated["group"] = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
    validated["source"] = "avito"
    return validated


def import_snapshot(source, metadata, destination):
    source, destination = Path(source).resolve(), Path(destination)
    rejected, accepted, counts = [], [], Counter()
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as database:
        database.row_factory = sqlite3.Row
        for raw in database.execute("SELECT * FROM listings ORDER BY id"):
            counts["read"] += 1
            try:
                row = convert_listing(dict(raw), metadata)
            except (ValueError, TypeError, KeyError) as error:
                reason = str(error)
                counts[reason] += 1
                rejected.append({"id": "avito:" + str(raw["id"]), "reason": reason})
                continue
            accepted.append(row)
    # Collapse repeated configurations in one observation date into one median
    # label; do not give duplicate dealer ads disproportionate weight.
    groups = {}
    for row in accepted:
        groups.setdefault((row["group"], row["as_of"]), []).append(row)
    rows = []
    import statistics
    for values in groups.values():
        row = max(values, key=lambda value: value["id"]).copy()
        row["price_rub"] = statistics.median(value["price_rub"] for value in values)
        rows.append(row)
    rows.sort(key=lambda row: (row["as_of"], row["id"]))
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    destination.write_text(payload, encoding="utf-8")
    report = {"source": str(source), "counts": dict(counts), "accepted_before_grouping": len(accepted),
              "accepted": len(rows), "unique_groups": len(set(row["group"] for row in rows)),
              "date_min": min((row["as_of"] for row in rows), default=None),
              "date_max": max((row["as_of"] for row in rows), default=None),
              "data_sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
              "date_semantics": "detail_fetched_at: observation date, not original publication date",
              "rejected": rejected}
    destination.with_suffix(".report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return rows, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path("output/cars.sqlite3"))
    parser.add_argument("--model-dir", type=Path, default=Path("output/pricing/model"))
    parser.add_argument("--target", type=Path, default=Path("output/pricing/avito.jsonl"))
    args = parser.parse_args()
    meta = json.loads((args.model_dir / "metadata.json").read_text(encoding="utf-8"))
    _, report = import_snapshot(args.source, meta, args.target)
    print(json.dumps(report, ensure_ascii=False, indent=2))
