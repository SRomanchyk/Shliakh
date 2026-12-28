"""manage.py backup — копія бази (pg_dump -Fc) і папки media/ у BACKUP_DIR; зберігаються останні BACKUP_KEEP.

Інструкція: docs/backup.md.
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from ops import backups


class Command(BaseCommand):
    help = 'Резервна копія бази (pg_dump) і папки media/ з датою в назві; старі копії понад BACKUP_KEEP видаляються.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--dir', help='Куди класти копії (за замовчуванням BACKUP_DIR).')
        parser.add_argument('--keep', type=int, help='Скільки останніх копій лишати (за замовчуванням BACKUP_KEEP).')
        parser.add_argument('--no-media', action='store_true', help='Без архіву папки media/.')

    def handle(self, *args, **options):
        keep = options['keep'] if options['keep'] is not None else settings.BACKUP_KEEP
        if keep < 1:
            raise CommandError('Кількість копій (--keep / BACKUP_KEEP) має бути не менше 1.')
        target = Path(options['dir']) if options['dir'] else backups.backup_dir()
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

        if not options['no_media']:
            media_path = target / backups.media_file_name(db['name'], stamp)
            media_part = media_path.with_name(media_path.name + '.part')
            try:
                count = backups.zip_folder(Path(settings.MEDIA_ROOT), media_part)
                media_part.replace(media_path)
            finally:
                media_part.unlink(missing_ok=True)
            self.stdout.write(f'Файли media/: {media_path} ({count} файлів, {_size(media_path)})')

        removed = _rotate(target, db['name'], keep)
        for path in removed:
            self.stdout.write(f'Видалено стару копію: {path.name}')
        self.stdout.write(self.style.SUCCESS(f'Готово. Лишаються останні {keep} копій.'))


def _rotate(folder: Path, db_name: str, keep: int) -> list[Path]:
    """Видаляє копії цієї бази, старші за останні `keep` (за датою в назві). Чужі файли не чіпає."""
    pattern = backups.own_backup_pattern(db_name)
    by_stamp: dict[str, list[Path]] = {}
    for path in folder.iterdir():
        match = pattern.match(path.name)
        if match and path.is_file():
            by_stamp.setdefault(match.group(1), []).append(path)
    removed = []
    for stamp in sorted(by_stamp, reverse=True)[keep:]:
        for path in by_stamp[stamp]:
            path.unlink()
            removed.append(path)
    return removed


def _size(path: Path) -> str:
    size = path.stat().st_size
    for unit in ('Б', 'КБ', 'МБ'):
        if size < 1024:
            return f'{size:.0f} {unit}'
        size /= 1024
    return f'{size:.1f} ГБ'
