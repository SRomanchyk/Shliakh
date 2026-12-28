"""Номер запиту (request id): кожен запит отримує короткий номер, який видно в журналі
й у заголовку відповіді X-Request-ID. Користувач називає його підтримці — і запис у журналі
знаходиться пошуком за цим номером.
"""

import contextvars
import logging
import re
import uuid

HEADER = 'X-Request-ID'
_META_KEY = 'HTTP_X_REQUEST_ID'
# Номер від проксі (nginx $request_id) приймаємо, лише якщо він безпечний для журналу.
_VALID = re.compile(r'^[A-Za-z0-9._-]{8,64}$')

_current = contextvars.ContextVar('request_id', default='-')


def get_request_id() -> str:
    """Номер поточного запиту або «-» поза запитом (команди manage.py, фонові задачі)."""
    return _current.get()


def new_request_id() -> str:
    return uuid.uuid4().hex[:12]


class RequestIDMiddleware:
    """Ставить номер запиту: у журнал (через RequestIDFilter), у request.request_id і в заголовок відповіді."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.META.get(_META_KEY, '')
        request_id = incoming if _VALID.match(incoming) else new_request_id()
        request.request_id = request_id
        # Щоб номер був і в листі адміністраторам про помилку (там друкуються заголовки запиту).
        request.META[_META_KEY] = request_id
        token = _current.set(request_id)
        try:
            response = self.get_response(request)
        finally:
            _current.reset(token)
        response[HEADER] = request_id
        return response


class RequestIDFilter(logging.Filter):
    """Додає до кожного запису журналу поле request_id (для формату «[{request_id}]»)."""

    def filter(self, record):
        if not hasattr(record, 'request_id'):
            record.request_id = get_request_id()
        return True
