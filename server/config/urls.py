from django.contrib import admin
from django.urls import include, path

from api import media_views
from ops import views as ops_views

admin.site.site_header = "Шлях — адміністрування"
admin.site.site_title = "Шлях"
admin.site.index_title = "Керування платформою"

urlpatterns = [
    # Файли media/ для адмінки — лише оператору (is_staff). До 'admin/', бо там адреса «за замовчуванням».
    path('admin/files/<path:name>', media_views.staff_media, name='staff-media'),
    path('admin/', admin.site.urls),
    path('api/health/', ops_views.health, name='health'),  # моніторинг, без входу
    path('api/', include('api.urls')),  # дані для кабінетів
    path('t/', include('tracking.urls')),  # П-6: трекінг рейсу за посиланням
]

# Папку media/ (скани документів, фото водіїв і рейсів) напряму НЕ віддаємо ніколи, навіть у розробці:
# кожен файл — лише через маршрут із перевіркою прав (api/media_views.py).

# Помилка 500 (коли DJANGO_DEBUG=False): людське повідомлення з номером запиту, без трасування.
handler500 = ops_views.server_error
