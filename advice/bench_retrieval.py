"""Reproducible retrieval comparison against a small manually labeled fixture."""
import argparse
from statistics import median
from time import perf_counter

from .retrieval import load_reference, retrieve
from .vectors import CACHE, update

VESTA = {
    "brand": "LADA", "model": "Vesta", "generation": "I (2015—2022)",
    "engine_volume": "1.6", "fuel": "Бензин", "power": "106",
    "transmission": "Механика", "body": "Седан", "drive": "Передний", "year": 2021,
}
CASES = [
    ("exact configuration", VESTA, "масло", ("vesta-2021-oil",)),
    ("adjacent engine", dict(VESTA, engine_volume="1.8", power="122"), "масло", ()),
    ("adjacent gearbox", dict(VESTA, transmission="Автомат"), "масло", ()),
    ("unknown gearbox", dict(VESTA, transmission=None), "масло", ()),
    ("known, unsupported topic", VESTA, "турбина интеркулер", ()),
    ("general history", VESTA, "история документы", ("general-history",)),
    ("general recall", VESTA, "отзывная кампания", ("general-recalls",)),
    ("specific then general", VESTA, "двигатель", ("vesta-2021-oil", "general-inspection")),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vectors", action="store_true", help="Use live local embedding model")
    parser.add_argument("--rebuild", action="store_true", help="Rebuild vectors first")
    parser.add_argument("--repeat", type=int, default=5)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    reference = load_reference()
    if args.rebuild:
        start = perf_counter()
        update(reference)
        print(f"Embedding cache rebuild: {perf_counter()-start:.3f} s")
    if args.vectors and not CACHE.exists():
        parser.error("Use --rebuild or python -m advice.vectors first")
    for method in ["exact", "fts"] + (["vectors"] if args.vectors else []):
        times, hits, total, wrong, returned, negative_failures = [], 0, 0, 0, 0, 0
        first_correct, positives = 0, 0
        print(f"\n{method}")
        for name, car, query, expected in CASES:
            for _ in range(args.repeat):
                start = perf_counter()
                records, _ = retrieve(car, query=query, reference=reference, method=method)
                times.append((perf_counter() - start) * 1000)
            ordered = [r["id"] for r in records]
            actual = set(ordered)
            expected_ids = set(expected)
            hits += len(actual & expected_ids)
            total += len(expected)
            wrong += len(actual - expected_ids)
            returned += len(actual)
            negative_failures += int(not expected and bool(actual))
            if expected:
                positives += 1
                first_correct += int(bool(ordered) and ordered[0] == expected[0])
            print(f"  {name}: {ordered} expected {list(expected)}")
        print(f"  recall={hits}/{total}; precision={returned-wrong}/{returned}; "
              f"top1={first_correct}/{positives}; negative false positives={negative_failures}; "
              f"median={median(times):.2f} ms")


if __name__ == "__main__":
    main()
