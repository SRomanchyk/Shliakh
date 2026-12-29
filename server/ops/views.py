from html import escape

from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from config.celery import broker_status

from .request_id import get_request_id


@never_cache
@require_GET
def health(request):
    """GET /api/health/ — для моніторингу (UptimeRobot тощо), без входу.

    200 {"status": "ok", "db": true, "broker": "ok", "time": ...} або 503, якщо база недоступна.
    broker — черга фонових задач (Redis): "ok", "disabled" (не задано — задачі виконуються одразу)
    або "unavailable". Недоступна черга відповідь не ламає й на код 200/503 не впливає: сервер працює,
    задачі з запитів тоді виконуються на місці (config/celery.py → enqueue).
    Навмисно без версій і подробиць помилки: адреса відкрита всім.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            db_ok = cursor.fetchone() == (1,)
    except Exception:  # будь-яка проблема з базою — це «недоступна», подробиці не віддаємо
        db_ok = False
    try:
        broker = broker_status()
    except Exception:  # noqa: BLE001 — перевірка черги ніколи не ламає health
        broker = 'unavailable'
    body = {'status': 'ok' if db_ok else 'error', 'db': db_ok, 'broker': broker, 'time': timezone.now().isoformat()}
    return JsonResponse(body, status=200 if db_ok else 503)


_MESSAGE = 'На сервері сталася помилка. Ми вже отримали повідомлення про неї.'
_HINT = 'Якщо помилка повторюється, напишіть у підтримку й назвіть номер помилки: {rid}.'


def server_error(request, *args, **kwargs):
    """Сторінка помилки 500 (лише коли DJANGO_DEBUG=False): людське повідомлення й номер запиту, без трасування."""
    rid = getattr(request, 'request_id', None) or get_request_id()
    if request.path.startswith('/api/'):
        return JsonResponse(
            {'detail': f'{_MESSAGE} {_HINT.format(rid=rid)}', 'request_id': rid},
            status=500,
            json_dumps_params={'ensure_ascii': False},
        )
    html = (
        '<!DOCTYPE html><html lang="uk"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>Помилка сервера — Шлях</title></head>'
        '<body style="font-family:system-ui,sans-serif;max-width:36rem;margin:4rem auto;padding:0 1rem">'
        f'<h1>Помилка сервера</h1><p>{escape(_MESSAGE)}</p>'
        f'<p>{escape(_HINT.format(rid=rid))}</p></body></html>'
    )
    return HttpResponse(html, status=500, content_type='text/html; charset=utf-8')
