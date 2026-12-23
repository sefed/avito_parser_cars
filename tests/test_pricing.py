"""Pricing checks run with .venv-pricing; parser tests require no ML dependencies."""

import importlib.util
import csv
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from pricing.features import archive_row, validate_car, vector_values


def raw_car(**overrides):
    row = {"Название машины": "Toyota Camry", "Год": "2018.0", "Цена": "2000000.0",
           "Дата размещения объявления": "2025-03-01", "Пробег": "100000.0",
           "Ссылка": "https://auto.drom.ru/moscow/toyota/camry/12345.html", "Регион": "Москва",
           "Объем двигателя": "2.5", "Мощность": "181.0", "Коробка передач": "АКПП",
           "Тип двигателя": "бензин", "Привод": "передний", "Руль": "левый", "Тип кузова": "седан"}
    row.update(overrides)
    return row


class PricingFeatureTests(unittest.TestCase):
    def test_real_archive_schema_normalizes_decimal_year_and_url_model(self):
        row = archive_row(raw_car())
        self.assertEqual((row["brand"], row["model"], row["year"]), ("toyota", "camry", 2018))
        self.assertEqual(row["region"], "москва")
        self.assertEqual(row["price_rub"], 2000000)

    def test_bad_price_damage_and_special_equipment_are_excluded(self):
        for overrides in ({"Цена": "nan"}, {"Цена": "1"}, {"Год": "2030"},
                          {"Пробег": "-1"}, {"Тип техники": "экскаватор"},
                          {"Особые отметки": "После ДТП"}, {"Состояние": "битый"}):
            with self.subTest(overrides=overrides):
                self.assertIsNone(archive_row(raw_car(**overrides)))

    def test_price_views_and_closed_flag_never_enter_features(self):
        original = archive_row(raw_car())
        changed = archive_row(raw_car(**{"Цена": "9000000", "Кол-во просмотров": "999999", "Скрыто": "1"}))
        self.assertEqual(vector_values(original), vector_values(changed))

    def test_same_listing_in_different_city_keeps_deduplication_identity(self):
        first = archive_row(raw_car())
        moved = archive_row(raw_car(**{"Ссылка": "https://auto.drom.ru/spb/toyota/camry/12345.html"}))
        self.assertEqual(first["id"], moved["id"])

    def test_input_validation_rejects_nonfinite_negative_and_fractional_year(self):
        base = archive_row(raw_car())
        for field, value in (("year", 2018.5), ("power", float("nan")), ("mileage_km", -10)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_car({**base, field: value})

    def test_preparation_accepts_long_csv_fields_and_deduplicates_ids(self):
        from pricing.prepare import prepare
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.csv"
            first = raw_car(**{"Особые отметки": "описание " * 20000})
            with source.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=first.keys())
                writer.writeheader()
                writer.writerow(first)
                for index in range(1, 1005):
                    row = raw_car(**{"Ссылка": f"https://auto.drom.ru/moscow/toyota/camry/{12345 + index}.html"})
                    writer.writerow(row)
                writer.writerow(first)
            target = Path(directory) / "prepared.jsonl"
            report = prepare(source, target, since="2024-01-01", max_rows=1000)
            self.assertEqual(report["eligible"], 1005)
            self.assertEqual(report["duplicate_listing"], 1)
            self.assertEqual(report["sampled"], 1000)


@unittest.skipUnless(importlib.util.find_spec("torch") and importlib.util.find_spec("numpy"),
                     "requires requirements-pricing.txt in .venv-pricing")
class PricingModelTests(unittest.TestCase):
    def test_time_split_has_no_shared_days_or_listing_ids(self):
        from pricing.train import chronological_split
        rows = [{**archive_row(raw_car()), "id": str(index),
                 "as_of": (date(2023, 1, 1) + timedelta(days=index // 3)).isoformat()}
                for index in range(1200)]
        parts = chronological_split(rows)
        for left, right in zip(parts, parts[1:]):
            self.assertLess(max(row["as_of"] for row in left), min(row["as_of"] for row in right))
        self.assertEqual(sum(map(len, parts)), len(rows))

    def test_preprocessor_does_not_learn_held_out_categories(self):
        from pricing.model import encode, fit_preprocessor
        rows = [archive_row(raw_car()) for _ in range(3)]
        prep = fit_preprocessor(rows)
        held_out = {**rows[0], "brand": "never seen", "model": "unseen", "power": None}
        categorical, numeric = encode([held_out], prep)
        self.assertEqual(categorical[0, 0].item(), 0)
        self.assertEqual(categorical[0, 1].item(), 0)
        self.assertTrue(numeric.isfinite().all().item())

    def test_duplicate_listing_across_dates_is_rejected(self):
        from pricing.train import chronological_split
        rows = [{**archive_row(raw_car()), "id": str(index),
                 "as_of": (date(2023, 1, 1) + timedelta(days=index)).isoformat()}
                for index in range(1200)]
        rows[-1]["id"] = rows[0]["id"]
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            chronological_split(rows)

    def test_local_api_health_prediction_and_cross_origin_rejection(self):
        from pricing.serve import make_server

        class Stub:
            def predict(self, car):
                return {"price_rub": 1234000, "reference_date": "2025-07-27"}

        server = make_server(Stub(), port=0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            address = f"http://127.0.0.1:{server.server_port}"
            with urllib.request.urlopen(address + "/health", timeout=5) as response:
                self.assertTrue(json.load(response)["model_loaded"])
            request = urllib.request.Request(address + "/api/predict", data=b'{}',
                                             headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=5) as response:
                self.assertEqual(json.load(response)["price_rub"], 1234000)
            request.add_header("Origin", "https://external.example")
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(request, timeout=5)
            self.assertEqual(raised.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=5)
