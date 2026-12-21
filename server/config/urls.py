from django.contrib import admin
from django.urls import path

admin.site.site_header = "Шлях — адміністрування"
admin.site.site_title = "Шлях"
admin.site.index_title = "Керування платформою"

urlpatterns = [
    path('admin/', admin.site.urls),
]
