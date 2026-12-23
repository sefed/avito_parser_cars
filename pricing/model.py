"""Small CPU embedding network and train-only fitted preprocessing."""

from collections import Counter

import numpy as np
import torch
from torch import nn

from pricing.features import CATEGORICAL, NUMERIC, text, vector_values


def category(row, field):
    value = text(row.get(field))
    return text(row.get("brand")) + "|" + value if field == "model" and value else value


def fit_preprocessor(rows):
    vocabs = {}
    for field in CATEGORICAL:
        counts = Counter(category(row, field) for row in rows)
        vocabs[field] = {value: index + 1 for index, value in enumerate(sorted(
            value for value, count in counts.items() if value and count >= 2))}
    raw = np.array([vector_values(row) for row in rows], dtype=np.float32)
    means = np.nanmean(raw, axis=0)
    means = np.nan_to_num(means, nan=0.0)
    filled = np.where(np.isfinite(raw), raw, means)
    std = filled.std(axis=0)
    std = np.where(std > 1e-5, std, 1.0)
    y = np.log([row["price_rub"] for row in rows])
    return {"vocabs": vocabs, "numeric_mean": means.tolist(), "numeric_std": std.tolist(),
            "target_mean": float(y.mean()), "target_std": max(float(y.std()), 0.1)}


def encode(rows, prep):
    categorical = np.array([[prep["vocabs"][field].get(category(row, field), 0)
                             for field in CATEGORICAL] for row in rows], dtype=np.int64)
    raw = np.array([vector_values(row) for row in rows], dtype=np.float32)
    missing = ~np.isfinite(raw)
    filled = np.where(missing, np.array(prep["numeric_mean"]), raw)
    numeric = np.concatenate(((filled - prep["numeric_mean"]) / prep["numeric_std"], missing), axis=1)
    return torch.from_numpy(categorical), torch.tensor(numeric, dtype=torch.float32)


class PriceNet(nn.Module):
    def __init__(self, prep):
        super().__init__()
        sizes = [len(prep["vocabs"][field]) + 1 for field in CATEGORICAL]
        dimensions = [min(24, max(3, int(size ** 0.5) * 2)) for size in sizes]
        self.embeddings = nn.ModuleList(nn.Embedding(size, dim) for size, dim in zip(sizes, dimensions))
        self.layers = nn.Sequential(nn.Linear(sum(dimensions) + 2 * len(NUMERIC), 256), nn.ReLU(),
                                    nn.Dropout(0.05), nn.Linear(256, 128), nn.ReLU(),
                                    nn.Linear(128, 64), nn.ReLU(), nn.Linear(64, 1))

    def forward(self, categorical, numeric):
        parts = [layer(categorical[:, index]) for index, layer in enumerate(self.embeddings)]
        return self.layers(torch.cat([*parts, numeric], dim=1)).squeeze(1)


@torch.inference_mode()
def predict_log(model, encoded, prep, batch_size=4096):
    model.eval()
    categorical, numeric = encoded
    outputs = [model(categorical[index:index + batch_size], numeric[index:index + batch_size]).numpy()
               for index in range(0, len(categorical), batch_size)]
    return np.concatenate(outputs) * prep["target_std"] + prep["target_mean"]
