"""Offline inference, explicit support checks and honest archive-date labeling."""

import argparse
import json
import math
from datetime import date
from pathlib import Path

import torch

from pricing.features import CATEGORICAL, validate_car
from pricing.model import PriceNet, category, encode, predict_log
from pricing.train import DEFAULT_MODEL


class Predictor:
    def __init__(self, directory=DEFAULT_MODEL):
        directory = Path(directory)
        self.metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        if self.metadata.get("format_version") != 1:
            raise ValueError("Unsupported model format")
        self.prep = self.metadata["preprocessor"]
        torch.set_num_threads(2)
        self.model = PriceNet(self.prep)
        self.model.load_state_dict(torch.load(directory / "weights.pt", map_location="cpu", weights_only=True))
        self.model.eval()

    def predict(self, car):
        car = validate_car(car)
        if car["brand"] not in self.prep["vocabs"]["brand"]:
            raise ValueError("Марка отсутствует в обучающей выборке. Выберите марку из списка.")
        key = car["brand"] + "|" + car["model"]
        count = self.metadata["model_counts"].get(key, 0)
        if count < 2:
            raise ValueError("Для этой модели нет обучающих объявлений. Выберите модель из списка.")
        reference_date = self.metadata["date_max"]
        finetuning = self.metadata.get("finetuning")
        scope = None
        if finetuning:
            scope = finetuning.get("scopes", {}).get(key + "|" + car["region"])
            if scope:
                reference_date = scope["date_max"]
        car["as_of"] = reference_date
        year_max = max(self.metadata["train_year_max"], scope["year_max"] if scope else 0)
        if car["year"] > year_max:
            raise ValueError("Год автомобиля новее обучающих данных: оценка не поддерживается.")
        log_price = float(predict_log(self.model, encode([car], self.prep), self.prep)[0])
        if not math.isfinite(log_price) or not math.log(10_000) <= log_price <= math.log(200_000_000):
            raise ValueError("Прогноз вне допустимого диапазона; недостаточно надёжных данных.")
        radius = self.metadata["interval_log_radius"]
        warnings = []
        if finetuning:
            warnings.append(f"Экспериментальное дообучение на {finetuning['training_rows']} объявлениях. "
                            "Качество на текущем рынке не подтверждено; диапазон откалиброван на старом архиве.")
        stale_days = (date.today() - date.fromisoformat(reference_date)).days
        if stale_days > 90:
            warnings.append(f"Архив заканчивается {reference_date}. Это историческая оценка, "
                            "не подтверждённая текущая цена рынка РФ.")
        if count < 100:
            warnings.append(f"Мало примеров этой модели при обучении: {count}. Ошибка может быть выше общей.")
        missing = [field for field in ("mileage_km", "engine_volume", "power") if car[field] is None]
        if missing:
            warnings.append("Не указаны характеристики: " + ", ".join(missing))
        unseen = [field for field in CATEGORICAL if car[field] and
                  category(car, field) not in self.prep["vocabs"][field]]
        if unseen:
            warnings.append("Неизвестные категории: " + ", ".join(unseen))
        if not self.metadata["evaluation"]["beats_baseline_median_ape"]:
            warnings.append("На контрольной выборке нейросеть не превзошла медианный ориентир по относительной ошибке.")
        return {"price_rub": round(math.exp(log_price) / 1000) * 1000,
                "range_rub": [round(math.exp(log_price - radius) / 1000) * 1000,
                              round(math.exp(log_price + radius) / 1000) * 1000],
                "reference_date": reference_date, "target": "asking_price_rub",
                "current_market_supported": stale_days <= 90 and not finetuning,
                "training_examples_for_model": count, "warnings": warnings,
                "test_metrics": self.metadata["evaluation"]["neural_test"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--car", type=Path, required=True, help="JSON с характеристиками автомобиля")
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL)
    args = parser.parse_args()
    try:
        car = json.loads(args.car.read_text(encoding="utf-8-sig"))
        print(json.dumps(Predictor(args.model_dir).predict(car), ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Ошибка оценки: {error}\n")
