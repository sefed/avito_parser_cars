"""Prepare a small, verifiable explanation; expose the checklist independently."""
import os
import re

from . import ollama
from .retrieval import configuration, load_reference, retrieve

UNKNOWN = {
    "condition": "Фактическое состояние и результаты независимого осмотра.",
    "maintenance": "Подтверждённая история обслуживания и ремонта.",
    "recalls": "Применимость и выполнение отзывных кампаний по VIN.",
}
QUESTION = "Уточните у продавца поколение, точный двигатель (код, объём, мощность), тип коробки и данные документов."

# Only extract complete, narrowly defined automotive claims. This intentionally
# drops unrecognized free text, contact lines, URLs, identifiers and instructions.
CLAIM = re.compile(
    r"(?:не бит[а-я]*|без дтп|дтп не было|не крашен[а-я]*|без окрасов|"
    r"один владелец|два владельца|родной пробег|пробег оригинальный|"
    r"масло (?:заменено|менялось|поменяно)|замена масла|"
    r"то пройдено|обслуживание по регламенту|"
    r"двигатель (?:работает ровно|без нареканий)|коробка (?:работает плавно|без нареканий)|"
    r"без вложений|вложений не требует|все работает|всё работает|"
    r"(?:машина |автомобиль )?в (?:отличном|хорошем|идеальном) состоянии|"
    r"полностью обслужен[ао]?|требуется ремонт|"
    r"есть сервисная книжка|сервисная книжка в наличии|"
    r"замен[её]н[ао]? (?:ремень грм|цепь грм|сцепление)|"
    r"двигатель троит|есть расход масла|масло не расходует|"
    r"коробка пинается|есть рывки при разгоне|есть вибрация при разгоне|"
    r"есть шум при холодном запуске|есть течь антифриза|"
    r"пробег [0-9]{1,3}(?:[ ]?[0-9]{3})? км)",
    re.I,
)


def safe_description(description):
    fragments = []
    for part in re.split(r"[\n\r.!?;,]", (description or "")[:12000]):
        part = part.strip()
        if CLAIM.fullmatch(part) and part not in fragments:
            fragments.append(part)
        if len(fragments) == 8:
            break
    return fragments


def enabled():
    return os.getenv("ADVICE_ENABLED", "1") != "0"


def public_check(record, mileage):
    check = {key: record[key] for key in ("id", "check", "why", "source")}
    scope = record.get("scope", "model" if record["applies"] else "general")
    check.update(scope=scope, risk=record.get("risk"), source_kind=record.get(
        "source_kind", "schedule" if scope == "model" else "general"))
    threshold = record.get("mileage_from")
    if threshold is not None:
        check["mileage_basis"] = record["mileage_basis"]
        if isinstance(mileage, int) and mileage >= 0:
            check["mileage_priority"] = "high" if mileage >= threshold else "below"
        else:
            check["mileage_priority"] = "unknown"
    return check


def focus(checks):
    specific = [check for check in checks if check["scope"] == "model"]
    if specific:
        first = specific[0]
        return first["risk"] or first["check"]
    return None


def checklist(car, parameters, query="", method="fts", reference=None):
    reference = reference if reference is not None else load_reference()
    entries, configuration_status = retrieve(car, parameters, query, reference, method)
    question = None
    if configuration_status != "known":
        prefix = ("Характеристики противоречат друг другу. " if configuration_status == "conflict"
                  else "Точная комплектация не подтверждена. ")
        question = prefix + QUESTION
    mileage = car.get("mileage_km")
    checks = [public_check(record, mileage) for record in entries]
    scopes = {check["scope"] for check in checks}
    coverage = "model" if "model" in scopes else "component" if "component" in scopes else "general"
    return {
        "version": reference["version"],
        "status": "checklist" if entries else "no_sources",
        "retrieval": ("exact" if not query else method if entries else "fts"),
        "configuration": configuration_status,
        "coverage": coverage,
        "mileage_km": mileage if isinstance(mileage, int) and mileage >= 0 else None,
        "focus": focus(checks),
        "question": question,
        "seller_claims": [],
        "checks": checks,
        "unknowns": list(UNKNOWN.values()),
    }


def schema_for(quotes, ids):
    def array(enum, minimum, maximum):
        items = {"type": "string", "enum": enum} if enum else {"type": "string"}
        return {"type": "array", "items": items, "minItems": minimum,
                "maxItems": maximum, "uniqueItems": True}

    return {
        "type": "object", "additionalProperties": False,
        "required": ["seller_claims", "check_ids", "unknown_ids"],
        "properties": {
            "seller_claims": array(quotes, 0, min(3, len(quotes))),
            "check_ids": array(ids, 1, len(ids)),
            "unknown_ids": array(list(UNKNOWN), 1, len(UNKNOWN)),
        },
    }


def validate(result, quotes, original, ids):
    allowed = {"seller_claims": quotes, "check_ids": ids, "unknown_ids": list(UNKNOWN)}
    if not isinstance(result, dict) or result.keys() != allowed.keys():
        raise ollama.InvalidResponse()
    for key, choices in allowed.items():
        values = result[key]
        if not isinstance(values, list) or len(values) > 3 or any(
            not isinstance(value, str) or value not in choices for value in values
        ) or len(set(values)) != len(values):
            raise ollama.InvalidResponse()
    if not result["check_ids"] or not result["unknown_ids"] or any(
        quote not in original for quote in result["seller_claims"]
    ):
        raise ollama.InvalidResponse()


def explain(car, parameters, query=""):
    # Optional embedding reranking only for textual queries. Default is FTS.
    reference = load_reference()
    method = "vectors" if query and os.getenv("ADVICE_VECTORS") == "1" else "fts"
    try:
        result = checklist(car, parameters, query, method, reference)
    except (ollama.Unavailable, ollama.InvalidResponse, OSError, ValueError, TypeError, KeyError):
        if method != "vectors":
            raise
        result = checklist(car, parameters, query, reference=reference)
        result["retrieval_fallback"] = "vectors_unavailable"
    if not result["checks"]:
        return result
    original = car.get("description") or ""
    quotes = safe_description(original)
    values, status = configuration(car, parameters)
    # Send only typed numeric/enumerated fields. Free-form model/brand/title,
    # seller, location, VIN, price and all other fields stay on the server.
    characteristics = {"configuration": status}
    for field in ("year", "mileage_km"):
        value = car.get(field)
        if isinstance(value, int) and 0 <= value <= 2_000_000:
            characteristics[field] = value
    if status == "known":
        for field in ("fuel", "transmission", "engine_volume", "power"):
            characteristics[field] = values[field]
        if values["drive"] in {"передний", "полный", "задний"}:
            characteristics["drive"] = values["drive"]
    checks = result["checks"]
    ids = [record["id"] for record in checks]
    # A matched reference may supply trusted make/model/generation labels.
    for record in reference["records"]:
        if record["id"] in ids and record["applies"]:
            for field in ("brand", "model", "generation"):
                if field in record["applies"]:
                    characteristics[field] = values[field]
            if "model" in record["applies"]:
                break
    prompt = {
        "characteristics": characteristics, "description": quotes,
        "checks": [{key: record[key] for key in ("id", "risk", "check", "scope", "source_kind", "mileage_priority", "mileage_basis")
                    if record.get(key) is not None} for record in checks],
        "unknowns": UNKNOWN,
    }
    try:
        answer = ollama.generate(prompt, schema_for(quotes, ids))
        validate(answer, quotes, original, ids)
    except TimeoutError:
        result["status"] = "timeout"
    except ollama.Unavailable:
        result["status"] = "unavailable"
    except (ollama.InvalidResponse, ValueError):
        result["status"] = "invalid_response"
    else:
        result["status"] = "ok"
        result["seller_claims"] = answer["seller_claims"]
        # The model can prioritize relevant checks, but must not hide applicable
        # risks already found by the reference search.
        order = answer["check_ids"] + [key for key in ids if key not in answer["check_ids"]]
        ranked = [next(record for record in checks if record["id"] == key) for key in order]
        ranked.sort(key=lambda check: (check["scope"] == "model", check.get("mileage_priority") == "high",
                                       check.get("mileage_priority") != "below",
                                       check["scope"] == "component"), reverse=True)
        result["checks"] = ranked
        result["focus"] = focus(ranked)
        result["unknowns"] = [UNKNOWN[key] for key in answer["unknown_ids"]]
    return result
