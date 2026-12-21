"""Одноразове налаштування локальної бази.

Створює користувача й базу `shliakh` у PostgreSQL і дописує в кореневий .env
їхні дані та секретний ключ Django. Паролі не виводяться на екран.
Безпечно запускати повторно: що вже є, не змінюється.

Запуск із папки server:  .venv\\Scripts\\python.exe scripts\\setup_db.py
"""

import secrets
import string
from pathlib import Path

import environ
import psycopg
from psycopg import sql

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
DB_NAME = DB_USER = "shliakh"


def random_password(length: int = 24) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def main() -> None:
    env = environ.Env()
    env.read_env(ENV_FILE)

    additions = {}
    if not env.str("DJANGO_SECRET_KEY", default=""):
        additions["DJANGO_SECRET_KEY"] = secrets.token_urlsafe(50)
    db_password = env.str("DB_PASSWORD", default="") or random_password()
    if not env.str("DB_PASSWORD", default=""):
        additions.update(DB_NAME=DB_NAME, DB_USER=DB_USER, DB_PASSWORD=db_password)

    with psycopg.connect(
        host=env.str("POSTGRES_HOST", default="localhost"),
        port=env.int("POSTGRES_PORT", default=5432),
        user=env.str("POSTGRES_SUPERUSER", default="postgres"),
        password=env.str("POSTGRES_SUPERUSER_PASSWORD"),
        dbname="postgres",
        autocommit=True,
    ) as conn:
        role_exists = conn.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s", (DB_USER,)
        ).fetchone()
        if role_exists:
            print(f"Користувач бази {DB_USER} вже є")
        else:
            conn.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} CREATEDB").format(
                    sql.Identifier(DB_USER), sql.Literal(db_password)
                )
            )
            print(f"Створено користувача бази {DB_USER}")

        db_exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (DB_NAME,)
        ).fetchone()
        if db_exists:
            print(f"База {DB_NAME} вже є")
        else:
            conn.execute(
                sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8'").format(
                    sql.Identifier(DB_NAME), sql.Identifier(DB_USER)
                )
            )
            print(f"Створено базу {DB_NAME}")

    if additions:
        with ENV_FILE.open("a", encoding="utf-8") as f:
            f.write("\n# Сервер Django\n")
            for key, value in additions.items():
                f.write(f"{key}={value}\n")
        print("Дописано в .env:", ", ".join(additions))


if __name__ == "__main__":
    main()
