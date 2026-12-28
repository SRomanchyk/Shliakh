"""Спільне для manage.py backup і restore: де лежать копії, як звуться файли, як запускати pg_dump/pg_restore.

Пароль бази передається дочірньому процесу лише змінною середовища PGPASSWORD — не в аргументах
командного рядка (їх видно в списку процесів) і ніде не друкується.
"""

import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import CommandError
from django.db import connection

# Типова папка програм PostgreSQL 17 на Windows — якщо pg_dump немає в PATH і не задано PG_BIN_DIR.
WINDOWS_PG_BIN = Path(r'C:\Program Files\PostgreSQL\17\bin')
TIMESTAMP_FORMAT = '%Y%m%d-%H%M%S'

# Робоча база: відновлення в неї лише з окремим прапорцем --i-know-this-is-production.
PRODUCTION_DB_NAMES = {'shliakh'}


def db_params() -> dict:
    s = connection.settings_dict
    return {
        'name': s['NAME'],
        'user': s.get('USER') or '',
        'password': s.get('PASSWORD') or '',
        'host': s.get('HOST') or 'localhost',
        'port': str(s.get('PORT') or 5432),
    }


def backup_dir() -> Path:
    return Path(settings.BACKUP_DIR)


def db_file_name(db_name: str, stamp: str) -> str:
    return f'{db_name}-{stamp}.dump'


def media_file_name(db_name: str, stamp: str) -> str:
    return f'{db_name}-{stamp}-media.zip'


def own_backup_pattern(db_name: str) -> re.Pattern:
    """Лише файли, які створює backup для цієї бази: <база>-РРРРММДД-ГГХХСС.dump / -media.zip."""
    return re.compile(rf'^{re.escape(db_name)}-(\d{{8}}-\d{{6}})(\.dump|-media\.zip)$')


def find_pg_tool(name: str) -> str:
    """Шлях до pg_dump / pg_restore: PG_BIN_DIR → PATH → типова папка на Windows."""
    exe = f'{name}.exe' if os.name == 'nt' else name
    bin_dir = settings.PG_BIN_DIR
    if bin_dir:
        candidate = Path(bin_dir) / exe
        if candidate.is_file():
            return str(candidate)
        raise CommandError(f'{exe} не знайдено в PG_BIN_DIR ({bin_dir}).')
    found = shutil.which(name)
    if found:
        return found
    if os.name == 'nt' and (WINDOWS_PG_BIN / exe).is_file():
        return str(WINDOWS_PG_BIN / exe)
    raise CommandError(f'{name} не знайдено. Додайте папку bin PostgreSQL у PATH або вкажіть PG_BIN_DIR.')


def run_pg(args: list[str], password: str) -> None:
    env = os.environ.copy()
    if password:
        env['PGPASSWORD'] = password
    result = subprocess.run(args, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if result.returncode != 0:
        tool = Path(args[0]).name
        raise CommandError(f'{tool} завершився з помилкою ({result.returncode}):\n{result.stderr.strip()}')


def zip_folder(src: Path, dest: Path) -> int:
    """Архівує вміст папки; повертає кількість файлів."""
    count = 0
    with zipfile.ZipFile(dest, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        if src.is_dir():
            for path in sorted(src.rglob('*')):
                if path.is_file():
                    zf.write(path, path.relative_to(src).as_posix())
                    count += 1
    return count


def unzip_into(archive: Path, dest: Path) -> int:
    """Розпаковує архів media; шляхи поза папкою призначення (../) відкидає з помилкою."""
    dest = dest.resolve()
    count = 0
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            target = (dest / info.filename).resolve()
            if not target.is_relative_to(dest):
                raise CommandError(f'Небезпечний шлях в архіві: {info.filename}')
        dest.mkdir(parents=True, exist_ok=True)
        for info in zf.infolist():
            zf.extract(info, dest)
            if not info.is_dir():
                count += 1
    return count
