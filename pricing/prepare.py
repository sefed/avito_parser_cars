"""Memory-bounded reservoir sample over the ENTIRE CSV, not its first brands."""

import argparse
import csv
import hashlib
import json
import random
import time
from collections import Counter
from pathlib import Path

from pricing.download import DEFAULT_DATA, FILENAME
from pricing.features import archive_row


def prepare(source, target, *, since="2024-01-01", max_rows=80_000, seed=42):
    from datetime import date
    date.fromisoformat(since)
    if max_rows < 1000:
        raise ValueError("max_rows must be at least 1000")
    rng = random.Random(seed)
    sample, seen = [], set()
    counts = Counter()
    latest = ""
    earliest = "9999-12-31"
    last_report = time.monotonic()
    csv.field_size_limit(16 * 1024 * 1024)
    with Path(source).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"Цена", "Год", "Ссылка", "Дата размещения объявления", "Регион"}
        if not required <= set(reader.fieldnames or []):
            raise ValueError("Unrecognized Drom CSV header")
        for raw in reader:
            counts["scanned"] += 1
            if None in raw:
                counts["malformed_columns"] += 1
                continue
            if (raw.get("Дата размещения объявления") or "") < since:
                counts["before_since"] += 1
                continue
            row = archive_row(raw)
            if row is None:
                counts["invalid_or_excluded"] += 1
                continue
            key = hashlib.blake2b(row["id"].encode(), digest_size=16).digest()
            if key in seen:
                counts["duplicate_listing"] += 1
                continue
            seen.add(key)
            counts["eligible"] += 1
            latest, earliest = max(latest, row["as_of"]), min(earliest, row["as_of"])
            if len(sample) < max_rows:
                sample.append(row)
            else:
                index = rng.randrange(counts["eligible"])
                if index < max_rows:
                    sample[index] = row
            if time.monotonic() - last_report > 15:
                print(f"Scanned {counts['scanned']:,}; eligible {counts['eligible']:,}", flush=True)
                last_report = time.monotonic()
    if len(sample) < 1000:
        raise ValueError(f"Not enough valid recent passenger cars: {len(sample)}")
    sample.sort(key=lambda row: (row["as_of"], row["id"]))
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = target.with_suffix(".jsonl.tmp")
    with pending.open("w", encoding="utf-8") as stream:
        for row in sample:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    pending.replace(target)
    report = {**counts, "sampled": len(sample), "since": since, "date_min": earliest,
              "date_max": latest, "seed": seed, "source": str(Path(source).resolve()),
              "sampling": "uniform reservoir over all eligible rows in complete archive"}
    target.with_suffix(".report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=DEFAULT_DATA / FILENAME)
    parser.add_argument("--target", type=Path, default=Path("output/pricing/prepared.jsonl"))
    parser.add_argument("--since", default="2024-01-01")
    parser.add_argument("--max-rows", type=int, default=80_000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    prepare(args.source, args.target, since=args.since, max_rows=args.max_rows, seed=args.seed)
