"""Сховище завантажених файлів (media/) без прямих посилань.

Файли лежать на диску як звичайно, але адреса кожного файлу (`file.url`) веде не в папку
`media/`, а на службовий маршрут `staff-media`, який віддає файл лише оператору платформи
(`is_staff`). Так усі посилання на скани в адмінці — у формах, у полях «лише для читання»,
у власних колонках на кшталт фото спору — автоматично стають захищеними, без змін у класах адмінки.

Кабінети `file.url` не використовують: там свої маршрути з перевіркою «чий це файл»
(`api/company_views.py`, `api/write_views.py`, `api/media_views.py`).
"""

from urllib.parse import quote

from django.core.files.storage import FileSystemStorage
from django.urls import reverse


class ProtectedMediaStorage(FileSystemStorage):
    def url(self, name):
        if name is None:
            raise ValueError("This file is not accessible via a URL.")
        path = reverse("staff-media", kwargs={"name": "__name__"})
        return path.replace("__name__", quote(str(name).replace("\\", "/").lstrip("/")))
