"""Захищена роздача завантажених файлів (media/).

Жоден файл із папки media/ не віддається за прямим посиланням. Кожен маршрут спершу перевіряє,
чи можна цьому користувачеві бачити файл, і лише тоді віддає його через `serve_file`:

- кабінети — документи компанії (`company_views.document_file`), скани автопарку
  (`write_views.fleet_scan`), фото з журналу рейсу (`trip_event_photo` нижче);
- адмінка — `staff_media`: будь-який файл, але лише оператору платформи (`is_staff`).

`serve_file` або сам віддає файл (розробка, невеликий сервер), або — на робочому сервері за
nginx/Apache — лише ставить заголовок X-Accel-Redirect / X-Sendfile, а файл віддає вебсервер
(налаштування `MEDIA_SERVE`, див. docs/docker.md).
"""

import mimetypes
import os
from urllib.parse import quote

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET
from rest_framework.decorators import api_view

from trips.models import TripEvent

from . import access

# Ці типи браузер може показати у вкладці; решту (напр. SVG чи HTML, у яких може бути скрипт) —
# лише завантажити файлом, щоб чужий код не виконався на адресі платформи.
INLINE_TYPES = {"application/pdf", "image/jpeg", "image/png", "image/gif", "image/webp"}


def serve_file(file) -> HttpResponse:
    """Віддати файл поля FileField, доступ до якого вже перевірено."""
    if not file:
        raise Http404
    name = file.name
    try:
        path = file.path
    except (NotImplementedError, SuspiciousFileOperation):
        raise Http404
    if not os.path.isfile(path):
        raise Http404
    filename = os.path.basename(name)
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    inline = content_type in INLINE_TYPES
    mode = settings.MEDIA_SERVE
    if mode == "django":
        response = FileResponse(open(path, "rb"), filename=filename, as_attachment=not inline,
                                content_type=content_type)
    else:
        response = HttpResponse(content_type=content_type)
        disposition = "inline" if inline else "attachment"
        response["Content-Disposition"] = f"{disposition}; filename*=UTF-8''{quote(filename)}"
        if mode == "nginx":
            # nginx шукає файл у internal-локації MEDIA_ACCEL_PREFIX → alias на папку media/
            relative = name.replace("\\", "/").lstrip("/")
            response["X-Accel-Redirect"] = settings.MEDIA_ACCEL_PREFIX.rstrip("/") + "/" + quote(relative)
        else:  # sendfile: Apache mod_xsendfile, Caddy, lighttpd
            response["X-Sendfile"] = path
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@api_view(["GET"])
def trip_event_photo(request, pk):
    """Фото з журналу рейсу — лише учасникам рейсу (замовник, перевізник, відправник, одержувач), і лише
    з подій, які цей учасник бачить у журналі (відправник після виїзду машини — без подій у дорозі)."""
    event = get_object_or_404(TripEvent.objects.filter(trip__in=access.trips(request.user))
                              .select_related("trip__allocation__order"), pk=pk)
    if not access.visible_events(request.user, event.trip, [event]):
        raise Http404
    return serve_file(event.photo)


class _NamedFile:
    """Файл зі сховища за шляхом — для `serve_file` так само, як поле FileField."""

    def __init__(self, name):
        self.name = name

    def __bool__(self):
        return bool(self.name)

    @property
    def path(self):
        return default_storage.path(self.name)


@require_GET
def staff_media(request, name):
    """Будь-який файл media/ — лише оператору платформи (для посилань в адмінці).

    Іншим — «не знайдено», без підказки, чи існує файл. Неактивний чи анонім — так само."""
    user = request.user
    if not (user.is_authenticated and user.is_active and user.is_staff):
        raise Http404
    return serve_file(_NamedFile(name))
