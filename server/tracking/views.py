"""П-6: трекінг рейсу за посиланням.

Саму сторінку віддають кабінети (Next.js, `web/src/app/t/[token]`); сервер дає лише дані
(`/api/tracking/<код>/`). Стара адреса на сервері `/t/<код>/` (посилання в адмінці)
переадресовує на сторінку кабінетів.

Посилання не діє, якщо його відкликали (запису немає — 404) або минуло 3 дні після доставки чи
скасування рейсу (410). В обох випадках відповідь — JSON з поясненням для сторінки.
"""

from urllib.parse import quote

from django.conf import settings
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.views.decorators.cache import never_cache

from .models import ShareLink
from .services import public_snapshot

NOT_FOUND = ("Посилання не діє: його відкликали або в адресі помилка. "
             "Попросіть у відправника чи одержувача нове посилання.")
EXPIRED = ("Рейс завершено, тому посилання більше не діє (воно працює ще 3 дні після доставки). "
           "Якщо потрібні подробиці, зверніться до відправника чи одержувача вантажу.")


def _link(token):
    return ShareLink.objects.select_related(
        "trip__allocation__order__loading_point", "trip__allocation__order__unloading_point",
        "trip__allocation__carrier", "trip__tractor", "trip__trailer",
    ).filter(token=token).first()


def _closed(detail, status):
    response = JsonResponse({"detail": detail, "closed": True}, status=status)
    response["X-Robots-Tag"] = "noindex"
    return response


@never_cache
def public_page(request, token):
    """Стара адреса сторінки на сервері → сторінка в кабінетах (SITE_URL). Там і пояснення,
    якщо строк посилання минув."""
    link = _link(token)
    if link is None:
        raise Http404
    return HttpResponseRedirect(f"{settings.SITE_URL.rstrip('/')}/t/{quote(link.token, safe='')}")


@never_cache
def public_data(request, token):
    """Що бачить сторонній склад: авто на карті, ETA, статус. Без входу, лише за кодом посилання."""
    link = _link(token)
    if link is None:
        return _closed(NOT_FOUND, 404)
    if link.is_expired():
        return _closed(EXPIRED, 410)
    response = JsonResponse(public_snapshot(link.trip))
    response["X-Robots-Tag"] = "noindex"
    return response
