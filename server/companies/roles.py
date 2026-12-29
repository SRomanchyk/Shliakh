"""Права за посадами (docs/roles-draft.md, погоджено Сергієм 28.12.2026).

Тут — лише правила «яка посада що може». Хто в якій компанії й що бачить — `api/access.py`;
перевірку для кожної дії робить шар API (`access.require`), кабінет лише ховає кнопки.

- У працівника одна посада: керівник, логіст, диспетчер або бухгалтер.
- «Адміністратор компанії» — окрема позначка: керує колегами й реквізитами компанії.
- Логіст підписує договір-заявку лише з позначкою «має право підпису»; керівник — завжди.
- Компанія з однієї працюючої людини може все, незалежно від посади.
"""

from .models import Membership

P = Membership.Position

# Дії (ці ж коди бачить кабінет у /api/me → permissions)
ORDERS = "orders"            # створити, опублікувати, завершити, скасувати замовлення; страхування
OFFERS = "offers"            # подати або відкликати пропозицію (перевізник)
DECIDE = "decide"            # прийняти пропозицію, розподілити обсяг
SIGN = "sign"                # підписати договір-заявку
REVIEW = "review"            # залишити відгук: замовник — про перевізника, перевізник — про замовника
TRIPS = "trips"              # призначити рейс, кроки, приймання, спір, посилання водію, трекінг
TRIP_CANCEL = "trip_cancel"  # скасувати запланований рейс
MONEY = "money"              # бачити суми: фрахт, комісія, рахунки, «Фінанси», суми у звітах
RESERVE = "reserve"          # зарезервувати оплату рейсу
FLEET = "fleet"              # автопарк: тягачі, причепи, водії, прив'язки
POINTS = "points"            # точки завантаження й вивантаження
DOCUMENTS = "documents"      # документи для акредитації
REQUISITES = "requisites"    # реквізити компанії (IBAN, банк, адреса) — лише адміністратор
TEAM = "team"                # колеги — лише адміністратор

ALL = [ORDERS, OFFERS, DECIDE, SIGN, REVIEW, TRIPS, TRIP_CANCEL, MONEY, RESERVE, FLEET, POINTS, DOCUMENTS,
       REQUISITES, TEAM]

BY_POSITION = {
    ORDERS: {P.DIRECTOR, P.LOGIST},
    OFFERS: {P.DIRECTOR, P.LOGIST, P.DISPATCHER},
    DECIDE: {P.DIRECTOR, P.LOGIST},
    SIGN: {P.DIRECTOR},  # логіст — лише з позначкою «має право підпису», див. allowed()
    REVIEW: {P.DIRECTOR, P.LOGIST},
    TRIPS: {P.DIRECTOR, P.LOGIST, P.DISPATCHER},
    TRIP_CANCEL: {P.DIRECTOR, P.LOGIST},
    MONEY: {P.DIRECTOR, P.LOGIST, P.ACCOUNTANT},
    RESERVE: {P.DIRECTOR, P.ACCOUNTANT},
    FLEET: {P.DIRECTOR, P.LOGIST, P.DISPATCHER},
    POINTS: {P.DIRECTOR, P.LOGIST, P.DISPATCHER},
    DOCUMENTS: {P.DIRECTOR, P.LOGIST, P.ACCOUNTANT},
}
ADMIN_ONLY = {REQUISITES, TEAM}

DENIED = {
    ORDERS: "Замовлення створює й змінює керівник або логіст.",
    OFFERS: "Пропозиції подає керівник, логіст або диспетчер.",
    DECIDE: "Приймати пропозиції може керівник або логіст.",
    SIGN: "Договір-заявку підписує керівник або логіст із правом підпису (його надає адміністратор компанії).",
    REVIEW: "Відгук про перевізника чи замовника залишає керівник або логіст.",
    TRIPS: "Рейсами керує керівник, логіст або диспетчер.",
    TRIP_CANCEL: "Скасувати рейс може керівник або логіст.",
    MONEY: "Суми за рейси бачать керівник, логіст і бухгалтер.",
    RESERVE: "Резервує оплату керівник або бухгалтер.",
    FLEET: "Автопарк змінює керівник, логіст або диспетчер.",
    POINTS: "Точки змінює керівник, логіст або диспетчер.",
    DOCUMENTS: "Документи для акредитації завантажує керівник, логіст або бухгалтер.",
    REQUISITES: "Реквізити компанії змінює лише адміністратор компанії.",
    TEAM: "Керувати колегами може лише адміністратор компанії.",
}


def working(company):
    """Працівники компанії, що зараз працюють (доступ увімкнено, обліковий запис активний)."""
    return Membership.objects.filter(company=company, is_active=True, user__is_active=True)


def is_solo(m: Membership) -> bool:
    """Компанія з однієї працюючої людини (ФОП, малий перевізник): їй можна все.
    Запам'ятовується на об'єкті членства на час запиту."""
    if not hasattr(m, "_shliakh_solo"):
        m._shliakh_solo = working(m.company_id).count() <= 1
    return m._shliakh_solo


def allowed(m: Membership | None, action: str) -> bool:
    if m is None or not m.is_active:
        return False
    if is_solo(m):
        return True
    if action in ADMIN_ONLY:
        return m.is_admin
    if action == SIGN:
        return m.position == P.DIRECTOR or (m.position == P.LOGIST and m.can_sign)
    return m.position in BY_POSITION[action]


def permissions(m: Membership | None) -> dict[str, bool]:
    """Усі права одним словником — для кабінету (ховати кнопки)."""
    return {a: allowed(m, a) for a in ALL}


def users_with(company, action: str) -> list:
    """Працівники компанії, яким дозволена дія (напр. кому слати сповіщення із сумами)."""
    people = list(working(company).select_related("user", "company"))
    solo = len(people) <= 1
    result = []
    for m in people:
        m._shliakh_solo = solo
        if allowed(m, action):
            result.append(m.user)
    return result
