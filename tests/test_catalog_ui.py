"""Локальная проверка интерфейса без запуска сервера и без запросов к Авито."""

import os
import unittest
from contextlib import contextmanager
from pathlib import Path


@unittest.skipUnless(os.environ.get("AVITO_CATALOG_SMOKE") == "1", "requires Edge and Playwright")
class CatalogUITests(unittest.TestCase):
    @contextmanager
    def catalog(self, rows):
        from playwright.sync_api import sync_playwright

        design = Path(__file__).resolve().parents[1] / "design"

        def respond(route):
            name = route.request.url.removeprefix("http://localhost/")
            if name == "api/cars":
                route.fulfill(json=rows)
            elif name.startswith("api/cars/"):
                row = next((row for row in rows if row["id"] == name.split("/")[2]), {})
                route.fulfill(json=dict(photos=[], parameters={}, equipment={}, seller={}, history=[],
                                        advice=row.get("advice")))
            elif name in ("", "style.css", "details.css", "prototype.js", "details.js", "search.js"):
                route.fulfill(path=design / (name or "index.html"))
            else:
                route.abort()

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page()
            page.set_default_timeout(4000)
            page.route("**/*", respond)
            page.goto("http://localhost/")
            page.wait_for_selector("article .assessment")
            try:
                yield page
            finally:
                browser.close()

    def test_assessment_and_discount_filter(self):
        rows = [
            dict(id=str(i), brand="Audi", model="80", year=1991, price=price, condition="Не битый")
            for i, price in enumerate([100000, 95000, 100000, 105000, 100000])
        ]
        rows.append(dict(rows[0], id="5", condition="Битый"))
        # Вердикт модели намеренно расходится с положением цены относительно медианы.
        rows.append(dict(rows[0], id="6", price=120000, ai_assessment={
            "verdict": "Выгодно", "tags": ["Один владелец"], "explanation": "Тестовый вывод <b>модели</b>."
        }))
        with self.catalog(rows) as page:
            self.assertEqual(page.locator("nav a").all_text_contents(), ["Каталог"])
            cards = page.locator("article .assessment")
            self.assertEqual(cards.count(), len(rows))
            self.assertIn("Близко к медиане", cards.nth(0).inner_text())
            self.assertIn("Выше медианы", cards.nth(3).inner_text())
            self.assertNotIn("Невыгодно", cards.nth(3).inner_text())
            self.assertIn("Битый", cards.nth(5).inner_text())
            self.assertIn("Мало аналогов", cards.nth(5).inner_text())
            self.assertIn("Оценка нейросети", cards.nth(6).inner_text())
            self.assertIn("Выгодно", cards.nth(6).inner_text())
            page.click('button[data-action="open"][data-id="6"]')
            self.assertIn("выше медианы", page.inner_text(".asking"))
            self.assertIn("Выгодно", page.inner_text(".forecast"))
            self.assertIn("Тестовый вывод <b>модели</b>", page.inner_text(".forecast"))
            page.keyboard.press("Escape")
            page.select_option("#sort", "deal")
            self.assertEqual(cards.count(), len(rows))
            self.assertIn("Ниже медианы", cards.first.inner_text())
            self.assertNotIn("Выгодно", cards.first.inner_text())
            page.check('[name="discount"]')
            self.assertEqual(cards.count(), 1)
            self.assertIn("По низу рынка", cards.first.inner_text())
            page.click('article h2 button')
            self.assertIn("Медиана цен аналогов", page.inner_text(".forecast"))
            self.assertNotIn("Выгодно", page.inner_text(".forecast"))

    def test_buyer_advice_late_response_and_text_rendering(self):
        def checklist(label):
            return dict(status="checklist", coverage="model", mileage_km=200000,
                        focus="Риск износа трансмиссии",
                        checks=[dict(id="specific", check=label, risk="Риск износа трансмиссии",
                        mileage_priority="high", mileage_basis="Контроль после 100 тыс. км",
                        why="Причина", source="https://example.com/source", source_kind="review")],
                        question=None, seller_claims=[], unknowns=[])

        rows = [dict(id=str(i), brand="Audi", model="80", year=1991, price=100000,
                     advice=checklist("Чек-лист " + str(i))) for i in (1, 2)]
        with self.catalog(rows) as page:
            # Hold the first POST until after a different detail dialog opens.
            page.evaluate("""() => {
                const original = window.fetch;
                window.adviceRequests = 0;
                window.fetch = (url, options) => {
                    if (!url.endsWith('/advice')) return original(url, options);
                    window.adviceRequests++;
                    return new Promise(resolve => {
                        window.finishAdvice = data => resolve(new Response(JSON.stringify(data)));
                    });
                };
            }""")
            page.click('button[data-action="open"][data-id="1"]')
            page.wait_for_selector('.buyer-advice:not([hidden])')
            self.assertIn("Чек-лист 1", page.inner_text(".buyer-advice"))
            self.assertIn("Риск износа трансмиссии", page.inner_text(".buyer-advice"))
            self.assertIn("Приоритет по пробегу", page.inner_text(".buyer-advice"))
            self.assertEqual(page.evaluate("window.adviceRequests"), 0)
            page.click(".advice-explain")
            page.wait_for_function("window.adviceRequests === 1")
            page.keyboard.press("Escape")
            page.click('button[data-action="open"][data-id="2"]')
            page.wait_for_selector('.buyer-advice:not([hidden])')
            response = dict(checklist("Старый ответ"), status="ok", seller_claims=["<b>Цитата</b>"])
            page.evaluate("data => window.finishAdvice(data)", response)
            page.wait_for_timeout(100)
            self.assertIn("Чек-лист 2", page.inner_text(".buyer-advice"))
            self.assertNotIn("Старый ответ", page.inner_text(".buyer-advice"))
            page.click(".advice-explain")
            page.wait_for_function("window.adviceRequests === 2")
            page.evaluate("data => window.finishAdvice(data)", response)
            page.wait_for_function("document.querySelector('.advice-status').textContent === 'Разбор готов.'")
            self.assertIn("<b>Цитата</b>", page.inner_text(".buyer-advice"))
            self.assertEqual(page.locator(".advice-content b").count(), 0)

    def test_historical_neural_price_and_unavailable_estimate(self):
        rows = [dict(id="1", brand="Audi", model="80", year=1991, price=200000, ai_assessment={
            "price_rub": 250000, "range_rub": [180000, 320000], "delta_percent": -20,
            "verdict": "Ниже оценки", "reference_date": "2025-07-13",
            "current_market_supported": False, "warnings": ["Архивная оценка"]
        }), dict(id="2", brand="Audi", model="80", year=2026, price=500000, ai_assessment={
            "unavailable": "Год автомобиля новее обучающих данных."
        })]
        with self.catalog(rows) as page:
            cards = page.locator("article .assessment")
            self.assertIn("Историческая оценка", cards.first.inner_text())
            self.assertIn("250", cards.first.inner_text())
            self.assertIn("-20%", cards.first.inner_text())
            self.assertIn("оценка недоступна", cards.nth(1).inner_text())
            page.click('button[data-action="open"][data-id="1"]')
            self.assertIn("Расчётный диапазон", page.inner_text(".forecast"))
            self.assertIn("Архивная оценка", page.inner_text(".forecast"))
            page.keyboard.press("Escape")
            page.click('button[data-action="open"][data-id="2"]')
            self.assertIn("Год автомобиля новее обучающих данных.", page.inner_text(".forecast"))

    def test_generation_filter(self):
        base = dict(brand="Audi", model="80", price=100000, year=1991)
        rows = [
            dict(base, id="1", generation="B3 (1986—1991)"),
            dict(base, id="2", generation="B4 (1991—1996)"),
            dict(base, id="3", generation="B4 (1991—1996)", year=1995),
            dict(base, id="4", generation="B4 (1991—1996)", year=1996),
            dict(base, id="5", generation=None),
            dict(base, id="6", generation="B2 (1978—1986)", is_active=0),
            dict(base, id="7", model="Q7", generation="G8 (2026—2026)"),
            dict(base, id="8", brand="Volga", model="K50", generation="I рестайлинг (2026—2026)"),
            dict(base, id="9", brand="Volga", model="K50", generation="I (2026—2026)"),
        ]
        with self.catalog(rows) as page:
            generation = page.locator('#filters select[name=generation]')
            options = generation.locator('option')
            self.assertTrue(generation.is_disabled())
            page.select_option('[name=brand]', 'Audi')
            self.assertTrue(generation.is_disabled())
            page.select_option('[name=model]', '80')
            self.assertEqual(options.all_text_contents(), ['Все поколения', 'B4 (1991–1996)', 'B3 (1986–1991)'])
            cards = page.locator('#results article')
            self.assertEqual(cards.count(), 5)
            generation.select_option(label='B4 (1991–1996)')
            self.assertEqual(page.locator('#results [data-action=open]').evaluate_all(
                'buttons=>buttons.map(b=>b.dataset.id)'), ['2', '3', '4'])
            page.fill('[name=year0]', '1995')
            self.assertEqual(cards.count(), 2)
            page.fill('[name=price1]', '99999')
            self.assertEqual(cards.count(), 0)
            page.fill('[name=price1]', '')
            page.click('a[href="#compare"]')
            page.wait_for_selector('header a[href="#compare"].active')
            page.click('nav a[href="#catalog"]')
            page.wait_for_selector('nav a[href="#catalog"].active')
            self.assertEqual(generation.input_value(), 'B4 (1991—1996)')
            self.assertEqual(cards.count(), 2)
            page.select_option('[name=model]', 'Q7')
            self.assertEqual(generation.input_value(), '')
            self.assertEqual(options.all_text_contents(), ['Все поколения', 'G8 (2026)'])
            generation.select_option(index=1)
            page.select_option('[name=brand]', 'Volga')
            self.assertEqual(generation.input_value(), '')
            self.assertEqual(options.all_text_contents(), ['Все поколения', 'I (2026)', 'I рестайлинг (2026)'])
            page.fill('[name=year0]', '')
            generation.select_option(label='I рестайлинг (2026)')
            self.assertEqual(cards.count(), 1)
            page.click('.filterHead [data-action=reset]')
            self.assertTrue(generation.is_disabled())
            self.assertEqual(generation.input_value(), '')
            self.assertEqual(cards.count(), 8)

    def test_header_search_and_history(self):
        base = dict(brand="Audi", model="80", price=100000, generation="B3 (1986—1991)", region="Москва")
        rows = [dict(base, id="12345"), dict(base, id="23456", region="Тула"),
                dict(base, id="34567", generation="B4 (1991—1996)"),
                dict(base, id="45678", model="Q7", generation=None, location="Москва, ул. Тестовая, 80")]
        with self.catalog(rows) as page:
            search = page.locator('header #search')
            cards = page.locator('#results article')
            for term in ("ауди 80 б3", "audi 80 B3", "Ауид 80 B3", "ауди80 б3"):
                search.fill(term)
                self.assertEqual(cards.count(), 2, term)
            search.fill("Ауди 80 Москва")
            self.assertEqual(cards.count(), 2)
            search.press("Enter")
            search.fill("")
            self.assertIn("Ауди 80 Москва", page.inner_text("#suggestions"))
            search.press("ArrowDown")
            search.press("Enter")
            self.assertEqual(search.input_value(), "Ауди 80 Москва")
            search.fill("Ауди 80 Б")
            page.locator('#suggestions [data-value="Audi 80 B3"]').click()
            self.assertEqual(cards.count(), 2)
            search.fill("12345")
            self.assertEqual(cards.count(), 1)
            self.assertEqual(cards.locator('h2 button').get_attribute("data-id"), "12345")
            search.fill("Audi 80 B5")
            self.assertEqual(cards.count(), 0)
            page.click('#theme')
            page.reload()
            self.assertTrue(page.locator('html.dark').count())

    def test_advanced_filters_and_previews(self):
        from datetime import date

        base = dict(brand="Audi", model="80", year=1990, price=180000, power="90 л.с.", fuel="Бензин",
                    generation="B3 (1986—1991)", condition="Не битый", seller_type="Компания")
        images = [f"data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='{size}' height='8'/>"
                  for size in (8, 9)]
        rows = [dict(base, id="1", seller_rating="4.9", previous_price=200000,
                     equipment={"Обогрев": ["Зеркал"], "Электропривод": ["Зеркал"]},
                     published_on=date.today().isoformat(), is_active=1,
                     preview=images, cover=images[0], photo_count=2),
                dict(base, id="2", equipment={"Обогрев": ["Зеркал"]}, power="120 л.с."),
                dict(base, id="3", equipment={"Электропривод": ["Зеркал"]}, power=None)]
        with self.catalog(rows) as page:
            cards = page.locator('#results article')
            self.assertEqual(page.locator('#advanced details[open]').count(), 0)
            self.assertEqual(cards.first.locator('.status').inner_text(), 'Новое')
            self.assertIn("200", cards.first.inner_text())
            photo = cards.first.locator('.preview')
            rect = photo.bounding_box()
            page.mouse.move(rect["x"] + rect["width"] * .7, rect["y"] + 60)
            page.wait_for_selector('.preview .angle')
            page.mouse.move(10, 10)
            self.assertEqual(page.locator('.preview .angle').count(), 0)
            cards.first.locator('h2 button').click()
            page.keyboard.press("Escape")
            self.assertEqual(cards.first.locator('.status').inner_text(), 'Просмотрено')
            page.get_by_text("Комплектация и опции", exact=True).click()
            page.fill('#optionSearch', 'зеркал')
            for i in range(2):
                page.locator('#equipment input').nth(i).check()
            self.assertEqual(cards.count(), 1)
            page.locator('#chips button').first.click()
            self.assertEqual(cards.count(), 2)
            page.locator('#chips button').first.click()
            self.assertEqual(cards.count(), 3)
            page.get_by_text("Двигатель и трансмиссия", exact=True).click()
            page.fill('[name=hp1]', '100')
            self.assertEqual(cards.count(), 1)
            page.locator('#chips button').click()
            page.get_by_text("Продавец и публикация", exact=True).click()
            page.select_option('[name=rating]', '4.8')
            page.select_option('[name=days]', '1')
            page.check('[name=active]')
            page.get_by_text("Цена и оценка", exact=True).click()
            page.check('[name=reduced]')
            self.assertEqual(cards.count(), 1)
            page.click('.filterHead [data-action=reset]')
            self.assertEqual(cards.count(), 3)
            self.assertEqual(page.locator('#chips button').count(), 0)
