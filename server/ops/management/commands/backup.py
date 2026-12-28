"""manage.py backup — копія бази (pg_dump -Fc) і папки media/ у BACKUP_DIR (+ зашифрована — у BACKUP_CLOUD_DIR).

Зберігаються: остання копія кожного дня за BACKUP_KEEP_DAILY днів і перша копія кожного місяця
за BACKUP_KEEP_MONTHLY місяців — однаково в BACKUP_DIR і в хмарній папці. Інструкція: docs/backup.md.
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from ops import backups, encryption


class Command(BaseCommand):
    help = ('Резервна копія бази (pg_dump) і папки media/ з датою в назві; зашифрована друга копія — у хмарну '
            'папку (BACKUP_CLOUD_DIR); старі копії прибираються (14 щоденних і 6 щомісячних за замовчуванням).')
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--dir', help='Куди класти копії (за замовчуванням BACKUP_DIR).')
        parser.add_argument('--keep', type=int, dest='keep_daily',
                            help='Скільки днів лишати щоденні копії (за замовчуванням BACKUP_KEEP_DAILY).')
        parser.add_argument('--keep-monthly', type=int,
                            help='Скільки місяців лишати щомісячні копії (за замовчуванням BACKUP_KEEP_MONTHLY; '
                                 '0 — без щомісячних).')
        parser.add_argument('--no-media', action='store_true', help='Без архіву папки media/.')
        parser.add_argument('--cloud-dir', help='Хмарна папка (за замовчуванням BACKUP_CLOUD_DIR).')
        parser.add_argument('--no-cloud', action='store_true', help='Цього разу без копії в хмарну папку.')

    def handle(self, *args, **options):
        keep_daily = options['keep_daily'] if options['keep_daily'] is not None else settings.BACKUP_KEEP_DAILY
        keep_monthly = (options['keep_monthly'] if options['keep_monthly'] is not None
                        else settings.BACKUP_KEEP_MONTHLY)
        if keep_daily < 1:
            raise CommandError('Кількість щоденних копій (--keep / BACKUP_KEEP_DAILY) має бути не менше 1.')
        if keep_monthly < 0:
            raise CommandError('Кількість щомісячних копій (--keep-monthly / BACKUP_KEEP_MONTHLY) не може бути від\'ємною.')
        target = Path(options['dir']) if options['dir'] else backups.backup_dir()
        cloud = '' if options['no_cloud'] else (options['cloud_dir'] or settings.BACKUP_CLOUD_DIR)
        target.mkdir(parents=True, exist_ok=True)

        db = backups.db_params()
        stamp = timezone.localtime().strftime(backups.TIMESTAMP_FORMAT)
        dump_path = target / backups.db_file_name(db['name'], stamp)
        if dump_path.exists():
            raise CommandError(f'Копія з такою назвою вже є: {dump_path}. Повторіть за секунду.')

        # Пишемо в .part і перейменовуємо лише після успіху — недороблена копія не виглядає справжньою.
        part = dump_path.with_name(dump_path.name + '.part')
        pg_dump = backups.find_pg_tool('pg_dump')
        try:
            backups.run_pg(
                [pg_dump, '-Fc', '-h', db['host'], '-p', db['port'], '-U', db['user'], '-d', db['name'],
                 '-f', str(part)],
                db['password'],
            )
            part.replace(dump_path)
        finally:
            part.unlink(missing_ok=True)
        self.stdout.write(f'База {db["name"]}: {dump_path} ({_size(dump_path)})')
        created = [dump_path]

        if not options['no_media']:
            media_path = target / backups.media_file_name(db['name'], stamp)
            media_part = media_path.with_name(media_path.name + '.part')
            try:
                count = backups.zip_folder(Path(settings.MEDIA_ROOT), media_part)
                media_part.replace(media_path)
            finally:
                media_part.unlink(missing_ok=True)
            self.stdout.write(f'Файли media/: {media_path} ({count} файлів, {_size(media_path)})')
            created.append(media_path)

        cloud_error = None
        if cloud:
            try:
                self._copy_to_cloud(created, Path(cloud), db['name'], keep_daily, keep_monthly)
            except CommandError as exc:
                cloud_error = exc

        for path in backups.rotate(target, db['name'], keep_daily, keep_monthly):
            self.stdout.write(f'Видалено стару копію: {path.name}')

        if cloud_error:
            # Локальна копія є, але про хмарну мовчати не можна: Планувальник покаже помилку (код ≠ 0).
            raise CommandError(f'Локальну копію зроблено, а хмарну — НІ. {cloud_error}')
        if not cloud:
            self.stdout.write('Хмарна копія вимкнена (BACKUP_CLOUD_DIR порожній).')
        self.stdout.write(self.style.SUCCESS(
            f'Готово. Лишаються щоденні копії за {keep_daily} днів і щомісячні за {keep_monthly} міс.'
        ))

    def _copy_to_cloud(self, files: list[Path], cloud: Path, db_name: str, keep_daily: int,
                       keep_monthly: int) -> None:
        encryption.check_ready(settings.BACKUP_ENCRYPTION_KEY)
        if not cloud.is_dir():
            if not cloud.parent.is_dir():
                raise CommandError(
                    f'Хмарну папку {cloud} не знайдено. Перевірте, що «Google Drive для комп\'ютера» запущено '
                    'і диск підключено, та шлях BACKUP_CLOUD_DIR у .env.'
                )
            cloud.mkdir()
        for path in files:
            dest = cloud / (path.name + encryption.ENC_SUFFIX)
            try:
                encryption.encrypt_file(path, dest, settings.BACKUP_ENCRYPTION_KEY)
            except OSError as exc:
                raise CommandError(f'Не вдалося записати {dest}: {exc.strerror or exc}') from None
            self.stdout.write(f'Хмарна копія (зашифрована): {dest} ({_size(dest)})')
        for path in backups.rotate(cloud, db_name, keep_daily, keep_monthly):
            self.stdout.write(f'Видалено стару хмарну копію: {path.name}')


def _size(path: Path) -> str:
    size = path.stat().st_size
    for unit in ('Б', 'КБ', 'МБ'):
        if size < 1024:
            return f'{size:.0f} {unit}'
        size /= 1024
    return f'{size:.1f} ГБ'
