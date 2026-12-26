from django.urls import path

from . import views

app_name = "tracking"

urlpatterns = [
    path("<str:token>/", views.public_page, name="public_page"),
    path("<str:token>/data/", views.public_data, name="public_data"),
]
