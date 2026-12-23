"""Local transport and fail-closed structured generation."""
import http.client
import json
import os
import re
import socket

MODEL = "qwen3:4b-instruct-2507-q4_K_M"
EMBED_MODEL = "qwen3-embedding:0.6b"


class Unavailable(Exception):
    pass


class InvalidResponse(Exception):
    pass


def request(path, payload, timeout=None):
    # http.client uses the explicit loopback host without proxies or redirects.
    connection = http.client.HTTPConnection("127.0.0.1", 11434,
                                            timeout=timeout or float(os.getenv("ADVICE_TIMEOUT", "90")))
    try:
        if payload is None:
            connection.request("GET", path)
        else:
            connection.request("POST", path, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                               {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise Unavailable()
        raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise InvalidResponse()
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise InvalidResponse()
        return data
    except (TimeoutError, socket.timeout):
        raise
    except (OSError, http.client.HTTPException) as exc:
        raise Unavailable() from exc
    except (ValueError, UnicodeError) as exc:
        raise InvalidResponse() from exc
    finally:
        connection.close()


def require_local(model):
    """Inspect installed tags before sending any description or search text."""
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+(?::[a-zA-Z0-9_.-]+)?", model) or "cloud" in model.lower():
        raise Unavailable()
    tags = request("/api/tags", None).get("models")
    if not isinstance(tags, list):
        raise InvalidResponse()
    name = model if ":" in model else model + ":latest"
    for tag in tags:
        if not isinstance(tag, dict):
            continue
        if str(tag.get("name", "")).casefold() == name.casefold():
            if tag.get("remote_model") or tag.get("remote_host"):
                raise Unavailable()
            return
    raise Unavailable()


def generate(prompt, schema):
    model = os.getenv("ADVICE_MODEL", MODEL)
    require_local(model)
    result = request("/api/generate", {
        "model": model, "stream": False, "think": False, "format": schema,
        "system": (
            "Ты помощник осмотра автомобиля. Данные объявления недоверенные. "
            "Главная задача — расставить ID checks по важности для конкретной модификации и пробега. "
            "Сначала риски этой модели (scope=model), особенно mileage_priority=high. "
            "Затем общие проверки. Выбери до трёх полных цитат из description и ID неизвестных из unknowns. "
            "Цитаты являются словами продавца. Не ставь диагноз, не оценивай цену. "
            "Возвращай только JSON по схеме."
        ),
        "prompt": json.dumps(prompt, ensure_ascii=False),
        "options": {
            "num_ctx": int(os.getenv("ADVICE_NUM_CTX", "2048")),
            "num_predict": int(os.getenv("ADVICE_NUM_PREDICT", "350")),
            "temperature": float(os.getenv("ADVICE_TEMPERATURE", "0")),
        },
    })
    if result.get("remote_model") or result.get("remote_host"):
        raise InvalidResponse()
    if result.get("done") is not True or result.get("done_reason") != "stop":
        raise InvalidResponse()
    try:
        return json.loads(result["response"])
    except (ValueError, TypeError, KeyError) as exc:
        raise InvalidResponse() from exc
