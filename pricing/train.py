"""Chronological train/validation/calibration/test evaluation of local neural model."""

import argparse
import copy
import json
import math
import os
import random
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch

from pricing.features import CATEGORICAL
from pricing.model import PriceNet, encode, fit_preprocessor, predict_log


DEFAULT_MODEL = Path("output/pricing/model")


def chronological_split(rows):
    rows = sorted(rows, key=lambda row: (row["as_of"], row["id"]))
    dates = sorted(set(row["as_of"] for row in rows))
    if len(dates) < 20 or len(rows) < 1000:
        raise ValueError("Need at least 1000 rows and 20 distinct publication dates")
    cuts = [rows[int(len(rows) * fraction)]["as_of"] for fraction in (0.70, 0.80, 0.90)]
    if len(set(cuts)) != 3:
        raise ValueError("Not enough distinct dates for chronological holdouts")
    result = [[row for row in rows if (low is None or row["as_of"] >= low)
               and (high is None or row["as_of"] < high)]
              for low, high in zip([None, *cuts], [*cuts, None])]
    if any(len(part) < 50 for part in result):
        raise ValueError("Insufficient chronological holdout size")
    identities = [set(row["id"] for row in part) for part in result]
    if any(identities[i] & identities[j] for i in range(4) for j in range(i)):
        raise ValueError("Duplicate listing IDs across holdouts; prepare deduplicated data first")
    return result


def metrics(actual, predicted):
    actual, predicted = np.asarray(actual), np.asarray(predicted)
    relative = np.abs(predicted - actual) / actual
    variance = float(np.sum((actual - actual.mean()) ** 2))
    return {"mae_rub": float(np.mean(np.abs(predicted - actual))),
            "median_absolute_percentage_error": float(np.median(relative) * 100),
            "mape_percent": float(np.mean(relative) * 100),
            "within_20_percent": float(np.mean(relative <= 0.20)),
            "r2": float(1 - np.sum((predicted - actual) ** 2) / variance) if variance > 0 else None}


def median_baseline(train, test):
    groups = defaultdict(list)
    for row in train:
        for key in ((row["brand"], row["model"], row["year"]), (row["brand"], row["model"]), (row["brand"],)):
            groups[key].append(row["price_rub"])
    medians = {key: float(np.median(values)) for key, values in groups.items() if len(values) >= 5}
    fallback = float(np.median([row["price_rub"] for row in train]))
    predictions = []
    for row in test:
        keys = ((row["brand"], row["model"], row["year"]), (row["brand"], row["model"]), (row["brand"],))
        predictions.append(next((medians[key] for key in keys if key in medians), fallback))
    return predictions


def train(source, destination=DEFAULT_MODEL, *, epochs=35, batch_size=1024, seed=42, threads=4):
    if epochs < 1 or batch_size < 1 or threads < 1:
        raise ValueError("epochs, batch_size and threads must be positive")
    torch.set_num_threads(threads)
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    with Path(source).open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    train_rows, valid_rows, calibration_rows, test_rows = chronological_split(rows)
    prep = fit_preprocessor(train_rows)
    x_train, x_valid = encode(train_rows, prep), encode(valid_rows, prep)
    y_train = torch.tensor([(math.log(row["price_rub"]) - prep["target_mean"]) / prep["target_std"]
                            for row in train_rows], dtype=torch.float32)
    model = PriceNet(prep)
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.001, weight_decay=0.0001)
    objective = torch.nn.HuberLoss(delta=0.5)
    best_loss, stale, history, best = math.inf, 0, [], None
    for epoch in range(epochs):
        model.train()
        indices = torch.randperm(len(train_rows))
        total_loss = 0.0
        for batch in indices.split(batch_size):
            optimizer.zero_grad(set_to_none=True)
            categories = x_train[0][batch].clone()
            categories[torch.rand(categories.shape) < 0.02] = 0
            prediction = model(categories, x_train[1][batch])
            loss = objective(prediction, y_train[batch])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5)
            optimizer.step()
            total_loss += loss.item() * len(batch)
        val_log = predict_log(model, x_valid, prep)
        val_loss = float(np.mean(np.abs(val_log - np.log([row["price_rub"] for row in valid_rows]))))
        history.append({"epoch": epoch + 1, "train_huber": total_loss / len(train_rows), "validation_log_mae": val_loss})
        print(f"Epoch {epoch + 1}/{epochs}: train={history[-1]['train_huber']:.4f} valid_log_mae={val_loss:.4f}", flush=True)
        if val_loss < best_loss - 0.0001:
            best_loss, stale, best = val_loss, 0, copy.deepcopy(model.state_dict())
        else:
            stale += 1
            if stale >= 6:
                break
    model.load_state_dict(best)
    calibration_log = predict_log(model, encode(calibration_rows, prep), prep)
    residuals = np.abs(calibration_log - np.log([row["price_rub"] for row in calibration_rows]))
    level = min(1.0, math.ceil((len(residuals) + 1) * 0.90) / len(residuals))
    interval_q = float(np.quantile(residuals, level, method="higher"))
    test_log = predict_log(model, encode(test_rows, prep), prep)
    actual = np.array([row["price_rub"] for row in test_rows])
    predicted = np.exp(test_log)
    neural_metrics = metrics(actual, predicted)
    neural_metrics["interval_90_coverage"] = float(np.mean(np.abs(test_log - np.log(actual)) <= interval_q))
    baseline = metrics(actual, median_baseline(train_rows, test_rows))
    counts = Counter((row["brand"], row["model"]) for row in train_rows)
    choices = {field: sorted(set(row[field] for row in train_rows if row[field])) for field in CATEGORICAL}
    models = defaultdict(set)
    for (brand, model_name), count in counts.items():
        if count >= 2:
            models[brand].add(model_name)
    choices["brand"] = sorted(models)
    metadata = {"format_version": 1, "architecture": "categorical_embeddings_mlp_256_128_64",
                "preprocessor": prep, "interval_log_radius": interval_q, "choices": choices,
                "models_by_brand": {brand: sorted(values) for brand, values in models.items()},
                "model_counts": {brand + "|" + model: count for (brand, model), count in counts.items()},
                "date_min": min(row["as_of"] for row in rows),
                "date_max": max(row["as_of"] for row in rows),
                "train_year_min": min(row["year"] for row in train_rows),
                "train_year_max": max(row["year"] for row in train_rows),
                "trained_at": datetime.now(timezone.utc).isoformat(), "seed": seed,
                "threads": threads, "batch_size": batch_size, "history": history,
                "target": "asking_price_rub", "country": "Russia",
                "limitations": ["Цены объявлений, а не подтверждённых сделок.",
                                "Архив не подтверждает текущую рыночную цену после последней даты данных.",
                                "Часть характеристик восстановлена автором датасета; возможны ошибки.",
                                "Интервал проверен на отложенных объявлениях, покрытие на будущем рынке не гарантировано."]}
    report = {"neural_test": neural_metrics, "median_baseline_test": baseline,
              "beats_baseline_median_ape": neural_metrics["median_absolute_percentage_error"] < baseline["median_absolute_percentage_error"],
              "splits": {name: {"rows": len(part), "date_min": min(row["as_of"] for row in part),
                                "date_max": max(row["as_of"] for row in part)}
                         for name, part in zip(("train", "validation", "calibration", "test"),
                                               (train_rows, valid_rows, calibration_rows, test_rows))}}
    metadata["evaluation"] = report
    source_report = Path(source).with_suffix(".report.json")
    if source_report.exists():
        metadata["preparation"] = json.loads(source_report.read_text(encoding="utf-8"))
        provenance = Path(metadata["preparation"]["source"]).parent / "source.json"
        if provenance.exists():
            metadata["dataset"] = json.loads(provenance.read_text(encoding="utf-8"))
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    torch.save(best, destination / "weights.pt")
    (destination / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    (destination / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path("output/pricing/prepared.jsonl"))
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--epochs", type=int, default=35)
    parser.add_argument("--batch-size", type=int, default=1024)
    parser.add_argument("--threads", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    train(args.source, args.model_dir, epochs=args.epochs, batch_size=args.batch_size, seed=args.seed, threads=args.threads)
