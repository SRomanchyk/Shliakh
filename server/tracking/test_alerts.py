"""Тривога «немає GPS понад N год у дорозі» (tracking/alerts.py, задача tracking.tasks.check_no_gps)."""

import datetime
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings

from notifications.models import Notification
from trips.models import Trip

from .alerts import NO_GPS_PREFIX, check_no_gps
from .models import Position
from .tasks import check_no_gps as check_no_gps_task

T0 = datetime.datetime(2027, 8, 10, 6, 0, tzinfo=datetime.UTC)


def at(hours: float) -> datetime.datetime:
    return T0 + datetime.timedelta(hours=hours)


class NoGpsAlertTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_tracking", stdout=StringIO())
        cls.trip = Trip.objects.get(tractor__plate="BH2731EK", status="in_transit")
        # Решту рейсів «в дорозі» прибираємо з перевірки — тест про один рейс.
        Trip.objects.filter(status="in_transit").exclude(pk=cls.trip.pk).update(status="unloading")
        Position.objects.filter(trip=cls.trip).delete()
        Trip.objects.filter(pk=cls.trip.pk).update(departed_loading_at=at(0))
        Position.objects.create(trip=cls.trip, at=at(1), lat=Decimal("49.6"), lng=Decimal("34.5"))

    def run_at(self, hours: float, **kwargs):
        """Перевірка «о такій-то годині»: підроблений час і для перевірки, і для часу створення сповіщень."""
        with mock.patch("django.utils.timezone.now", return_value=at(hours)):
            return check_no_gps(**kwargs)

    def alerts(self):
        return Notification.objects.filter(kind=Notification.Kind.INCIDENT, text__startswith=NO_GPS_PREFIX,
                                           link=f"/cabinet/trips/{self.trip.pk}")

    def test_no_alert_while_points_are_fresh(self):
        self.assertEqual(self.run_at(3.5), [])  # остання точка 2,5 год тому
        self.assertFalse(self.alerts().exists())

    def test_alert_to_carrier_and_customer_once(self):
        self.assertEqual(self.run_at(4.5), [self.trip])
        companies = set(self.alerts().values_list("company_id", flat=True))
        self.assertEqual(companies, {self.trip.allocation.carrier_id, self.trip.order.customer_id})
        n = self.alerts().first()
        self.assertTrue(n.urgent)
        self.assertIn(self.trip.ttn_number, n.text)
        self.assertIn("понад 3 год", n.text)
        count = self.alerts().count()
        # Повторні перевірки без нових точок — нових тривог немає
        self.assertEqual(self.run_at(5), [])
        self.assertEqual(self.run_at(12), [])
        self.assertEqual(self.alerts().count(), count)

    def test_again_only_after_new_points_and_new_silence(self):
        self.run_at(4.5)
        first = self.alerts().count()
        Position.objects.create(trip=self.trip, at=at(6), lat=Decimal("49.5"), lng=Decimal("34.8"))
        self.assertEqual(self.run_at(7), [])          # машина знову на зв'язку
        self.assertEqual(self.alerts().count(), first)
        self.assertEqual(self.run_at(9.5), [self.trip])  # і знову зникла понад 3 год
        self.assertEqual(self.alerts().count(), first * 2)

    def test_departure_counts_as_sign_of_life(self):
        Position.objects.filter(trip=self.trip).delete()
        Trip.objects.filter(pk=self.trip.pk).update(departed_loading_at=at(2))
        self.assertEqual(self.run_at(4.5), [])
        self.assertEqual(self.run_at(5.5), [self.trip])

    def test_only_in_transit(self):
        Trip.objects.filter(pk=self.trip.pk).update(status="unloading")
        self.assertEqual(self.run_at(10), [])

    @override_settings(TRACKING_NO_GPS_HOURS=6)
    def test_hours_from_settings(self):
        self.assertEqual(self.run_at(5), [])
        self.assertEqual(self.run_at(7.5), [self.trip])

    def test_task_runs_eagerly(self):
        """Задача Celery без черги (тести, ноутбук без Redis) виконується одразу."""
        with mock.patch("django.utils.timezone.now", return_value=at(4.5)):
            result = check_no_gps_task.delay()
        self.assertEqual(result.get(), 1)
        self.assertTrue(self.alerts().exists())
