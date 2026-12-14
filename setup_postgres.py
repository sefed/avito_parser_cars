"""Interactive setup for a local PostgreSQL server."""
import os
from getpass import getpass

import psycopg
from psycopg.conninfo import make_conninfo

from main import POSTGRES_FILE
from postgres_storage import PostgresStorageError, postgres_writer


def configure():
    if "AVITO_POSTGRES_DSN" in os.environ:
        raise ValueError("Уже задана AVITO_POSTGRES_DSN. Она имеет приоритет перед файлом.")
    port = input("Порт PostgreSQL [54321]: ").strip() or "54321"
    if not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Некорректный порт.")
    server = dict(host="127.0.0.1", port=port, connect_timeout=5)
    print("Пароль пользователя парсера будет храниться открытым текстом в .env.postgres.")
    print("1 — создать avito_user и avito_cars. 2 — подключить существующую базу.")
    choice = input("Выберите 1 или 2: ").strip()
    if choice == "1":
        user, db = "avito_user", "avito_cars"
        password = getpass("Придумайте и запомните пароль для avito_user: ")
        if not password or password != getpass("Повторите новый пароль: "):
            raise ValueError("Пароли пусты или не совпадают.")
        admin = getpass("Текущий пароль postgres (не сохраняется): ")
        with psycopg.connect(**server, dbname="postgres", user="postgres",
                             password=admin, autocommit=True) as conn:
            if conn.execute("SELECT 1 FROM pg_roles WHERE rolname='avito_user' "
                            "UNION ALL SELECT 1 FROM pg_database WHERE datname='avito_cars'").fetchone():
                raise ValueError("Роль или база уже существует. Проверьте их в pgAdmin и используйте вариант 2.")
            from psycopg import sql
            verifier = conn.pgconn.encrypt_password(password.encode("utf8"), b"avito_user", b"scram-sha-256")
            conn.execute(sql.SQL("CREATE ROLE avito_user LOGIN PASSWORD {}").format(sql.Literal(verifier.decode())))
            print("Роль avito_user создана.")
            conn.execute("CREATE DATABASE avito_cars OWNER avito_user")
            print("База avito_cars создана.")
    elif choice == "2":
        db = input("База [avito_cars]: ").strip() or "avito_cars"
        user = input("Пользователь [avito_user]: ").strip() or "avito_user"
        if user == "postgres":
            raise ValueError("Используйте отдельную роль для парсера.")
        password = getpass("Пароль пользователя базы: ")
    else:
        raise ValueError("Настройка отменена.")
    dsn = make_conninfo(**server, dbname=db, user=user, password=password)
    print(f"Парсер создаст или обновит схему в {db} и сохранит настройки в .env.postgres.")
    if input("Продолжить? [да/нет] ").strip().lower() != "да":
        raise ValueError("Настройки не сохранены.")
    with postgres_writer(dsn):
        pass
    POSTGRES_FILE.write_text(dsn, encoding="utf-8")
    print("Подключение проверено. Теперь запустите start_parser.bat.")


if __name__ == "__main__":
    try:
        configure()
    except psycopg.Error as error:
        print("Ошибка PostgreSQL. Проверьте порт, пароль и права. SQLSTATE", error.sqlstate or "недоступен")
        raise SystemExit(1)
    except (OSError, ValueError, PostgresStorageError) as error:
        print(error)
        raise SystemExit(1)
