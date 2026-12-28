import io
import logging
import os
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import path

from ops import backups
from ops.management.commands import restore as restore_cmd
from ops.request_id import RequestIDFilter, get_request_id


def _boom(request):
    logging.getLogger('ops.tests').error('перед падінням')
    raise RuntimeError('секретна внутрішня подробиця')


# Тестові адреси: справжні маршрути + сторінка, що падає (для перевірки 500).
urlpatterns = [
    path('api/boom/', _boom),
    path('admin/boom/', _boom),
]
handler500 = 'ops.views.server_error'


class HealthTests(TestCase):
    def test_ok_without_login(self):
        response = self.client.get('/api/health/')
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body['status'], 'ok')
        self.assertIs(body['db'], True)
        self.assertIn('time', body)
        self.assertEqual(set(body), {'status', 'db', 'time'})  # без версій і подробиць
        self.assertIn('no-cache', response['Cache-Control'])

    def test_db_down_gives_503(self):
        with mock.patch('ops.views.connection.cursor', side_effect=Exception('connection refused at 10.0.0.1')):
            response = self.client.get('/api/health/')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['db'], False)
        self.assertNotIn('10.0.0.1', response.content.decode())

    def test_only_get(self):
        self.assertEqual(self.client.post('/api/health/').status_code, 405)


class RequestIdTests(TestCase):
    def test_header_on_every_response(self):
        rid = self.client.get('/api/health/')['X-Request-ID']
        self.assertRegex(rid, r'^[0-9a-f]{12}$')
        self.assertNotEqual(rid, self.client.get('/api/health/')['X-Request-ID'])
        self.assertIn('X-Request-ID', self.client.get('/api/me/'))  # і на 403

    def test_incoming_id_from_proxy_kept_if_safe(self):
        r = self.client.get('/api/health/', HTTP_X_REQUEST_ID='nginx-abc12345')
        self.assertEqual(r['X-Request-ID'], 'nginx-abc12345')
        r = self.client.get('/api/health/', HTTP_X_REQUEST_ID='bad id\nINJECTED')
        self.assertRegex(r['X-Request-ID'], r'^[0-9a-f]{12}$')

    def test_filter_outside_request(self):
        record = logging.LogRecord('x', logging.INFO, __file__, 1, 'm', None, None)
        RequestIDFilter().filter(record)
        self.assertEqual(record.request_id, '-')
        self.assertEqual(get_request_id(), '-')


class _Capture(logging.Handler):
    """Збирає записи журналу з тим самим фільтром, що й справжні обробники (console, file)."""

    def __init__(self):
        super().__init__()
        self.records = []
        self.addFilter(RequestIDFilter())

    def emit(self, record):
        self.records.append(record)


@override_settings(ROOT_URLCONF='ops.tests', DEBUG=False)
class ServerErrorTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(raise_request_exception=False)

    def test_api_500_is_human_json_with_request_id(self):
        captured = _Capture()
        logger = logging.getLogger('ops.tests')
        logger.addHandler(captured)
        self.addCleanup(logger.removeHandler, captured)
        with self.assertLogs('django.request', 'ERROR'):
            response = self.client.get('/api/boom/')
        self.assertEqual(response.status_code, 500)
        rid = response['X-Request-ID']
        body = response.json()
        self.assertEqual(body['request_id'], rid)
        self.assertIn('помилка', body['detail'])
        self.assertIn(rid, body['detail'])
        self.assertNotIn('секретна', response.content.decode())
        self.assertNotIn('Traceback', response.content.decode())
        self.assertEqual(captured.records[0].request_id, rid)  # той самий номер — у журналі

    def test_html_500_outside_api(self):
        with self.assertLogs('django.request', 'ERROR'):
            response = self.client.get('/admin/boom/')
        self.assertEqual(response.status_code, 500)
        self.assertTrue(response['Content-Type'].startswith('text/html'))
        html = response.content.decode()
        self.assertIn(response['X-Request-ID'], html)
        self.assertNotIn('секретна', html)


class BackupCommandTests(SimpleTestCase):
    """pg_dump підмінено: перевіряємо назви, пароль через PGPASSWORD, архів media і ротацію."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.out = root / 'backups'
        self.media = root / 'media'
        (self.media / 'docs').mkdir(parents=True)
        (self.media / 'docs' / 'scan.pdf').write_bytes(b'%PDF-1.4 test')
        self.db = {'name': 'shliakh_test', 'user': 'u', 'password': 'p4ss-secret', 'host': 'localhost',
                   'port': '5432'}
        patches = [
            mock.patch('ops.backups.db_params', return_value=self.db),
            mock.patch('ops.backups.find_pg_tool', return_value='pg_dump'),
            mock.patch('ops.backups.subprocess.run', side_effect=self._fake_run),
        ]
        for p in patches:
            self.mock_run = p.start()
            self.addCleanup(p.stop)
        self.calls = []

    def _fake_run(self, args, env, **kwargs):
        self.calls.append((args, env))
        Path(args[args.index('-f') + 1]).write_bytes(b'PGDMP')
        return mock.Mock(returncode=0, stderr='')

    def _backup(self, **kwargs):
        out = io.StringIO()
        with override_settings(MEDIA_ROOT=self.media, BACKUP_DIR=self.out, BACKUP_KEEP=14):
            call_command('backup', stdout=out, **kwargs)
        return out.getvalue()

    def test_creates_dump_and_media_zip(self):
        output = self._backup()
        files = sorted(p.name for p in self.out.iterdir())
        self.assertEqual(len(files), 2)
        self.assertRegex(files[0], r'^shliakh_test-\d{8}-\d{6}-media\.zip$')
        self.assertRegex(files[1], r'^shliakh_test-\d{8}-\d{6}\.dump$')
        with zipfile.ZipFile(self.out / files[0]) as zf:
            self.assertEqual(zf.namelist(), ['docs/scan.pdf'])
        args, env = self.calls[0]
        self.assertIn('-Fc', args)
        self.assertEqual(env['PGPASSWORD'], 'p4ss-secret')
        self.assertNotIn('p4ss-secret', ' '.join(args))
        self.assertNotIn('p4ss-secret', output)

    def test_no_media(self):
        self._backup(no_media=True)
        self.assertEqual([p.suffix for p in self.out.iterdir()], ['.dump'])

    def test_rotation_keeps_last_n_and_ignores_foreign_files(self):
        self.out.mkdir()
        for day in range(1, 6):
            (self.out / f'shliakh_test-2026120{day}-030000.dump').write_bytes(b'x')
            (self.out / f'shliakh_test-2026120{day}-030000-media.zip').write_bytes(b'x')
        foreign = ['other_db-20261201-030000.dump', 'shliakh_test-notes.txt', 'shliakh_test-20261201.dump']
        for name in foreign:
            (self.out / name).write_bytes(b'x')
        self._backup(keep=3)
        names = {p.name for p in self.out.iterdir()}
        self.assertIn('shliakh_test-20261205-030000.dump', names)
        self.assertIn('shliakh_test-20261204-030000-media.zip', names)
        self.assertNotIn('shliakh_test-20261203-030000.dump', names)
        self.assertNotIn('shliakh_test-20261201-030000-media.zip', names)
        for name in foreign:
            self.assertIn(name, names)
        own = backups.own_backup_pattern('shliakh_test')
        self.assertEqual(len([n for n in names if own.match(n) and n.endswith('.dump')]), 3)

    def test_failed_pg_dump_leaves_no_file(self):
        def fail(args, env, **kwargs):
            Path(args[args.index('-f') + 1]).write_bytes(b'half')
            return mock.Mock(returncode=1, stderr='connection refused')
        self.mock_run.side_effect = fail
        with self.assertRaisesMessage(CommandError, 'connection refused'):
            self._backup()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_keep_must_be_positive(self):
        with self.assertRaises(CommandError):
            self._backup(keep=0)


class FindPgToolTests(SimpleTestCase):
    def test_pg_bin_dir_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = 'pg_dump.exe' if os.name == 'nt' else 'pg_dump'
            (Path(tmp) / exe).write_bytes(b'')
            with override_settings(PG_BIN_DIR=tmp):
                self.assertEqual(backups.find_pg_tool('pg_dump'), str(Path(tmp) / exe))

    def test_missing_in_pg_bin_dir(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(PG_BIN_DIR=tmp):
            with self.assertRaises(CommandError):
                backups.find_pg_tool('pg_dump')


class RestoreGuardTests(SimpleTestCase):
    def test_requires_yes(self):
        with self.assertRaisesMessage(CommandError, '--yes'):
            restore_cmd.check_allowed('shliakh_copy', yes=False, production_ok=False)

    @override_settings(PRODUCTION=False)
    def test_production_db_needs_extra_flag(self):
        with self.assertRaisesMessage(CommandError, '--i-know-this-is-production'):
            restore_cmd.check_allowed('shliakh', yes=True, production_ok=False)
        restore_cmd.check_allowed('shliakh', yes=True, production_ok=True)
        restore_cmd.check_allowed('shliakh_copy', yes=True, production_ok=False)

    @override_settings(PRODUCTION=True)
    def test_production_server_needs_extra_flag(self):
        with self.assertRaises(CommandError):
            restore_cmd.check_allowed('anything', yes=True, production_ok=False)

    def test_command_refuses_without_yes_before_touching_anything(self):
        with mock.patch('ops.backups.subprocess.run') as run:
            with self.assertRaises(CommandError):
                call_command('restore', 'missing.dump')
            run.assert_not_called()


class RestoreIntoNonEmptyDbTests(TestCase):
    def test_refuses_non_empty_database(self):
        with tempfile.NamedTemporaryFile(suffix='.dump', delete=False) as f:
            f.write(b'PGDMP')
        self.addCleanup(os.unlink, f.name)
        with mock.patch('ops.backups.subprocess.run') as run, \
                mock.patch('ops.backups.db_params', return_value={'name': 'test_copy', 'user': 'u', 'password': '',
                                                                  'host': 'h', 'port': '1'}):
            with self.assertRaisesMessage(CommandError, 'уже є таблиці'):
                call_command('restore', f.name, yes=True)
            run.assert_not_called()


class UnzipTests(SimpleTestCase):
    def test_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'evil.zip'
            with zipfile.ZipFile(archive, 'w') as zf:
                zf.writestr('../outside.txt', 'x')
            with self.assertRaisesMessage(CommandError, 'Небезпечний'):
                backups.unzip_into(archive, Path(tmp) / 'media')
            self.assertFalse((Path(tmp) / 'outside.txt').exists())

    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'src'
            (src / 'a').mkdir(parents=True)
            (src / 'a' / 'f.txt').write_text('ok', encoding='utf-8')
            archive = Path(tmp) / 'm.zip'
            self.assertEqual(backups.zip_folder(src, archive), 1)
            self.assertEqual(backups.unzip_into(archive, Path(tmp) / 'dst'), 1)
            self.assertEqual((Path(tmp) / 'dst' / 'a' / 'f.txt').read_text(encoding='utf-8'), 'ok')
