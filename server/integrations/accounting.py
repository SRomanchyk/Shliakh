"""Облікові системи клієнтів: експорт рахунків, актів і рейсів, імпорт контрагентів.

Налаштування: ``INTEGRATION_ACCOUNTING_BACKEND`` = ``stub`` (за замовчуванням) | ``bas`` | ``medoc`` | ``odoo``.

Рішення 30.12.2026: зараз не підключаємо, лише закладаємо місце. Сьогодні облікова система клієнта сама
забирає дані ключем API через ``/api/v1/…`` і (згодом) отримує події-вебхуки. Цей адаптер — для
протилежного напрямку, коли платформа сама надсилатиме документи в систему клієнта (наприклад, рахунок
у BAS через її HTTP-сервіс або в M.E.Doc через його API).

Заглушка нічого не надсилає, але збирає ті самі дані, які надіслала б справжня реалізація
(``ExportResult.payload``) — так формат можна показати постачальнику й перевірити тестами.
"""

from dataclasses import dataclass, field

from .base import NotConnected, get_backend


@dataclass(frozen=True)
class ExportResult:
    exported: bool
    system: str
    external_code: str = ""      # код документа в системі клієнта (для ExternalRef), якщо вона його повернула
    message: str = ""
    payload: dict = field(default_factory=dict)


@dataclass(frozen=True)
class CounterpartyData:
    """Контрагент з облікової системи клієнта (для зіставлення з компаніями платформи за ЄДРПОУ)."""

    code: str                    # ЄДРПОУ або РНОКПП
    name: str
    external_code: str = ""
    vat_number: str = ""


class AccountingSystem:
    """Інтерфейс облікової системи. ``company`` — чия система (компанія платформи, що її підключила)."""

    name = "base"

    def export_invoice(self, company, invoice) -> ExportResult:  # pragma: no cover - інтерфейс
        raise NotImplementedError

    def export_act(self, company, trip) -> ExportResult:  # pragma: no cover - інтерфейс
        raise NotImplementedError

    def export_trip(self, company, trip) -> ExportResult:  # pragma: no cover - інтерфейс
        raise NotImplementedError

    def import_counterparties(self, company) -> list[CounterpartyData]:  # pragma: no cover - інтерфейс
        raise NotImplementedError


class StubAccounting(AccountingSystem):
    """Нічого не надсилає й не забирає. Повертає дані, які надіслала б справжня реалізація."""

    name = "stub"
    MESSAGE = "Облікову систему ще не підключено: дані можна забрати ключем API (/api/v1/…)."

    def export_invoice(self, company, invoice) -> ExportResult:
        from billing.invoices import document

        from .api_v1 import plain

        return ExportResult(False, self.name, message=self.MESSAGE, payload=plain(document(invoice)))

    def export_act(self, company, trip) -> ExportResult:
        from .api_v1 import act_data, plain

        return ExportResult(False, self.name, message=self.MESSAGE, payload=plain(act_data(trip)))

    def export_trip(self, company, trip) -> ExportResult:
        from .api_v1 import plain, trip_data

        return ExportResult(False, self.name, message=self.MESSAGE, payload=plain(trip_data(trip, None)))

    def import_counterparties(self, company) -> list[CounterpartyData]:
        return []


class _NotConnectedAccounting(AccountingSystem):
    """Місце для справжньої реалізації: поки чесно відповідає «не підключено»."""

    title = ""

    def _no(self):
        raise NotConnected(f"{self.title}: інтеграцію ще не підключено.")

    def export_invoice(self, company, invoice) -> ExportResult:
        self._no()

    def export_act(self, company, trip) -> ExportResult:
        self._no()

    def export_trip(self, company, trip) -> ExportResult:
        self._no()

    def import_counterparties(self, company) -> list[CounterpartyData]:
        self._no()


class BasAccounting(_NotConnectedAccounting):
    """BAS / 1С: імовірно, HTTP-сервіс або OData публікації бази клієнта; адресу й обліковий запис
    задає кожен клієнт окремо (зберігатимемо при підключенні компанії, не в .env)."""

    name, title = "bas", "BAS / 1С"


class MedocAccounting(_NotConnectedAccounting):
    """M.E.Doc: обмін документами (рахунок, акт) через API M.E.Doc чи модуль ЕДО."""

    name, title = "medoc", "M.E.Doc"


class OdooAccounting(_NotConnectedAccounting):
    """Odoo: JSON-RPC / XML-RPC бази клієнта (account.move, res.partner)."""

    name, title = "odoo", "Odoo"


BACKENDS = {
    "stub": "integrations.accounting.StubAccounting",
    "bas": "integrations.accounting.BasAccounting",
    "medoc": "integrations.accounting.MedocAccounting",
    "odoo": "integrations.accounting.OdooAccounting",
}


def get_accounting() -> AccountingSystem:
    return get_backend("accounting", BACKENDS)
