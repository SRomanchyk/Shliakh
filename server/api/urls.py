from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "api"

router = DefaultRouter()
router.register("companies", views.CompanyViewSet, basename="company")
router.register("tractors", views.TractorViewSet, basename="tractor")
router.register("trailers", views.TrailerViewSet, basename="trailer")
router.register("drivers", views.DriverViewSet, basename="driver")
router.register("driver-assignments", views.DriverAssignmentViewSet, basename="driver-assignment")
router.register("trailer-couplings", views.TrailerCouplingViewSet, basename="trailer-coupling")
router.register("points", views.PointViewSet, basename="point")
router.register("orders", views.OrderViewSet, basename="order")
router.register("trips", views.TripViewSet, basename="trip")

urlpatterns = [
    path("me/", views.me, name="me"),
    path("", include(router.urls)),
]
