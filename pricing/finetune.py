"""Conservative transfer learning from the parser, with replay and promotion gates."""

import argparse
import copy
import hashlib
import json
import random
import shutil
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch

from pricing.import_avito import import_snapshot
from pricing.model import PriceNet, encode, predict_log
from pricing.train import DEFAULT_MODEL, metrics


def grouped_split(rows, seed=42):
    groups = sorted(set(row["group"] for row in rows), key=lambda key: hashlib.sha256(f"{seed}:{key}".encode()).hexdigest())
    if len(groups) < 10:
        raise ValueError("Нужно минимум 10 разных групп автомобилей для экспериментального дообучения.")
    # The available snapshot may cover only one day. A group holdout is honest;
    # pretending to run a chronological evaluation on that snapshot is not.
    left, right = int(len(groups) * 0.70), int(len(groups) * 0.85)
    sets = [set(groups[:left]), set(groups[left:right]), set(groups[right:])]
    return [[row for row in rows if row["group"] in keys] for keys in sets]


def promotion_failures(report):
    reasons = []
    sizes = report["fresh_splits"]
    if sizes["train"] < 200 or sizes["validation"] < 30 or sizes["test"] < 50:
        reasons.append("Недостаточно независимых данных: нужно не менее 200/30/50 записей train/validation/test.")
    for partition in ("validation", "test"):
        previous = report[partition]["before"]["median_absolute_percentage_error"]
        current = report[partition]["after"]["median_absolute_percentage_error"]
        if current >= previous * 0.98:
            reasons.append(f"Нет улучшения относительной ошибки хотя бы на 2% на {partition}.")
    before = report["archive_test"]["before"]["median_absolute_percentage_error"]
    after = report["archive_test"]["after"]["median_absolute_percentage_error"]
    if after > before * 1.05:
        reasons.append("Ошибка на архивном тесте выросла больше чем на 5%.")
    return reasons


def finetune(source, base_dir=DEFAULT_MODEL, *, archive=Path("output/pricing/prepared.jsonl"),
             output=Path("output/pricing/finetune"), epochs=80, seed=42):
    if epochs < 1:
        raise ValueError("epochs must be positive")
    torch.set_num_threads(2)
    torch.manual_seed(seed)
    rng = random.Random(seed)
    base_dir = Path(base_dir).resolve()
    run = Path(output) / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run.mkdir(parents=True)
    shutil.copytree(base_dir, run / "base")
    metadata = json.loads((run / "base/metadata.json").read_text(encoding="utf-8"))
    rows, imported = import_snapshot(source, metadata, run / "avito.jsonl")
    fresh_train, fresh_valid, fresh_test = grouped_split(rows, seed)
    prep = metadata["preprocessor"]
    base = PriceNet(prep)
    base.load_state_dict(torch.load(run / "base/weights.pt", map_location="cpu", weights_only=True))
    model = copy.deepcopy(base)
    # A few dozen ads must not rewrite embeddings or the feature extractor.
    # Fit the 65 output-head parameters, keeping all feature encodings fixed.
    for parameter in model.parameters():
        parameter.requires_grad_(False)
    for parameter in model.layers[-1].parameters():
        parameter.requires_grad_(True)
    optimizer = torch.optim.AdamW(model.layers[-1].parameters(), lr=0.0003, weight_decay=0.01)
    archive_rows = []
    with Path(archive).open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                archive_rows.append(json.loads(line))
    train_end = metadata["evaluation"]["splits"]["train"]["date_max"]
    valid_start = metadata["evaluation"]["splits"]["validation"]["date_min"]
    valid_end = metadata["evaluation"]["splits"]["validation"]["date_max"]
    test_start = metadata["evaluation"]["splits"]["test"]["date_min"]
    replay_pool = [row for row in archive_rows if row["as_of"] <= train_end]
    if not replay_pool:
        raise ValueError("No archive training records for replay")
    replay = rng.sample(replay_pool, min(4096, len(replay_pool)))
    archive_valid_pool = [row for row in archive_rows if valid_start <= row["as_of"] <= valid_end]
    archive_valid = rng.sample(archive_valid_pool, min(1024, len(archive_valid_pool)))
    archive_test = [row for row in archive_rows if row["as_of"] >= test_start]
    x_train, x_valid, x_replay = encode(fresh_train, prep), encode(fresh_valid, prep), encode(replay, prep)
    x_archive_valid, x_archive_test = encode(archive_valid, prep), encode(archive_test, prep)
    target = torch.tensor([(np.log(row["price_rub"]) - prep["target_mean"]) / prep["target_std"]
                           for row in fresh_train], dtype=torch.float32)
    with torch.inference_mode():
        base.eval()
        replay_target = base(*x_replay).clone()
    # Inference tensors must not be saved for backward by the replay loss.
    replay_target = replay_target.clone()
    archive_actual = np.log([row["price_rub"] for row in archive_valid])
    base_archive_error = float(np.mean(np.abs(predict_log(base, x_archive_valid, prep) - archive_actual)))
    fresh_actual = np.log([row["price_rub"] for row in fresh_valid])
    best, best_error, history, best_epoch = None, float("inf"), [], 0
    objective = torch.nn.HuberLoss(delta=0.5)
    for epoch in range(epochs):
        # Keep dropout disabled; update only the deterministic output layer.
        model.eval()
        indices = torch.randperm(len(replay))[:256]
        optimizer.zero_grad(set_to_none=True)
        loss = objective(model(*x_train), target)
        anchor = torch.nn.functional.mse_loss(model(x_replay[0][indices], x_replay[1][indices]), replay_target[indices])
        (loss + anchor * 2).backward()
        optimizer.step()
        validation_error = float(np.mean(np.abs(predict_log(model, x_valid, prep) - fresh_actual)))
        archive_error = float(np.mean(np.abs(predict_log(model, x_archive_valid, prep) - archive_actual)))
        history.append({"epoch": epoch + 1, "validation_log_mae": validation_error, "archive_validation_log_mae": archive_error})
        if validation_error < best_error and archive_error <= base_archive_error * 1.05:
            best, best_error, best_epoch = copy.deepcopy(model.state_dict()), validation_error, epoch + 1
        if (epoch + 1) % 10 == 0:
            print(f"Fine-tune {epoch+1}/{epochs}: fresh_valid={validation_error:.4f}, archive_valid={archive_error:.4f}", flush=True)
    constrained = best is not None
    if best is not None:
        model.load_state_dict(best)

    def compare(part, encoded=None):
        encoded = encoded if encoded is not None else encode(part, prep)
        actual = [row["price_rub"] for row in part]
        return {"before": metrics(actual, np.exp(predict_log(base, encoded, prep))),
                "after": metrics(actual, np.exp(predict_log(model, encoded, prep)))}

    report = {"status": "experimental", "run": str(run.resolve()), "import": imported,
              "fresh_baseline_note": "Direct neural outputs on fresh features; the archive model does not validate current prices or years beyond its training range.",
              "fresh_splits": {name: len(part) for name, part in zip(("train", "validation", "test"), (fresh_train, fresh_valid, fresh_test))},
              "split_method": "deterministic grouped holdout; not a chronological market test",
              "split_ids": {name: [row["id"] for row in part] for name, part in zip(("train", "validation", "test"), (fresh_train, fresh_valid, fresh_test))},
              "validation": compare(fresh_valid, x_valid), "test": compare(fresh_test),
              "archive_test": compare(archive_test, x_archive_test), "epochs": epochs, "best_epoch": best_epoch,
              "archive_validation_constraint_satisfied": constrained, "replay_rows": len(replay),
              "trainable_parameters": sum(p.numel() for p in model.parameters() if p.requires_grad),
              "history": history, "active_model_changed": False}
    failures = promotion_failures(report)
    if not constrained:
        failures.append("Нет эпохи, удовлетворяющей ограничению ухудшения архивной validation.")
    report["promotion_failures"] = failures
    report["eligible_for_promotion"] = not failures
    archive_log_actual = np.log([row["price_rub"] for row in archive_test])
    for name, network in (("before", base), ("after", model)):
        coverage = np.mean(np.abs(predict_log(network, x_archive_test, prep) - archive_log_actual)
                           <= metadata["interval_log_radius"])
        report["archive_test"][name]["interval_90_coverage"] = float(coverage)
    metadata["evaluation"]["neural_test"] = report["archive_test"]["after"]
    metadata["evaluation"]["beats_baseline_median_ape"] = (
        report["archive_test"]["after"]["median_absolute_percentage_error"]
        < metadata["evaluation"]["median_baseline_test"]["median_absolute_percentage_error"])
    scopes = {}
    for row in fresh_train:
        key = row["brand"] + "|" + row["model"] + "|" + row["region"]
        scope = scopes.setdefault(key, {"date_max": row["as_of"], "year_max": row["year"], "rows": 0})
        scope["rows"] += 1
        scope["date_max"] = max(scope["date_max"], row["as_of"])
        scope["year_max"] = max(scope["year_max"], row["year"])
    metadata["finetuning"] = {"status": "experimental", "date_max": imported["date_max"],
                               "training_rows": len(fresh_train), "scopes": scopes,
                               "report_path": str((run / "report.json").resolve()),
                               "current_market_validated": False,
                               "fresh_test": report["test"],
                               "note": "Малая выборка; не подтверждает актуальность оценки всего рынка РФ."}
    candidate = run / "candidate"
    candidate.mkdir()
    torch.save(model.state_dict(), candidate / "weights.pt")
    (candidate / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    (candidate / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (run / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("run", "fresh_splits", "validation", "test", "archive_test", "promotion_failures", "active_model_changed")}, ensure_ascii=False, indent=2), flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path("output/cars.sqlite3"))
    parser.add_argument("--base-model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--archive", type=Path, default=Path("output/pricing/prepared.jsonl"))
    parser.add_argument("--output", type=Path, default=Path("output/pricing/finetune"))
    parser.add_argument("--epochs", type=int, default=80)
    args = parser.parse_args()
    finetune(args.source, args.base_model, archive=args.archive, output=args.output, epochs=args.epochs)
