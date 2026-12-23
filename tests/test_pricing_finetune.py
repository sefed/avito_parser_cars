import importlib.util
import unittest

from pricing.import_avito import convert_listing, identify


META = {"choices": {"brand": ["toyota", "mercedes-benz", "volkswagen"],
                    "region": ["москва", "московская область"]},
        "models_by_brand": {"toyota": ["camry"], "mercedes-benz": ["g-class"], "volkswagen": ["tharu"]}}


def listing(**overrides):
    row = {"id": "123", "title": "Toyota Camry 2.5 AT, 2018", "price_rub": 2500000,
           "year": 2018, "mileage_km": 80000, "location": "Москва, улица Пример, 1",
           "detail_fetched_at": "2026-12-02T10:00:00+00:00",
           "characteristics": {"condition": "Не битый", "engine_volume": "2.5 л",
                               "modification": "2.5 AT (181 л.с.)", "transmission": "Автомат",
                               "drive": "Полный", "body": "Внедорожник 5-дверный",
                               "fuel": "Бензин", "steering_wheel": "Левый"}}
    row.update(overrides)
    return row


class ParserImportTests(unittest.TestCase):
    def test_units_and_synonyms_are_aligned_and_not_damaged_is_accepted(self):
        row = convert_listing(listing(), META)
        self.assertEqual((row["brand"], row["model"], row["region"]), ("toyota", "camry", "москва"))
        self.assertEqual((row["power"], row["engine_volume"]), (181, 2.5))
        self.assertEqual((row["transmission"], row["drive"], row["body"]), ("акпп", "4wd", "джип/suv 5 дв."))
        self.assertEqual(row["as_of"], "2026-12-02")

    def test_missing_observation_date_is_not_replaced_by_today(self):
        with self.assertRaisesRegex(ValueError, "missing_observation_date"):
            convert_listing(listing(detail_fetched_at=None), META)

    def test_damaged_car_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unverified_condition"):
            convert_listing(listing(characteristics={"condition": "Битый"}), META)

    def test_russian_class_name_maps_to_existing_drom_category(self):
        self.assertEqual(identify("Mercedes-Benz G-класс AMG 4.0 AT, 2026", {}, META),
                         ("mercedes-benz", "g-class"))

    def test_unknown_model_variant_is_not_silently_merged(self):
        with self.assertRaisesRegex(ValueError, "unsupported_model"):
            identify("Volkswagen Tharu XR 1.5 AT, 2026", {}, META)

    def test_price_does_not_change_group_and_moscow_oblast_is_not_moscow(self):
        first = convert_listing(listing(location="Московская обл., Мытищи"), META)
        second = convert_listing(listing(price_rub=3000000, location="Московская обл., Мытищи"), META)
        self.assertEqual(first["region"], "московская область")
        self.assertEqual(first["group"], second["group"])


@unittest.skipUnless(importlib.util.find_spec("torch") and importlib.util.find_spec("numpy"), "requires pricing environment")
class FinetuningTests(unittest.TestCase):
    def test_same_configuration_never_crosses_split_boundaries(self):
        from pricing.finetune import grouped_split
        rows = [{"id": str(i), "group": str(i // 2)} for i in range(60)]
        parts = grouped_split(rows)
        groups = [set(row["group"] for row in part) for part in parts]
        self.assertFalse(groups[0] & groups[1] or groups[0] & groups[2] or groups[1] & groups[2])
        self.assertEqual(sum(map(len, parts)), len(rows))

    def test_tiny_improving_sample_is_not_eligible_for_promotion(self):
        from pricing.finetune import promotion_failures
        improved = {"before": {"median_absolute_percentage_error": 20}, "after": {"median_absolute_percentage_error": 10}}
        report = {"fresh_splits": {"train": 13, "validation": 3, "test": 3},
                  "validation": improved, "test": improved, "archive_test": improved}
        failures = promotion_failures(report)
        self.assertTrue(any("Недостаточно" in reason for reason in failures))
