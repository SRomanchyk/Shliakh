from django.urls import path

from . import views

app_name = "tracking"

# Сторінку П-6 віддають кабінети (Next.js); тут лише переадресація для старих посилань з адмінки.
urlpatterns = [
    path("<str:token>/", views.public_page, name="public_page"),
]
