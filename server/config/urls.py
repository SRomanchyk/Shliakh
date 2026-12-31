from django.contrib import admin
from django.urls import include, path

from accounts.views import admin_login
from api import analytics_admin  # дашборд оператора (хвиля 5)
from api import media_views
from integrations import urls as integrations_urls  # інтеграції
from ops import views as ops_views

admin.site.site_header = "Шлях — адміністрування"
admin.site.site_title = "Шлях"
admin.site.index_title = "Керування платформою"

urlpatterns = [
    # Файли media/ для адмінки — лише оператору (is_staff). До 'admin/', бо там адреса «за замовчуванням».
    path('admin/files/<path:name>', media_views.staff_media, name='staff-media'),
    # Вхід в адмінку — із захистом від перебору (accounts/views.py). До 'admin/', щоб перекрити стандартний.
    path('admin/login/', admin_login, name='admin-login'),
    # дашборд оператора (хвиля 5): лише staff — через admin.site.admin_view; до 'admin/'
    path('admin/analytics/', admin.site.admin_view(analytics_admin.operator_dashboard), name='admin-analytics'),
    path('admin/', admin.site.urls),
    path('api/health/', ops_views.health, name='health'),  # моніторинг, без входу
    # інтеграції: дані для облікових систем за ключем API (/api/v1/) і налаштування в кабінеті — до 'api/'
    path('api/v1/', include(integrations_urls.v1_urls)),
    path('api/integrations/', include(integrations_urls.cabinet_urls)),
    path('api/', include('api.urls')),  # дані для кабінетів
    path('t/', include('tracking.urls')),  # П-6: трекінг рейсу за посиланням
]

# Папку media/ (скани документів, фото водіїв і рейсів) напряму НЕ віддаємо ніколи, навіть у розробці:
# кожен файл — лише через маршрут із перевіркою прав (api/media_views.py).

# Помилка 500 (коли DJANGO_DEBUG=False): людське повідомлення з номером запиту, без трасування.
handler500 = ops_views.server_error
