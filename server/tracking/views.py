"""П-6: трекінг рейсу за посиланням.

Саму сторінку віддають кабінети (Next.js, `web/src/app/t/[token]`); сервер дає лише дані
(`/api/tracking/<код>/`). Стара адреса на сервері `/t/<код>/` (посилання в адмінці)
переадресовує на сторінку кабінетів.
"""

from django.conf import settings
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache

from .models import ShareLink
from .services import public_snapshot


def _link(token):
    return get_object_or_404(ShareLink.objects.select_related(
        "trip__allocation__order__loading_point", "trip__allocation__order__unloading_point",
        "trip__allocation__carrier", "trip__tractor", "trip__trailer",
    ), token=token)


@never_cache
def public_page(request, token):
    """Стара адреса сторінки на сервері → сторінка в кабінетах (SITE_URL)."""
    link = _link(token)
    return HttpResponseRedirect(f"{settings.SITE_URL.rstrip('/')}/t/{link.token}")


@never_cache
def public_data(request, token):
    """Що бачить сторонній склад: авто на карті, ETA, статус. Без входу, лише за кодом посилання."""
    response = JsonResponse(public_snapshot(_link(token).trip))
    response["X-Robots-Tag"] = "noindex"
    return response
