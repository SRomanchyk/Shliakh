from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path

admin.site.site_header = "Шлях — адміністрування"
admin.site.site_title = "Шлях"
admin.site.index_title = "Керування платформою"

urlpatterns = [
    path('admin/', admin.site.urls),
]

# Скани документів віддаємо самі лише в режимі розробки; на сервері — окремо, з перевіркою прав.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
