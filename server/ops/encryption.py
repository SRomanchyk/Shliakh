"""Шифрування резервних копій для хмарної папки (BACKUP_CLOUD_DIR) паролем із BACKUP_ENCRYPTION_KEY.

Потоково, шматками по 1 МБ — копії можуть бути великими, у пам'ять файл цілком не читається.
Ключ шифрування виводиться з пароля через scrypt (стандартна бібліотека Python), самі дані шифрує
AES-256-GCM з пакета `cryptography`. Без пакета або без пароля шифрування не запускається, а команда
пояснює чому.

Формат файлу (.enc):
    заголовок  = MAGIC (8 байт) + сіль (16) + префікс nonce (8)
    шматок     = довжина шифротексту (4 байти, big-endian) + шифротекст (дані + 16 байт тегу)
    nonce      = префікс (8) + номер шматка (4)
    AAD        = заголовок + номер шматка (4) + ознака останнього шматка (1)
AAD прив'язує кожен шматок до файлу, місця й ознаки «останній»: переставлений, підмінений чи обрізаний
файл не розшифрується (помилка, а не тиха недостача даних).
"""

import hashlib
import os
import secrets
import struct
from pathlib import Path
from typing import BinaryIO, Callable

from django.core.management.base import CommandError

MAGIC = b'SHLKENC1'
SALT_SIZE = 16
NONCE_PREFIX_SIZE = 8
HEADER_SIZE = len(MAGIC) + SALT_SIZE + NONCE_PREFIX_SIZE
CHUNK_SIZE = 1024 * 1024
TAG_SIZE = 16
MIN_KEY_LENGTH = 16
ENC_SUFFIX = '.enc'

# scrypt: ~32 МБ пам'яті й частка секунди на виведення ключа — один раз на файл.
_SCRYPT = {'n': 2 ** 15, 'r': 8, 'p': 1, 'maxmem': 64 * 1024 * 1024, 'dklen': 32}


class EncryptionError(CommandError):
    """Зрозуміла помилка шифрування/розшифрування — команда показує її текст."""


def cryptography_available() -> bool:
    try:
        import cryptography.hazmat.primitives.ciphers.aead  # noqa: F401
    except ImportError:
        return False
    return True


def check_ready(password: str) -> None:
    """Перевіряє, що шифрувати можна; інакше — помилка з поясненням, що зробити."""
    if not password:
        raise EncryptionError(
            'Не задано BACKUP_ENCRYPTION_KEY у .env — без пароля шифрування копія в хмару не кладеться. '
            'Як створити ключ: docs/backup.md, розділ «Хмарна копія».'
        )
    if len(password) < MIN_KEY_LENGTH:
        raise EncryptionError(f'BACKUP_ENCRYPTION_KEY закороткий: потрібно щонайменше {MIN_KEY_LENGTH} символів.')
    if not cryptography_available():
        raise EncryptionError(
            'Не встановлено пакет cryptography, потрібний для шифрування копій. '
            'Встановити (лише з дозволу власника): .venv\\Scripts\\python.exe -m pip install cryptography'
        )


class _AesGcm:
    """AES-256-GCM з cryptography; помилку перевірки тегу перетворює на зрозумілу."""

    def __init__(self, key: bytes):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        self._aead = AESGCM(key)

    def encrypt(self, nonce: bytes, data: bytes, aad: bytes) -> bytes:
        return self._aead.encrypt(nonce, data, aad)

    def decrypt(self, nonce: bytes, data: bytes, aad: bytes) -> bytes:
        from cryptography.exceptions import InvalidTag

        try:
            return self._aead.decrypt(nonce, data, aad)
        except InvalidTag:
            raise _bad_key_or_damaged() from None


AeadFactory = Callable[[bytes], object]


def _bad_key_or_damaged() -> EncryptionError:
    return EncryptionError('Не вдалося розшифрувати: неправильний BACKUP_ENCRYPTION_KEY або файл пошкоджено.')


def derive_key(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode('utf-8'), salt=salt, **_SCRYPT)


def _aad(header: bytes, index: int, final: bool) -> bytes:
    return header + struct.pack('>IB', index, 1 if final else 0)


def _nonce(prefix: bytes, index: int) -> bytes:
    return prefix + struct.pack('>I', index)


def encrypt_stream(src: BinaryIO, dest: BinaryIO, password: str, *, aead_factory: AeadFactory | None = None,
                   chunk_size: int = CHUNK_SIZE) -> None:
    salt = secrets.token_bytes(SALT_SIZE)
    prefix = secrets.token_bytes(NONCE_PREFIX_SIZE)
    header = MAGIC + salt + prefix
    aead = (aead_factory or _AesGcm)(derive_key(password, salt))
    dest.write(header)
    index = 0
    chunk = src.read(chunk_size)
    while True:
        following = src.read(chunk_size)
        final = not following
        if index >= 2 ** 32:
            raise EncryptionError('Файл завеликий для шифрування.')
        ciphertext = aead.encrypt(_nonce(prefix, index), chunk, _aad(header, index, final))
        dest.write(struct.pack('>I', len(ciphertext)))
        dest.write(ciphertext)
        if final:
            return
        chunk = following
        index += 1


def decrypt_stream(src: BinaryIO, dest: BinaryIO, password: str, *, aead_factory: AeadFactory | None = None,
                   chunk_size: int = CHUNK_SIZE) -> None:
    header = src.read(HEADER_SIZE)
    if len(header) != HEADER_SIZE or not header.startswith(MAGIC):
        raise EncryptionError('Це не зашифрована копія «Шляху» (немає потрібного заголовка).')
    salt = header[len(MAGIC):len(MAGIC) + SALT_SIZE]
    prefix = header[len(MAGIC) + SALT_SIZE:]
    aead = (aead_factory or _AesGcm)(derive_key(password, salt))
    index = 0
    while True:
        raw_len = src.read(4)
        if len(raw_len) != 4:
            raise EncryptionError('Зашифрований файл обрізаний (немає кінця). Візьміть іншу копію.')
        (length,) = struct.unpack('>I', raw_len)
        if length < TAG_SIZE or length > chunk_size + TAG_SIZE:
            raise _bad_key_or_damaged()
        ciphertext = src.read(length)
        if len(ciphertext) != length:
            raise EncryptionError('Зашифрований файл обрізаний (немає кінця). Візьміть іншу копію.')
        # Останній шматок — той, після якого кінець файлу. Ознака входить в AAD: якщо файл обрізали
        # по межі шматка або дописали щось у кінець, тег не зійдеться.
        last = _at_eof(src)
        plain = aead.decrypt(_nonce(prefix, index), ciphertext, _aad(header, index, last))
        dest.write(plain)
        if last:
            return
        index += 1


def _at_eof(src: BinaryIO) -> bool:
    pos = src.tell()
    at_end = src.read(1) == b''
    src.seek(pos)
    return at_end


def encrypt_file(src: Path, dest: Path, password: str, *, aead_factory: AeadFactory | None = None) -> None:
    """Шифрує src у dest. Пише в dest.part і перейменовує лише після успіху."""
    _via_part(src, dest, lambda fin, fout: encrypt_stream(fin, fout, password, aead_factory=aead_factory))


def decrypt_file(src: Path, dest: Path, password: str, *, aead_factory: AeadFactory | None = None) -> None:
    _via_part(src, dest, lambda fin, fout: decrypt_stream(fin, fout, password, aead_factory=aead_factory))


def _via_part(src: Path, dest: Path, work) -> None:
    part = dest.with_name(dest.name + '.part')
    try:
        with open(src, 'rb') as fin, open(part, 'wb') as fout:
            work(fin, fout)
            fout.flush()
            os.fsync(fout.fileno())
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)


def is_encrypted(path: Path) -> bool:
    with open(path, 'rb') as f:
        return f.read(len(MAGIC)) == MAGIC
