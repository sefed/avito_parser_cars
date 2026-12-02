"""Session reuse and bounded recovery from temporary access restrictions."""

import math
import random
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

from avito import AccessBlocked, DETAIL, EMPTY, ITEM, ParseError, checked_page, is_avito, parse_search
from antibot import configure_context
from run_logging import logger, safe_url


MAX_WAIT = 300
RETRYABLE = {429, 500, 502, 503, 504}
PAGE_SIGNALS = {"search": f"{ITEM}, {EMPTY}", "detail": DETAIL}


def expand_detail_sections(page, browser_error):
    sections = (
        ('[data-marker="item-view/item-advanced-params"]', r"^(Все опции|Показать все опции)$"),
        ('[data-marker="item-view/item-description"], [data-marker="item-description/text"]',
         r"^(Читать полностью|Читать далее|Показать полностью|Развернуть)$"),
    )
    for selector, text in sections:
        try:
            button = page.locator(selector).get_by_role("button", name=re.compile(text, re.I)).first
            if button.is_visible():
                button.click(timeout=5000)
                # The observed 'Все опции' control expands already available DOM
                # data. Allow the render update to finish before taking HTML.
                page.wait_for_timeout(300)
                logger.info("Развёрнут дополнительный раздел карточки")
        except browser_error:
            logger.warning("Не удалось развернуть раздел карточки; сохраняются доступные данные")


def retry_delay(header, attempt):
    """Honor Retry-After; refuse long waits instead of retrying too early."""
    delay = min(MAX_WAIT, 10 * 2 ** min(attempt, 5)) + random.uniform(0, 2)
    if header:
        try:
            if header.strip().isascii() and header.strip().isdigit():
                requested = int(header.strip())
            else:
                when = parsedate_to_datetime(header)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                requested = (when - datetime.now(timezone.utc)).total_seconds()
            if requested > MAX_WAIT:
                raise ParseError(
                    f"Сервер просит подождать {requested:.0f} с. Повторите запуск позже."
                )
            delay = max(delay, requested)
        except (TypeError, ValueError, OverflowError):
            pass
    return min(MAX_WAIT, delay)


@contextmanager
def browser_loader(channel="msedge", debug=False, *, profile_dir=None,
                   manual_challenge=False, retries=2, interval=6.0, select_filters=False):
    if channel != "msedge":
        raise ValueError("Поддерживается Microsoft Edge (--browser msedge).")
    if retries < 0 or not math.isfinite(interval) or interval < 0:
        raise ValueError("Некорректные настройки повторов или интервала.")
    if manual_challenge and not sys.stdin.isatty():
        raise ParseError("Для ручной проверки нужен интерактивный терминал.")
    if select_filters and not sys.stdin.isatty():
        raise ParseError("Для выбора фильтров нужен интерактивный терминал.")
    try:
        from playwright.sync_api import Error, TimeoutError, sync_playwright
    except ImportError as error:
        raise ParseError("Установите зависимости: python -m pip install -r requirements.txt.") from error

    profile = Path(profile_dir or Path(".browser-profile/msedge"))
    try:
        with sync_playwright() as playwright:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(profile.resolve()), channel="msedge", headless=False,
                locale="ru-RU", no_viewport=True,
                args=["--disable-blink-features=AutomationControlled", "--accept-lang=ru-RU,ru"],
                ignore_default_args=["--enable-automation"],
            )
            try:
                configure_context(context)
                logger.info("Браузер запущен: Microsoft Edge, stealth, постоянный профиль")
                if debug:
                    print("[debug] browser=msedge | stealth=on | headed=on", file=sys.stderr)
                page = context.pages[0] if context.pages else context.new_page()
                last_navigation = None

                def load(url, listing=None):
                    nonlocal last_navigation
                    if not is_avito(url):
                        raise ParseError("Загрузка разрешена только по HTTPS-ссылкам Авито.")
                    kind = "search" if listing is None else "detail"
                    for attempt in range(retries + 1):
                        if last_navigation is not None:
                            pause = interval + random.uniform(0, 2)
                            time.sleep(max(0, pause - (time.monotonic() - last_navigation)))
                        last_navigation = time.monotonic()
                        retry_after = None
                        try:
                            logger.info("Запрос браузера: тип=%s попытка=%s/%s URL=%s",
                                        kind, attempt + 1, retries + 1, safe_url(url))
                            response = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                            if response is None or not is_avito(page.url):
                                raise ParseError("Пустой ответ или перенаправление за пределы Авито.")
                            status = response.status
                            retry_after = response.headers.get("retry-after")
                            logger.info("Ответ браузера: HTTP=%s URL=%s", status, safe_url(page.url))
                            if debug:
                                final_url = urlsplit(page.url)._replace(query="", fragment="").geturl()
                                try:
                                    title = page.title()
                                except Error:
                                    title = "недоступен"
                                print(f"[debug] {kind} | HTTP {status} | URL={final_url} | "
                                      f"title={title!r} | Retry-After={retry_after}", file=sys.stderr)
                            if status in RETRYABLE:
                                reason = f"HTTP {status}"
                            else:
                                if status in {401, 403, 439}:
                                    raise AccessBlocked(f"Авито ограничил доступ (HTTP {status}).")
                                if status in {404, 410} and listing is not None:
                                    return None, page.url
                                if status >= 400:
                                    raise ParseError(f"Авито вернул HTTP {status}.")
                                if "captcha" in urlsplit(page.url).path.casefold():
                                    raise AccessBlocked("Авито показал CAPTCHA.")
                                try:
                                    signals = (f'{PAGE_SIGNALS[kind]}, [data-marker="captcha"], '
                                               'form[action*="captcha"]')
                                    page.locator(signals).first.wait_for(state="attached", timeout=5_000)
                                except TimeoutError:
                                    pass
                                if not is_avito(page.url):
                                    raise ParseError("Перенаправление за пределы Авито.")
                                if kind == "detail":
                                    try:
                                        page.locator(
                                            '[data-marker="item-view/item-params"] li, '
                                            '[data-marker="item-view/item-description"], '
                                            '[data-marker="item-description/text"]'
                                        ).first.wait_for(state="attached", timeout=5000)
                                    except TimeoutError:
                                        logger.warning("Подробности карточки не появились за 5 секунд; проверяется доступная разметка")
                                    expand_detail_sections(page, Error)
                                    if not is_avito(page.url):
                                        raise ParseError("Перенаправление за пределы Авито.")
                                html = page.content()
                                checked_page(html)
                                return html, page.url
                        except AccessBlocked as error:
                            logger.warning("Блокировка браузера: %s", error)
                            if not manual_challenge or attempt == retries:
                                raise AccessBlocked(
                                    f"{error} Для ручного прохождения используйте "
                                    "--manual-challenge; при блокировке IP повторите позже."
                                ) from error
                            print(f"{error} Пройдите проверку в открытом браузере. "
                                  "Затем нажмите Enter здесь (Ctrl+C — остановить).", file=sys.stderr)
                            try:
                                logger.info("Ожидание ручной проверки в браузере")
                                input()
                                logger.info("Пользователь продолжил после ручной проверки")
                            except EOFError as error:
                                raise ParseError("Терминал закрыт во время ручной проверки.") from error
                            # Reload the original target, not a page opened by the user.
                            continue
                        except TimeoutError:
                            reason = "тайм-аут загрузки"
                            logger.warning("Тайм-аут загрузки браузера")
                        if attempt == retries:
                            raise ParseError(f"{reason}: исчерпаны повторы ({retries}).")
                        delay = retry_delay(retry_after, attempt)
                        logger.warning("Повтор браузера: причина=%s попытка=%s/%s пауза=%.1f с",
                                       reason, attempt + 1, retries, delay)
                        print(f"{reason}. Повтор {attempt + 1}/{retries} через {delay:.0f} с.",
                              file=sys.stderr)
                        time.sleep(delay)

                def load_with_filters(url, listing=None):
                    nonlocal select_filters
                    if not select_filters or listing is not None:
                        return load(url, listing)
                    load(url)
                    page.bring_to_front()
                    print(
                        "Выберите фильтры в открытой вкладке Edge: город, марку, модель, "
                        "цену, год, пробег, коробку передач и другие параметры.\n"
                        "Нажмите на Авито кнопку показа объявлений и дождитесь выдачи. "
                        "Оставайтесь в этой вкладке, затем нажмите Enter здесь "
                        "для начала сбора (Ctrl+C — отменить).",
                        file=sys.stderr,
                    )
                    logger.info("Ожидание выбора фильтров в браузере")
                    try:
                        input()
                    except EOFError as error:
                        raise ParseError("Терминал закрыт во время выбора фильтров.") from error
                    # input() pauses Playwright's event dispatch, so page.url may
                    # still contain the URL from before the user's navigation.
                    selected_url = page.evaluate("window.location.href")
                    if not is_avito(selected_url):
                        raise ParseError("После выбора фильтров нужна HTTPS-страница выдачи Авито.")
                    path = urlsplit(selected_url).path
                    if not any(part == "avtomobili" or part.startswith("avtomobili-")
                               for part in path.split("/")):
                        raise ParseError("Откройте выдачу категории «Автомобили» и повторите запуск.")
                    # Reload the applied search URL through the normal recovery path.
                    # All subsequent pagination and detail requests use this session.
                    html, actual_url = load(selected_url)
                    parse_search(html, actual_url)
                    select_filters = False
                    logger.info("Фильтры выбраны: URL=%s", safe_url(actual_url))
                    return html, actual_url

                yield load_with_filters if select_filters else load
            finally:
                context.close()
                logger.info("Работа браузерного загрузчика завершена")
    except Error as error:
        reason = str(error).splitlines()[0]
        raise ParseError(f"Ошибка браузера. {reason}") from error
