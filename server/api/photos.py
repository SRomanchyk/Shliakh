"""Очищення фото від прихованих даних (EXIF: координати GPS, модель телефона, час зйомки).

Для скарг на документи ТЗ: перевізник бачить фото, але не автора скарги (рішення 28.12.2026), а GPS чи
модель телефона в знімку могли б його видати (рішення 29.12.2026, хвиля 3). Фото водія й докази в спорах
не чистимо: там координати й час — корисний доказ.
"""

import io
from pathlib import Path

from django.core.files.base import ContentFile

FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


def strip_metadata(uploaded):
    """Нове фото без EXIF і з правильним поворотом. Файл, що не є фото JPEG/PNG/WebP (напр. PDF чи HEIC),
    повертаємо як є: Pillow його не відкриє, а перевірку формату робить модель."""
    if not uploaded:
        return uploaded
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        uploaded.seek(0)
        with Image.open(uploaded) as img:
            fmt = img.format
            if fmt not in FORMATS:
                uploaded.seek(0)
                return uploaded
            img = ImageOps.exif_transpose(img)  # поворот із EXIF застосовуємо до пікселів, потім EXIF не потрібен
            if fmt == "JPEG" and img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            out = io.BytesIO()
            params = {"quality": 90, "optimize": True} if fmt == "JPEG" else {}
            img.save(out, format=fmt, **params)  # без exif=… — метадані не переносяться
    except (UnidentifiedImageError, OSError, ValueError):
        uploaded.seek(0)
        return uploaded
    name = Path(getattr(uploaded, "name", "") or "photo").stem + FORMATS[fmt]
    return ContentFile(out.getvalue(), name=name)
