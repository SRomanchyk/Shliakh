"""Маршрути дорогами: відстань і лінія доріг між двома точками (для вантажівки).

Налаштування: ``INTEGRATION_ROUTING_BACKEND`` = ``stub`` | ``ors``. Якщо не задано, береться ``ors``, коли в
``.env`` є ключ ``ORS_API_KEY``, інакше ``stub``. Рішення 29.12.2026: OpenRouteService (openrouteservice.org,
безкоштовно до 2 000 маршрутів на добу). Сервісу передаються лише координати двох складів — без назв компаній
і особистих даних. Готовий маршрут зберігається для пари точок (points.Route), тож запит іде один раз.

Адреса API — нова, HeiGIT (стара api.openrouteservice.org відповідає «410 Deprecated HeiGIT API URL»).
Пізніше можна підняти власний сервер маршрутів (OSRM чи той самий openrouteservice) — тоді змінюється лише
адреса ``ORS_URL`` або додається ще одна реалізація тут, кабінети не змінюються.
"""

import json
import logging
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass

from .base import IntegrationError, NotConnected, get_backend, require_setting, setting

log = logging.getLogger(__name__)

# Скільки точок лінії зберігати: для карти досить, а запис лишається невеликим
MAX_PATH_POINTS = 400


@dataclass(frozen=True)
class RouteResult:
    km: float
    path: list  # [[lat, lng], ...]
    provider: str


class Router:
    """Інтерфейс сервісу маршрутів."""

    name = "base"

    def route(self, a: tuple[float, float], b: tuple[float, float]) -> RouteResult:  # pragma: no cover
        raise NotImplementedError


class StubRouter(Router):
    """Без зовнішніх запитів: маршрут невідомий, кабінети показують відстань по прямій."""

    name = "stub"

    def route(self, a, b):
        raise NotConnected("Сервіс маршрутів не підключено.")


def thin(path: list, limit: int = MAX_PATH_POINTS) -> list:
    """Проріджує лінію до ``limit`` точок, зберігаючи першу й останню."""
    if len(path) <= limit:
        return path
    step = (len(path) - 1) / (limit - 1)
    return [path[round(i * step)] for i in range(limit)]


class OpenRouteService(Router):
    """OpenRouteService, профіль «вантажівка» (driving-hgv). Ключ — ``ORS_API_KEY`` у ``.env``."""

    name = "ors"
    timeout = 10

    def __init__(self):
        self.key = require_setting("ORS_API_KEY", "OpenRouteService")
        self.url = setting("ORS_URL", "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/geojson")

    def route(self, a, b):
        body = json.dumps({"coordinates": [[a[1], a[0]], [b[1], b[0]]]}).encode()
        req = urllib.request.Request(self.url, data=body, method="POST", headers={
            "Authorization": self.key, "Content-Type": "application/json", "Accept": "application/geo+json",
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as e:
            log.warning("OpenRouteService відповів %s", e.code)
            raise IntegrationError(f"Сервіс маршрутів відповів помилкою {e.code}.") from e
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            log.warning("OpenRouteService недоступний: %s", e)
            raise IntegrationError("Сервіс маршрутів недоступний.") from e
        try:
            feature = data["features"][0]
            km = feature["properties"]["summary"]["distance"] / 1000
            path = [[round(lat, 5), round(lng, 5)] for lng, lat, *_ in feature["geometry"]["coordinates"]]
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise IntegrationError("Сервіс маршрутів повернув незрозумілу відповідь.") from e
        return RouteResult(km=round(km, 1), path=thin(path), provider=self.name)


BACKENDS = {
    "stub": "integrations.routing.StubRouter",
    "ors": "integrations.routing.OpenRouteService",
}


def _testing() -> bool:
    # Автоматичні тести ніколи не ходять у зовнішній сервіс, навіть якщо в .env є ключ
    return len(sys.argv) > 1 and sys.argv[1] == "test"


def get_router() -> Router:
    if _testing():
        return StubRouter()
    default = "ors" if setting("ORS_API_KEY") else "stub"
    return get_backend("routing", BACKENDS, default=default)
