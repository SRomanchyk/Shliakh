"""manage.py restore <файл.dump> — відновлення копії в НОВУ або ПОРОЖНЮ базу (ту, що в DB_NAME).

Захист: потрібен --yes; у робочу базу (shliakh) або на робочому сервері (DJANGO_DEBUG=False) —
ще й --i-know-this-is-production. У базу, де вже є таблиці, не відновлює взагалі.
Зашифровані копії з хмарної папки (….enc) розшифровує паролем BACKUP_ENCRYPTION_KEY у тимчасову папку.
Інструкція: docs/backup.md.
"""

import tempfile
from pathlib import Path

import psycopg
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from psycopg import sql

from ops import backups, encryption


class Command(BaseCommand):
    help = 'Відновлює копію бази (pg_restore) у нову/порожню базу DB_NAME; за потреби — і папку media/.'
    requires_system_checks = []  # база може ще не існувати

    def add_arguments(self, parser):
        parser.add_argument('dump', help='Файл копії бази (.dump від manage.py backup або .dump.enc з хмарної папки).')
        parser.add_argument('--media', help='Архів media (…-media.zip або …-media.zip.enc) — розпакувати в папку media/.')
        parser.add_argument('--media-dir', help='Куди розпакувати media (за замовчуванням DJANGO_MEDIA_ROOT).')
        parser.add_argument('--create-db', action='store_true', help='Спершу створити базу DB_NAME (якщо її немає).')
        parser.add_argument('--yes', action='store_true', help='Підтвердження: так, відновити.')
        parser.add_argument('--i-know-this-is-production', action='store_true', dest='production_ok',
                            help='Дозволити відновлення в робочу базу / на робочому сервері.')

    def handle(self, *args, **options):
        db = backups.db_params()
        check_allowed(db['name'], yes=options['yes'], production_ok=options['production_ok'])

        dump = Path(options['dump'])
        if not dump.is_file():
            raise CommandError(f'Файл не знайдено: {dump}')
        archive = Path(options['media']) if options['media'] else None
        if archive and not archive.is_file():
            raise CommandError(f'Архів media не знайдено: {archive}')
        media_dir = Path(options['media_dir'] or settings.MEDIA_ROOT)
        if archive and media_dir.is_dir() and any(media_dir.iterdir()):
            raise CommandError(f'Папка {media_dir} не порожня. Вкажіть порожню через --media-dir.')

        if options['create_db']:
            created = create_database(db)
            self.stdout.write(f'Базу {db["name"]} створено.' if created else f'База {db["name"]} уже є.')

        tables = count_tables()
        if tables:
            raise CommandError(
                f'У базі {db["name"]} уже є таблиці ({tables}). Відновлення — лише в нову або порожню базу.'
            )

        with tempfile.TemporaryDirectory(prefix='shliakh-restore-') as tmp:
            dump = self._plain(dump, Path(tmp))
            archive = self._plain(archive, Path(tmp)) if archive else None

            pg_restore = backups.find_pg_tool('pg_restore')
            backups.run_pg(
                [pg_restore, '--no-owner', '--no-privileges', '--exit-on-error',
                 '-h', db['host'], '-p', db['port'], '-U', db['user'], '-d', db['name'], str(dump)],
                db['password'],
            )
            self.stdout.write(f'Базу {db["name"]} відновлено з {dump.name}.')

            if archive:
                count = backups.unzip_into(archive, media_dir)
                self.stdout.write(f'Файли media/: {count} файлів розпаковано в {media_dir}.')
        self.stdout.write(self.style.SUCCESS('Готово. Перевірте: manage.py migrate --check і вхід у кабінет.'))

    def _plain(self, path: Path, tmp: Path) -> Path:
        """Якщо файл зашифрований — розшифровує в тимчасову папку й повертає шлях до розшифрованого."""
        if not encryption.is_encrypted(path):
            return path
        key = settings.BACKUP_ENCRYPTION_KEY
        encryption.check_ready(key)
        name = path.name.removesuffix(encryption.ENC_SUFFIX)
        plain = tmp / (name if name != path.name else name + '.plain')
        self.stdout.write(f'Розшифровую {path.name}…')
        encryption.decrypt_file(path, plain, key)
        return plain


def check_allowed(db_name: str, *, yes: bool, production_ok: bool) -> None:
    if not yes:
        raise CommandError('Відновлення запускається лише з --yes.')
    if (db_name in backups.PRODUCTION_DB_NAMES or settings.PRODUCTION) and not production_ok:
        raise CommandError(
            f'База {db_name} — робоча (або це робочий сервер). Якщо справді треба відновити саме сюди, '
            'додайте --i-know-this-is-production.'
        )


def create_database(db: dict) -> bool:
    """Створює базу DB_NAME через службову базу postgres. Повертає False, якщо база вже є."""
    with psycopg.connect(
        host=db['host'], port=db['port'], user=db['user'], password=db['password'], dbname='postgres',
        autocommit=True,
    ) as conn:
        if conn.execute('SELECT 1 FROM pg_database WHERE datname = %s', (db['name'],)).fetchone():
            return False
        conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(db['name'])))
    return True


def count_tables() -> int:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_schema NOT IN ('pg_catalog', 'information_schema')"
        )
        return cursor.fetchone()[0]
