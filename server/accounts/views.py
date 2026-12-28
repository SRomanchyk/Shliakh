"""Вхід в адмінку оператора з тим самим захистом від перебору, що й вхід у кабінет (аудит безпеки).

Стандартна сторінка входу Django-адмінки не рахує невдалих спроб: пароль оператора (а в нього доступ до
всіх компаній) можна було б перебирати без обмежень. Ця обгортка ставить ті самі межі, що й
`api/auth_views.login_view`: 5 невдалих спроб на пошту і 20 з однієї IP за 15 хв → 429.
"""

from django.contrib import admin
from django.http import HttpResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from . import throttle


@sensitive_post_parameters("password")
@never_cache
def admin_login(request, extra_context=None):
    if request.method != "POST":
        return admin.site.login(request, extra_context)
    ip, mail = throttle.by_ip(request), throttle.by_email(request.POST.get("username", ""))
    wait = max(throttle.LOGIN_EMAIL.wait_seconds(mail), throttle.LOGIN_IP.wait_seconds(ip))
    if wait:
        minutes = max(1, (wait + 59) // 60)
        response = HttpResponse(
            f"Забагато невдалих спроб входу. З міркувань безпеки спробуйте знову за {minutes} хв.",
            status=429, content_type="text/plain; charset=utf-8",
        )
        response["Retry-After"] = str(wait)
        return response
    response = admin.site.login(request, extra_context)
    # Успішний вхід — перенаправлення (302) і користувач-оператор у запиті; інакше — форма з помилкою.
    if response.status_code in (301, 302) and request.user.is_authenticated and request.user.is_staff:
        throttle.LOGIN_EMAIL.reset(mail)
    else:
        throttle.LOGIN_EMAIL.fail(mail)
        throttle.LOGIN_IP.fail(ip)
    return response
