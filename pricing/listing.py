"""Price estimates for catalog listings using the trained neural network."""

import logging
from functools import lru_cache
from pathlib import Path
from threading import Lock

from pricing.features import number
from pricing.import_avito import listing_features


MODEL_DIR = Path(__file__).resolve().parents[1] / "output" / "pricing" / "model"
MODEL_LOCK = Lock()
REASONS = {
    "invalid_title": "Некорректное название объявления.",
    "invalid_parameters": "Некорректные характеристики автомобиля.",
    "unsupported_brand": "Марка отсутствует в обучающих данных.",
    "unsupported_model": "Модель отсутствует в обучающих данных.",
    "unknown_region": "Не удалось определить регион автомобиля.",
    "unverified_condition": "Состояние автомобиля выходит за рамки модели.",
}


@lru_cache(maxsize=1)
def load_predictor(directory, version):
    from pricing.predict import Predictor

    return Predictor(directory)


def estimate(raw, predictor):
    try:
        features = listing_features(raw, predictor.metadata)
        result = predictor.predict(features)
    except (ValueError, TypeError, KeyError) as error:
        return {"unavailable": REASONS.get(str(error), str(error))}

    price = number(raw.get("price_rub"))
    prediction = result["price_rub"]
    delta = round((price - prediction) / prediction * 100, 1) if price and price > 0 else None
    if delta is None:
        verdict = "Нет цены продавца"
    elif delta < -5:
        verdict = "Ниже оценки"
    elif delta > 5:
        verdict = "Выше оценки"
    else:
        verdict = "Близко к оценке"
    return {**result, "delta_percent": delta, "verdict": verdict}


def estimate_listings(rows):
    """Load once per model version; keep catalog available if inference fails."""
    try:
        with MODEL_LOCK:
            version = tuple((MODEL_DIR / name).stat().st_mtime_ns
                            for name in ("weights.pt", "metadata.json"))
            predictor = load_predictor(MODEL_DIR, version)
            return {row["id"]: estimate(row, predictor) for row in rows}
    except (OSError, ImportError, RuntimeError, ValueError, KeyError):
        logging.getLogger(__name__).exception("Не удалось выполнить оценку объявлений")
        return {row["id"]: {"unavailable": "Нейросеть временно недоступна."} for row in rows}
