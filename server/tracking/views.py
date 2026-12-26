from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache

from .models import ShareLink
from .services import public_snapshot


def _trip(token):
    link = get_object_or_404(ShareLink.objects.select_related(
        "trip__allocation__order__loading_point", "trip__allocation__order__unloading_point",
        "trip__allocation__carrier", "trip__tractor", "trip__trailer",
    ), token=token)
    return link.trip


@never_cache
def public_page(request, token):
    """П-6: сторінка рейсу без реєстрації — авто на карті, ETA, статус."""
    data = public_snapshot(_trip(token))
    return render(request, "tracking/public.html", {"data": data, "token": token})


@never_cache
def public_data(request, token):
    """Ті самі дані для оновлення сторінки без перезавантаження."""
    return JsonResponse(public_snapshot(_trip(token)))
