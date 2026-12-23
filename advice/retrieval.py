"""Versioned reference data, conservative compatibility and lexical retrieval."""
import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path

REFERENCE = Path(__file__).with_name("checks.json")
FIELDS = ("brand", "model", "generation", "engine_volume", "fuel", "power", "transmission")
PARAMETERS = {
    "марка": "brand", "модель": "model", "поколение": "generation",
    "объем двигателя": "engine_volume", "тип двигателя": "fuel", "мощность": "power",
    "коробка передач": "transmission", "тип кузова": "body", "привод": "drive",
    "комплектация": "trim", "год выпуска": "year",
}
GEAR = {
    "mt": "mt", "мт": "mt", "мкпп": "mt", "механика": "mt", "механическая": "mt",
    "механическая коробка передач": "mt",
    "at": "at", "ат": "at", "акпп": "at", "автомат": "at", "автоматическая": "at",
    "автоматическая коробка передач": "at", "amt": "amt", "робот": "amt",
    "роботизированная": "amt", "cvt": "cvt", "вариатор": "cvt", "dct": "dct",
}
FUEL = {"бензин": "petrol", "бензиновый": "petrol", "petrol": "petrol",
        "дизель": "diesel", "дизельный": "diesel", "diesel": "diesel",
        "гибрид": "hybrid", "электро": "electric"}
MOD = re.compile(r"(?<!\w)(\d[.,]\d)\s+(AT|MT|AMT|CVT|DCT|АКПП|МКПП)(?!\w)", re.I)
HP = re.compile(r"(\d{2,4})\s*л\.?\s*[сc]\.?", re.I)
MISSING = {"", "—", "-", "не указано", "неизвестно", "нет данных", "n/a", "none", "null"}


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().replace("ё", "е").split())


def canonical(field, value):
    value = normalized(value)
    if value in MISSING:
        return ""
    if field == "brand":
        return {"лада": "lada", "ваз": "lada"}.get(value, value)
    if field == "model":
        return {"веста": "vesta"}.get(value, value)
    if field == "generation":
        return re.sub(r"\s*\(\d{4}\s*[-–—]\s*\d{4}\)$", "", value)
    if field == "transmission":
        return GEAR.get(value, "")
    if field == "fuel":
        return FUEL.get(value, "")
    if field == "engine_volume":
        match = re.fullmatch(r"(\d(?:[.,]\d)?)\s*(?:л\.?)?", value)
        return f"{float(match[1].replace(',', '.')):.1f}" if match else ""
    if field == "power":
        match = re.fullmatch(r"(\d{2,4})(?:\s*л\.?\s*[сc]\.?)?", value)
        return match[1] if match else ""
    if field == "year":
        return int(value) if re.fullmatch(r"\d{4}", value) else None
    return value


def configuration(car, parameters=None):
    """Use explicit structured values and compare independent representations."""
    values = {field: canonical(field, car.get(field)) for field in (*FIELDS, "body", "drive", "trim")}
    values["year"] = canonical("year", car.get("year"))
    conflict = False

    def merge(field, raw, fill=True):
        nonlocal conflict
        if normalized(raw) in MISSING:
            return
        other = canonical(field, raw)
        if values[field] and other != values[field]:
            conflict = True
        elif fill and other and not values[field]:
            if normalized(car.get(field)) not in MISSING:
                conflict = True
            values[field] = other

    for name, raw in (parameters or {}).items():
        field = PARAMETERS.get(normalized(name))
        if field and raw:
            merge(field, raw)
    for source in ("modification", "title"):
        raw = car.get(source)
        text = str(raw or "")
        match = MOD.search(text)
        if match:
            for field, raw_value in zip(("engine_volume", "transmission"), match.groups()):
                merge(field, raw_value, fill=source == "modification")
        hp = HP.search(text)
        if hp:
            merge("power", hp[1], fill=source == "modification")
    year_range = re.search(r"\((\d{4})\s*[-–—]\s*(\d{4})\)", str(car.get("generation") or ""))
    if year_range and isinstance(values["year"], int) and not (
        int(year_range[1]) <= values["year"] <= int(year_range[2])
    ):
        conflict = True
    complete = all(values[field] for field in FIELDS) and isinstance(values["year"], int)
    return values, "conflict" if conflict else "known" if complete else "unknown"


def load_reference(path=REFERENCE):
    return json.loads(path.read_text(encoding="utf-8"))


def compatible(records, values, status):
    general = [record for record in records if not record["applies"]]
    if status != "known":
        return general
    specific = []
    for record in records:
        if not record["applies"]:
            continue
        years = record["years"]
        if (years is None or years[0] <= values["year"] <= years[1]) and all(
            values.get(field) in expected if isinstance(expected, list) else values.get(field) == expected
            for field, expected in record["applies"].items()
        ):
            specific.append(record)
    return specific + general


def mileage_priority(record, mileage):
    threshold = record.get("mileage_from")
    if not record["applies"]:
        return 0
    if record.get("scope") == "component":
        return 1
    if isinstance(mileage, int) and mileage >= 0 and threshold is not None:
        return 4 if mileage >= threshold else 2
    return 3


STOP = set("что как почему когда ли у в на с по для и или о об проверить проверка перед покупкой".split())


def reference_text(record):
    return " ".join(record.get(key, "") for key in ("risk", "check", "why", "mileage_basis", "keywords"))


def lexical(records, query):
    """Require lexical evidence for every significant term, then rank with BM25."""
    terms = [word for word in re.findall(r"[\w]+", normalized(query)) if word not in STOP]
    if not terms or not records:
        return []
    expression = " AND ".join('"' + word + '"' for word in terms)
    by_id = {record["id"]: record for record in records}
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE checks USING fts5(id UNINDEXED, words, tokenize='unicode61')")
        db.executemany("INSERT INTO checks VALUES (?,?)", (
            (r["id"], normalized(reference_text(r)))
            for r in records
        ))
        return [by_id[key] for key, in db.execute(
            "SELECT id FROM checks WHERE checks MATCH ? ORDER BY bm25(checks), id", (expression,)
        )]


def retrieve(car, parameters=None, query="", reference=None, method="fts", vectors=None):
    reference = reference if reference is not None else load_reference()
    values, status = configuration(car, parameters)
    candidates = compatible(reference["records"], values, status)
    specific = any(record["applies"] and record.get("scope") != "component" for record in candidates)
    if query or specific:
        candidates = [record for record in candidates if record.get("scope") != "component"]
    if query and method != "exact":
        candidates = lexical(candidates, query)
        if method == "vectors" and candidates:
            from .vectors import rank
            candidates = rank(reference, candidates, query, vectors)
    else:
        candidates.sort(key=lambda record: mileage_priority(record, car.get("mileage_km")), reverse=True)
    return candidates[:3], status
