"""Сторінки великих списків: ?limit=50&offset=100.

Чому limit/offset, а не курсор: кабінету потрібні загальна кількість (лічильники, «показано 50 з 3000»)
і довільні фільтри та сортування (за датою, за часом прибуття) — курсорна пагінація не дає ні
кількості, ні простого сортування за полями з порожніми значеннями. На тисячах рядків одного
клієнта зсув (OFFSET) коштує мілісекунди.

Зворотна сумісність: без ?limit= і ?offset= маршрут віддає, як і раніше, звичайний масив
(карта, огляд, картка замовлення). Із ними — об'єкт:
    {"count": 3000, "limit": 50, "offset": 0, "results": [...], ...додаткові поля}
"""

from rest_framework.pagination import LimitOffsetPagination
from rest_framework.response import Response

PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


class ListPagination(LimitOffsetPagination):
    default_limit = PAGE_SIZE
    max_limit = MAX_PAGE_SIZE


def wants_page(request) -> bool:
    params = request.query_params
    return "limit" in params or "offset" in params


def page_of(request, items):
    """(рядки сторінки, службові дані) або (None, None), якщо сторінки не просили.
    items — QuerySet (рахується одним COUNT) або список."""
    if not wants_page(request):
        return None, None
    paginator = ListPagination()
    rows = paginator.paginate_queryset(items, request)
    return rows, {"count": paginator.count, "limit": paginator.limit, "offset": paginator.offset}


def paginated(request, items, serialize, **extra) -> Response:
    """Відповідь списку: масив (без ?limit=) або сторінка з count і додатковими полями.

    serialize(список об'єктів) -> список словників; викликається лише для рядків сторінки,
    тож усі «важкі» розрахунки (позиції, рейтинги, прогрес) робляться пачкою на ≤200 рядків.
    Додаткові поля (extra) можна передати функцією: вона виконається лише для сторінки.
    """
    rows, meta = page_of(request, items)
    if rows is None:
        return Response(serialize(list(items)))
    more = {k: (v() if callable(v) else v) for k, v in extra.items()}
    return Response({**meta, "results": serialize(list(rows)), **more})
