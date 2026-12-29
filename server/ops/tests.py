import hashlib
import hmac
import io
import logging
import os
import tempfile
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock, skipUnless

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import path

from ops import backups, encryption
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
        self.assertEqual(set(body), {'status', 'db', 'broker', 'time'})  # без версій і подробиць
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
        self.cloud_setting = ''
        self.key_setting = ''

    def _fake_run(self, args, env, **kwargs):
        self.calls.append((args, env))
        Path(args[args.index('-f') + 1]).write_bytes(b'PGDMP')
        return mock.Mock(returncode=0, stderr='')

    def _backup(self, **kwargs):
        out = io.StringIO()
        with override_settings(MEDIA_ROOT=self.media, BACKUP_DIR=self.out, BACKUP_KEEP_DAILY=14, BACKUP_KEEP_MONTHLY=6,
                               BACKUP_CLOUD_DIR=self.cloud_setting, BACKUP_ENCRYPTION_KEY=self.key_setting):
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
        self._backup(keep_daily=3, keep_monthly=0)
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
            self._backup(keep_daily=0)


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


class FakeAead:
    """Замінник AES-GCM лише для тестів (пакета cryptography може не бути): потік із SHAKE + тег HMAC.

    Перевіряє формат файлу, nonce, AAD і виявлення пошкоджень так само, як справжній AEAD.
    """

    def __init__(self, key: bytes):
        self.key = key

    def _stream(self, nonce, n):
        return hashlib.shake_256(self.key + nonce).digest(n)

    def _tag(self, nonce, aad, ct):
        return hmac.new(self.key, nonce + aad + ct, hashlib.sha256).digest()[:16]

    def encrypt(self, nonce, data, aad):
        ct = bytes(a ^ b for a, b in zip(data, self._stream(nonce, len(data))))
        return ct + self._tag(nonce, aad, ct)

    def decrypt(self, nonce, data, aad):
        ct, tag = data[:-16], data[-16:]
        if not hmac.compare_digest(tag, self._tag(nonce, aad, ct)):
            raise encryption._bad_key_or_damaged()
        return bytes(a ^ b for a, b in zip(ct, self._stream(nonce, len(ct))))


KEY = 'тестовий-пароль-для-копій-1234'


def _use_fake_aead(test_case):
    """Шифрування в командах — через FakeAead, ніби cryptography встановлено."""
    for p in (mock.patch('ops.encryption._AesGcm', FakeAead),
              mock.patch('ops.encryption.cryptography_available', return_value=True)):
        p.start()
        test_case.addCleanup(p.stop)


class RetentionRuleTests(SimpleTestCase):
    """14 щоденних + 6 щомісячних: правило на підроблених датах."""

    @staticmethod
    def _daily(start: date, days: int, time='030000'):
        return [f'{(start + timedelta(days=i)):%Y%m%d}-{time}' for i in range(days)]

    def test_daily_and_monthly(self):
        stamps = self._daily(date(2026, 3, 1), 303)  # 1 березня … 28 грудня 2026
        self.assertEqual(stamps[-1], '20261228-030000')
        keep = backups.stamps_to_keep(stamps, 14, 6)
        daily = set(self._daily(date(2026, 12, 15), 14))
        monthly = {f'2026{m:02d}01-030000' for m in range(7, 13)}  # липень … грудень
        self.assertEqual(keep, daily | monthly)
        self.assertEqual(len(keep), 20)
        self.assertNotIn('20260601-030000', keep)  # сьомий місяць тому — уже ні

    def test_monthly_copy_overlapping_with_daily_counted_once(self):
        stamps = self._daily(date(2026, 12, 1), 10)
        keep = backups.stamps_to_keep(stamps, 14, 6)
        self.assertEqual(keep, set(stamps))

    def test_several_copies_a_day_latest_is_daily_first_is_monthly(self):
        stamps = ['20261201-030000', '20261201-120000', '20261202-030000', '20261202-180000']
        self.assertEqual(backups.stamps_to_keep(stamps, 1, 0), {'20261202-180000'})
        self.assertEqual(backups.stamps_to_keep(stamps, 1, 1), {'20261202-180000', '20261201-030000'})
        self.assertEqual(backups.stamps_to_keep(stamps, 2, 0), {'20261202-180000', '20261201-120000'})

    def test_gaps_count_days_with_copies(self):
        stamps = ['20261001-030000', '20261115-030000', '20261228-030000']
        self.assertEqual(backups.stamps_to_keep(stamps, 2, 0), {'20261115-030000', '20261228-030000'})

    def test_rotate_handles_encrypted_files_and_ignores_foreign(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for stamp in self._daily(date(2026, 11, 1), 58):
                (folder / f'db-{stamp}.dump.enc').write_bytes(b'x')
                (folder / f'db-{stamp}-media.zip.enc').write_bytes(b'x')
            (folder / 'db-20261101-030000.dump.enc.part').write_bytes(b'x')
            (folder / 'desktop.ini').write_bytes(b'x')
            backups.rotate(folder, 'db', 14, 6)
            names = {p.name for p in folder.iterdir()}
            self.assertIn('db-20261101-030000.dump.enc', names)       # щомісячна (листопад)
            self.assertIn('db-20261201-030000-media.zip.enc', names)  # щомісячна (грудень)
            self.assertIn('db-20261228-030000.dump.enc', names)
            self.assertNotIn('db-20261102-030000.dump.enc', names)
            self.assertNotIn('db-20261214-030000.dump.enc', names)
            self.assertIn('db-20261215-030000.dump.enc', names)
            self.assertIn('db-20261101-030000.dump.enc.part', names)
            self.assertIn('desktop.ini', names)
            self.assertEqual(len(names), 2 * (14 + 2) + 2)


class EncryptionTests(SimpleTestCase):
    def _roundtrip(self, data: bytes, chunk_size: int) -> bytes:
        enc = io.BytesIO()
        encryption.encrypt_stream(io.BytesIO(data), enc, KEY, aead_factory=FakeAead, chunk_size=chunk_size)
        out = io.BytesIO()
        encryption.decrypt_stream(io.BytesIO(enc.getvalue()), out, KEY, aead_factory=FakeAead, chunk_size=chunk_size)
        return out.getvalue()

    def test_roundtrip_same_bytes(self):
        data = os.urandom(10_000)
        for size in (1, 7, 1000, 2500, 10_000, 20_000):
            self.assertEqual(self._roundtrip(data, size), data)
        self.assertEqual(self._roundtrip(b'', 1000), b'')

    def _encrypted(self, data=b'0123456789' * 50, chunk_size=100):
        enc = io.BytesIO()
        encryption.encrypt_stream(io.BytesIO(data), enc, KEY, aead_factory=FakeAead, chunk_size=chunk_size)
        return enc.getvalue()

    def _decrypt(self, blob, password=KEY, chunk_size=100):
        encryption.decrypt_stream(io.BytesIO(blob), io.BytesIO(), password, aead_factory=FakeAead,
                                  chunk_size=chunk_size)

    def test_wrong_key(self):
        with self.assertRaisesMessage(encryption.EncryptionError, 'неправильний BACKUP_ENCRYPTION_KEY'):
            self._decrypt(self._encrypted(), password='інший-пароль-1234567')

    def test_damaged_byte(self):
        blob = bytearray(self._encrypted())
        blob[200] ^= 1
        with self.assertRaises(encryption.EncryptionError):
            self._decrypt(bytes(blob))

    def test_truncated_at_chunk_boundary(self):
        blob = self._encrypted()
        cut = encryption.HEADER_SIZE + 2 * (4 + 100 + 16)  # рівно два цілі шматки з п'яти
        with self.assertRaises(encryption.EncryptionError):
            self._decrypt(blob[:cut])
        with self.assertRaisesMessage(encryption.EncryptionError, 'обрізаний'):
            self._decrypt(blob[:cut + 10])

    def test_appended_data(self):
        with self.assertRaises(encryption.EncryptionError):
            self._decrypt(self._encrypted() + b'extra')

    def test_not_encrypted_file(self):
        with self.assertRaisesMessage(encryption.EncryptionError, 'не зашифрована'):
            self._decrypt(b'PGDMP plain dump')

    def test_salt_and_nonce_differ_each_time(self):
        self.assertNotEqual(self._encrypted()[:encryption.HEADER_SIZE], self._encrypted()[:encryption.HEADER_SIZE])

    def test_files_and_is_encrypted(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, enc, dec = Path(tmp) / 'a.dump', Path(tmp) / 'a.dump.enc', Path(tmp) / 'b.dump'
            src.write_bytes(os.urandom(3000))
            encryption.encrypt_file(src, enc, KEY, aead_factory=FakeAead)
            encryption.decrypt_file(enc, dec, KEY, aead_factory=FakeAead)
            self.assertEqual(src.read_bytes(), dec.read_bytes())
            self.assertTrue(encryption.is_encrypted(enc))
            self.assertFalse(encryption.is_encrypted(src))
            with self.assertRaises(encryption.EncryptionError):
                encryption.decrypt_file(enc, Path(tmp) / 'c.dump', 'неправильний-пароль-123', aead_factory=FakeAead)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ['a.dump', 'a.dump.enc', 'b.dump'])

    @skipUnless(encryption.cryptography_available(), 'пакет cryptography не встановлено')
    def test_real_aes_gcm_roundtrip(self):
        data = os.urandom(50_000)
        enc, out = io.BytesIO(), io.BytesIO()
        encryption.encrypt_stream(io.BytesIO(data), enc, KEY, chunk_size=4096)
        encryption.decrypt_stream(io.BytesIO(enc.getvalue()), out, KEY, chunk_size=4096)
        self.assertEqual(out.getvalue(), data)
        with self.assertRaises(encryption.EncryptionError):
            encryption.decrypt_stream(io.BytesIO(enc.getvalue()), io.BytesIO(), 'інший-пароль-1234567',
                                      chunk_size=4096)


class CheckReadyTests(SimpleTestCase):
    def test_no_key(self):
        with self.assertRaisesMessage(encryption.EncryptionError, 'Не задано BACKUP_ENCRYPTION_KEY'):
            encryption.check_ready('')

    def test_short_key(self):
        with self.assertRaisesMessage(encryption.EncryptionError, 'закороткий'):
            encryption.check_ready('short')

    def test_no_package(self):
        with mock.patch('ops.encryption.cryptography_available', return_value=False):
            with self.assertRaisesMessage(encryption.EncryptionError, 'cryptography'):
                encryption.check_ready(KEY)


class BackupCloudTests(BackupCommandTests):
    """Хмарна копія: зашифрована, однакові байти після розшифрування, прибирання за тим самим правилом."""

    def setUp(self):
        super().setUp()
        self.cloud = Path(self.tmp.name) / 'GoogleDrive' / 'shliakh-backups'
        self.cloud.parent.mkdir()
        self.cloud_setting = str(self.cloud)
        self.key_setting = KEY
        _use_fake_aead(self)

    def test_cloud_copy_encrypted_and_decryptable(self):
        output = self._backup()
        local = sorted(self.out.iterdir())
        cloud = sorted(self.cloud.iterdir())
        self.assertEqual([p.name + '.enc' for p in local], [p.name for p in cloud])
        for plain, enc in zip(local, cloud):
            self.assertTrue(encryption.is_encrypted(enc))
            self.assertNotIn(plain.read_bytes(), enc.read_bytes())
            dec = Path(self.tmp.name) / 'dec'
            encryption.decrypt_file(enc, dec, KEY)
            self.assertEqual(dec.read_bytes(), plain.read_bytes())
        self.assertIn('Хмарна копія (зашифрована)', output)
        self.assertNotIn(KEY, output)

    def test_cloud_rotation(self):
        self.cloud.mkdir()
        for day in range(1, 6):
            (self.cloud / f'shliakh_test-2020110{day}-030000.dump.enc').write_bytes(b'x')
        self._backup(keep_daily=2, keep_monthly=1)
        names = {p.name for p in self.cloud.iterdir()}
        self.assertNotIn('shliakh_test-20201101-030000.dump.enc', names)  # щомісячна лише 1 — поточного місяця
        self.assertIn('shliakh_test-20201105-030000.dump.enc', names)  # другий «день з копією»
        self.assertNotIn('shliakh_test-20201104-030000.dump.enc', names)
        self.assertEqual(len([n for n in names if n.endswith('.dump.enc')]), 2)  # сьогоднішня + 5 листопада

    def test_no_key_local_copy_kept_and_clear_error(self):
        self.key_setting = ''
        with self.assertRaisesMessage(CommandError, 'Локальну копію зроблено, а хмарну — НІ'):
            self._backup()
        self.assertEqual(len(list(self.out.iterdir())), 2)
        self.assertFalse(self.cloud.exists())

    def test_no_package_clear_error(self):
        with mock.patch('ops.encryption.cryptography_available', return_value=False):
            with self.assertRaisesMessage(CommandError, 'pip install cryptography'):
                self._backup()
        self.assertEqual(len(list(self.out.iterdir())), 2)

    def test_drive_not_connected(self):
        self.cloud_setting = str(Path(self.tmp.name) / 'нема-диска' / 'shliakh-backups')
        with self.assertRaisesMessage(CommandError, 'Google Drive'):
            self._backup()

    def test_no_cloud_flag(self):
        output = self._backup(no_cloud=True)
        self.assertFalse(self.cloud.exists())
        self.assertIn('вимкнена', output)


class RestoreEncryptedTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        _use_fake_aead(self)
        self.seen = {}
        db = {'name': 'shliakh_restore_test', 'user': 'u', 'password': '', 'host': 'h', 'port': '1'}
        for p in (mock.patch('ops.backups.db_params', return_value=db),
                  mock.patch('ops.backups.find_pg_tool', return_value='pg_restore'),
                  mock.patch('ops.management.commands.restore.count_tables', return_value=0),
                  mock.patch('ops.backups.subprocess.run', side_effect=self._fake_run)):
            p.start()
            self.addCleanup(p.stop)

    def _fake_run(self, args, env, **kwargs):
        self.seen['dump'] = Path(args[-1]).read_bytes()
        self.seen['path'] = Path(args[-1])
        return mock.Mock(returncode=0, stderr='')

    def _encrypted_pair(self):
        dump = self.root / 'db-20261228-030000.dump'
        dump.write_bytes(b'PGDMP' + os.urandom(5000))
        media_src = self.root / 'm'
        (media_src / 'docs').mkdir(parents=True)
        (media_src / 'docs' / 'scan.pdf').write_bytes(b'%PDF')
        media = self.root / 'db-20261228-030000-media.zip'
        backups.zip_folder(media_src, media)
        cloud = self.root / 'cloud'
        cloud.mkdir()
        encryption.encrypt_file(dump, cloud / (dump.name + '.enc'), KEY)
        encryption.encrypt_file(media, cloud / (media.name + '.enc'), KEY)
        return dump, cloud / (dump.name + '.enc'), cloud / (media.name + '.enc')

    @override_settings(BACKUP_ENCRYPTION_KEY=KEY, PRODUCTION=False)
    def test_restore_from_encrypted(self):
        dump, enc_dump, enc_media = self._encrypted_pair()
        media_dir = self.root / 'restored-media'
        call_command('restore', str(enc_dump), media=str(enc_media), media_dir=str(media_dir), yes=True,
                     stdout=io.StringIO())
        self.assertEqual(self.seen['dump'], dump.read_bytes())
        self.assertFalse(self.seen['path'].exists())  # тимчасовий розшифрований файл прибрано
        self.assertEqual((media_dir / 'docs' / 'scan.pdf').read_bytes(), b'%PDF')

    @override_settings(BACKUP_ENCRYPTION_KEY='', PRODUCTION=False)
    def test_restore_encrypted_without_key(self):
        _, enc_dump, _ = self._encrypted_pair()
        with self.assertRaisesMessage(CommandError, 'BACKUP_ENCRYPTION_KEY'):
            call_command('restore', str(enc_dump), yes=True, stdout=io.StringIO())
        self.assertNotIn('dump', self.seen)

    @override_settings(BACKUP_ENCRYPTION_KEY='зовсім-інший-пароль-123', PRODUCTION=False)
    def test_restore_encrypted_wrong_key(self):
        _, enc_dump, _ = self._encrypted_pair()
        with self.assertRaisesMessage(CommandError, 'неправильний'):
            call_command('restore', str(enc_dump), yes=True, stdout=io.StringIO())
        self.assertNotIn('dump', self.seen)
