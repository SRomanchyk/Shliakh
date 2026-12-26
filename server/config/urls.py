from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "Шлях — адміністрування"
admin.site.site_title = "Шлях"
admin.site.index_title = "Керування платформою"

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include('api.urls')),  # дані для кабінетів
    path('t/', include('tracking.urls')),  # П-6: трекінг рейсу за посиланням
]

# Скани документів віддаємо самі лише в режимі розробки; на сервері — окремо, з перевіркою прав.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
