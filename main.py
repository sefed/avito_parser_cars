import argparse
import sys
import math
import os
import time
import traceback
from pathlib import Path
from itertools import count
from contextlib import nullcontext
from urllib.parse import urlsplit


from avito import ArchivedListing, ID_SUFFIX, ParseError, UnrecognizedCard, is_avito, parse_detail, parse_search
from browser import browser_loader
from storage import save
from tracking import INACTIVE_SOURCES, listings_to_check, utc_now
from run_logging import RunLog, logger, safe_url
from postgres_storage import PostgresStorageError, postgres_writer, sync_postgres, validate_dsn


DEFAULT_URL = "https://www.avito.ru/moskva/avtomobili"
POSTGRES_FILE = Path(__file__).resolve().with_name(".env.postgres")


def postgres_dsn_for(name):
    if name in os.environ or name != "AVITO_POSTGRES_DSN":
        return os.environ.get(name)
    try:
        return POSTGRES_FILE.read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        return None
    except UnicodeError:
        raise PostgresStorageError("Проверьте кодировку UTF-8 файла .env.postgres.") from None


def load_card(load, listing):
    logger.info("Загрузка карточки: id=%s", listing.id)
    detail, actual_url = load(listing.url, listing)
    offline = listing.source == "html"
    if not offline:
        suffix = ID_SUFFIX.search(urlsplit(actual_url).path)
        if (suffix and suffix[1] != listing.id) or (not suffix and actual_url != listing.url):
            raise UnrecognizedCard(f"Адрес страницы не соответствует карточке {listing.id}.")
    if detail is None:
        if not offline:
            listing.source = "http_404_410"
        logger.warning("Карточка недоступна: id=%s", listing.id)
        print(f"Карточка {listing.id} недоступна.", file=sys.stderr)
    else:
        try:
            listing = parse_detail(detail, listing)
            if not offline:
                listing.source = "detail"
            logger.info("Карточка разобрана: id=%s параметров=%s групп_опций=%s фото=%s",
                        listing.id, len(listing.parameters), len(listing.equipment), len(listing.photo_urls))
        except ArchivedListing:
            if not offline:
                listing.source = "archive"
            logger.info("Карточка снята с публикации: id=%s", listing.id)
    listing.observed_at = utc_now()
    return listing


def collect(load, url, args, results, on_listing=None):
    visited = set()
    for page_number in count(1):
        if not url or url in visited or (args.pages is not None and page_number > args.pages):
            break
        visited.add(url)
        logger.info("Загрузка выдачи: страница=%s URL=%s", page_number, safe_url(url))
        html, actual_url = load(url)
        visited.add(actual_url)
        listings, url = parse_search(html, actual_url)
        observed_at = utc_now()
        logger.info("Выдача разобрана: страница=%s объявлений=%s следующая_страница=%s",
                    page_number, len(listings), bool(url))
        for listing in listings:
            if listing.id in results:
                continue
            listing.observed_at = observed_at
            if getattr(args, "html", None):
                listing.source = "html"
            results[listing.id] = listing
            if args.details:
                results[listing.id] = load_card(load, listing)
            if on_listing is not None:
                on_listing(results[listing.id])
            if args.limit is not None and len(results) >= args.limit:
                logger.info("Достигнут лимит объявлений: %s", args.limit)
                return


def positive(value):
    count = int(value)
    if count < 1:
        raise argparse.ArgumentTypeError("укажите целое число больше нуля")
    return count


def nonnegative(value):
    count = int(value)
    if count < 0:
        raise argparse.ArgumentTypeError("укажите целое число не меньше нуля")
    return count


def seconds(value):
    duration = float(value)
    if not math.isfinite(duration) or duration < 0:
        raise argparse.ArgumentTypeError("укажите конечное число секунд не меньше нуля")
    return duration


def _run():
    parser = argparse.ArgumentParser(description="Выгрузка автомобильных объявлений Авито в CSV и SQLite.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--url", help="HTTPS-ссылка на выдачу автомобилей с фильтрами.")
    source.add_argument("--html", type=Path, help="Локальный HTML выдачи. Сеть не используется.")
    source.add_argument("--export-only", action="store_true", help="Обновить структуру таблиц из имеющейся SQLite-базы без запросов к Авито.")
    source.add_argument("--check-activity", action="store_true",
                        help="Проверить сохранённые в SQLite ссылки, начиная с давно не проверявшихся.")
    parser.add_argument("--select-filters", action="store_true",
                        help="Перед сбором выбрать фильтры на Авито в открытом Edge и нажать Enter в терминале.")
    parser.add_argument("--pages", type=positive, help="Максимум страниц выдачи; по умолчанию все страницы.")
    parser.add_argument("--limit", type=positive, help="Максимум объявлений за запуск; по умолчанию без ограничения.")
    parser.add_argument("--details", action=argparse.BooleanOptionalAction, default=True,
                        help="Заходить в карточки и собирать подробности (включено по умолчанию); --no-details — только выдача.")
    parser.add_argument(
        "--browser", choices=("msedge",), default="msedge",
        help="Microsoft Edge — поддерживаемый браузер.",
    )
    parser.add_argument("--output-dir", type=Path, default=Path("output"), help="Каталог CSV и SQLite.")
    parser.add_argument("--log-dir", type=Path, default=Path("output/logs"), help="Каталог логов запусков, по умолчанию output/logs.")
    postgres = parser.add_mutually_exclusive_group()
    postgres.add_argument("--postgres", dest="postgres_env", action="store_const", const="AVITO_POSTGRES_DSN",
                          help="Дополнительно сохранить данные в PostgreSQL; подключение из AVITO_POSTGRES_DSN.")
    postgres.add_argument("--postgres-env", dest="postgres_env", metavar="NAME",
                          help="Дополнительно сохранить данные в PostgreSQL; имя переменной окружения со строкой подключения.")
    postgres.add_argument("--no-postgres", dest="postgres_env", action="store_const", const="",
                          help="Собирать только в локальные CSV и SQLite, без PostgreSQL.")
    parser.add_argument("--debug", action="store_true", help="Показать диагностику загрузки страниц Авито.")
    parser.add_argument("--stealth", action="store_true", default=True, help="Stealth всегда включён; флаг сохранён для совместимости.")
    parser.add_argument("--manual-challenge", action="store_true", help="Ждать ручного прохождения проверки в Edge.")
    parser.add_argument("--profile-dir", type=Path, help="Отдельный профиль; по умолчанию .browser-profile/<браузер> или scrapling-<браузер>.")
    parser.add_argument("--retries", type=nonnegative, default=2, help="Число повторов загрузки, по умолчанию 2.")
    parser.add_argument("--interval", type=seconds, default=6, help="Минимальная пауза между переходами, по умолчанию 6 секунд (плюс 0–2 с).")
    args = parser.parse_args()
    if args.check_activity and (args.select_filters or args.pages or not args.details or args.postgres_env):
        parser.error("--check-activity несовместим с фильтрами, --pages, --no-details и PostgreSQL")
    if args.select_filters and (args.html or args.export_only):
        parser.error("--select-filters доступен только для поиска на Авито, без --html и --export-only")
    url = args.url if args.url is not None else DEFAULT_URL
    if not is_avito(url):
        parser.error("--url должен быть HTTPS-ссылкой на avito.ru")
    if args.html:
        if args.pages not in (None, 1):
            parser.error("--html поддерживает одну страницу выдачи")
        args.pages = 1

    logger.info(
        "Параметры: режим=%s browser=%s pages=%s limit=%s details=%s retries=%s interval=%s",
        "SQLite" if args.export_only else "HTML" if args.html else "activity" if args.check_activity else "online", args.browser,
        args.pages if args.pages is not None else "все",
        args.limit if args.limit is not None else "без ограничения", args.details, args.retries, args.interval,
    )

    results = {}
    exit_code = 0
    postgres_dsn = None
    try:
        if args.postgres_env:
            candidate_dsn = postgres_dsn_for(args.postgres_env)
            if not candidate_dsn:
                hint = "Запустите setup_postgres.bat или " if args.postgres_env == "AVITO_POSTGRES_DSN" else ""
                raise PostgresStorageError(
                    f"{hint}задайте переменную {args.postgres_env} со строкой подключения PostgreSQL "
                    "или используйте --no-postgres для локального сбора."
                )
            validate_dsn(candidate_dsn)
            postgres_dsn = candidate_dsn
            logger.info("Сохранение PostgreSQL включено")
        if args.export_only:
            if not (args.output_dir / "cars.sqlite3").is_file():
                raise ParseError("Для --export-only нужна существующая cars.sqlite3 в --output-dir.")
        elif args.html:
            def load_local(source_url, listing=None):
                if listing is None:
                    logger.info("Чтение локальной выдачи")
                    return args.html.read_text(encoding="utf-8-sig"), source_url
                detail = args.html.with_name(f"{listing.id}.html")
                try:
                    logger.info("Чтение локальной карточки: id=%s", listing.id)
                    return detail.read_text(encoding="utf-8-sig"), source_url
                except FileNotFoundError:
                    return None, source_url

            collect(load_local, url, args, results)
        else:
            targets = listings_to_check(args.output_dir, args.limit) if args.check_activity else None
            if targets == []:
                print("В SQLite нет объявлений для проверки.")
                return 0
            with (postgres_writer(postgres_dsn) if postgres_dsn else nullcontext(None)) as write, browser_loader(
                args.browser, debug=args.debug, profile_dir=args.profile_dir,
                manual_challenge=args.manual_challenge, retries=args.retries, interval=args.interval,
                select_filters=args.select_filters,
            ) as load:
                if args.check_activity:
                    for listing in targets:
                        try:
                            results[listing.id] = load_card(load, listing)
                        except UnrecognizedCard as error:
                            logger.warning("Проверка пропущена: id=%s причина=%s", listing.id, error)
                            print(f"Статус {listing.id} не изменён. {error}", file=sys.stderr)
                            exit_code = 1
                else:
                    collect(load, url, args, results, on_listing=write)
    except (ParseError, OSError, UnicodeError) as error:
        logger.error("Сбор остановлен: %s; собрано=%s", error, len(results))
        print(f"Сбор остановлен. {error}", file=sys.stderr)
        exit_code = 1
    except KeyboardInterrupt:
        logger.warning("Сбор прерван пользователем; собрано=%s", len(results))
        print("Сбор прерван пользователем.", file=sys.stderr)
        exit_code = 130

    if results or not exit_code:
        try:
            logger.info("Сохранение результатов: собрано=%s каталог=%s", len(results), args.output_dir)
            total = save(results.values(), args.output_dir)
        except (OSError, ValueError) as error:
            logger.error("Ошибка записи результатов: %s", error)
            print(f"Ошибка записи результатов. {error}", file=sys.stderr)
            return 1
        if args.export_only:
            print(f"Таблицы обновлены. Всего объявлений: {total}.")
        elif args.check_activity:
            inactive = sum(ad.source in INACTIVE_SOURCES for ad in results.values())
            print(f"Проверено: {len(results)}. Активно: {len(results) - inactive}. Недоступно: {inactive}.")
        else:
            print(f"Собрано за запуск {len(results)}. Всего в выгрузке {total}.")
        print(f"Результаты сохранены в {args.output_dir.resolve()}")
        logger.info("Результаты сохранены: собрано=%s всего_в_выгрузке=%s", len(results), total)
        if postgres_dsn:
            try:
                logger.info("Синхронизация локальной базы с PostgreSQL")
                synced = sync_postgres(args.output_dir / "cars.sqlite3", postgres_dsn)
                logger.info("PostgreSQL: обработано=%s всего=%s", synced.processed, synced.total)
                print(f"PostgreSQL: обработано {synced.processed}, всего объявлений {synced.total}.")
            except (PostgresStorageError, OSError) as error:
                logger.error("Ошибка синхронизации PostgreSQL: %s", error)
                print(f"Не удалось сохранить в PostgreSQL. {error}", file=sys.stderr)
                return 1
    return exit_code


def main():
    # Open the log before full argument validation so CLI errors also have a log.
    bootstrap = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    bootstrap.add_argument("--log-dir", type=Path, default=Path("output/logs"))
    bootstrap.add_argument("--debug", action="store_true")
    try:
        options, _ = bootstrap.parse_known_args()
    except argparse.ArgumentError:
        options = argparse.Namespace(log_dir=Path("output/logs"), debug=False)
    try:
        run_log = RunLog(options.log_dir, debug=options.debug)
        with run_log:
            started = time.monotonic()
            logger.info("Начало запуска: pid=%s", os.getpid())
            print(f"Лог запуска: {run_log.path.resolve()}", file=sys.stderr)
            exit_code = 1
            try:
                exit_code = _run()
                return exit_code
            except SystemExit as error:
                exit_code = error.code if isinstance(error.code, int) else 1
                if exit_code:
                    logger.error("Ошибка аргументов командной строки; код=%s", exit_code)
                return exit_code
            except KeyboardInterrupt:
                exit_code = 130
                logger.warning("Запуск прерван пользователем")
                return exit_code
            except Exception as error:
                # Record locations rather than raw traceback text: exceptions can
                # carry proxy passwords, cookie values or provider API tokens.
                frames = " -> ".join(f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
                                     for frame in traceback.extract_tb(error.__traceback__))
                logger.error("Необработанная ошибка: тип=%s стек=%s", type(error).__name__, frames)
                print("Необработанная ошибка парсера. Подробности в логе запуска.", file=sys.stderr)
                return exit_code
            finally:
                logger.info("Завершение запуска: код=%s длительность=%.3f с",
                            exit_code, time.monotonic() - started)
    except OSError:
        print("Не удалось создать лог запуска. Проверьте каталог --log-dir и права записи.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
