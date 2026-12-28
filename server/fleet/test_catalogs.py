"""Довідники оператора (ОП-4): типи кузова й категорії посвідчень у базі, а не в коді."""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from .models import BodyType, LicenseCategory, Trailer, clear_catalog_cache
from .tests import carrier, driver, trailer

User = get_user_model()


class CatalogTests(TestCase):
    def setUp(self):
        clear_catalog_cache()
        self.addCleanup(clear_catalog_cache)  # відкат тесту не надсилає сигналів — чистимо самі
        self.company = carrier()

    def test_migration_seeded_initial_values(self):
        self.assertEqual(
            list(BodyType.objects.values_list("code", flat=True)), ["grain", "tent", "reefer", "tank", "flatbed"]
        )
        self.assertIn("CE", LicenseCategory.objects.values_list("code", flat=True))
        self.assertEqual(LicenseCategory.objects.count(), 14)

    def test_new_body_type_usable_with_its_name(self):
        BodyType.objects.create(code="lowbed", name="Низькорамна платформа", sort_order=60)
        t = trailer(self.company, body="lowbed")
        self.assertEqual(t.get_body_display(), "Низькорамна платформа")
        self.assertIn("низькорамна платформа", str(t))

    def test_unknown_body_rejected(self):
        with self.assertRaises(ValidationError) as e:
            trailer(self.company, body="spaceship")
        self.assertIn("body", e.exception.message_dict)

    def test_inactive_body_not_for_new_records_but_old_stay_valid(self):
        old = trailer(self.company, body="tank")
        BodyType.objects.filter(code="tank").update(is_active=False)
        clear_catalog_cache()  # update() не надсилає сигналів
        old.capacity_t = 30
        old.full_clean()  # наявний причіп редагується, як і раніше
        self.assertEqual(old.get_body_display(), "Цистерна")
        with self.assertRaises(ValidationError) as e:
            trailer(self.company, plate="ВН 0003 ХО", body="tank")
        self.assertIn("вимкнено", str(e.exception))

    def test_renaming_in_catalog_changes_display(self):
        t = trailer(self.company, body="tent")
        b = BodyType.objects.get(code="tent")
        b.name = "Тентований"
        b.save()  # сигнал скидає кеш
        self.assertEqual(Trailer.objects.get(pk=t.pk).get_body_display(), "Тентований")

    def test_license_categories_from_catalog(self):
        with self.assertRaises(ValidationError):
            driver(self.company, cats="C, ZZ")
        LicenseCategory.objects.create(code="ZZ", name="ZZ — перевірка")
        self.assertEqual(driver(self.company, cats="C, zz").categories, ["C", "ZZ"])

    def test_inactive_category_not_for_new_driver(self):
        LicenseCategory.objects.filter(code="D").update(is_active=False)
        clear_catalog_cache()
        with self.assertRaises(ValidationError) as e:
            driver(self.company, cats="C, D")
        self.assertIn("вимкнено", str(e.exception))

    def test_catalog_api_lists_only_active(self):
        BodyType.objects.filter(code="flatbed").update(is_active=False)
        BodyType.objects.create(code="lowbed", name="Низькорамна платформа", sort_order=1)
        clear_catalog_cache()
        user = User.objects.create_user("cat@test.example", "x")
        self.client.force_login(user)
        data = self.client.get(reverse("api:catalog")).json()
        bodies = [b["value"] for b in data["bodies"]]
        self.assertEqual(bodies[0], "lowbed")
        self.assertNotIn("flatbed", bodies)
        self.assertIn({"value": "CE", "label": "CE — категорія C з причепом або напівпричепом"},
                      data["license_categories"])

    def test_admin_code_readonly_and_no_delete(self):
        op = User.objects.create_superuser("op@test.example", "x")
        self.client.force_login(op)
        b = BodyType.objects.get(code="grain")
        page = self.client.get(reverse("admin:fleet_bodytype_change", args=[b.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("code", page.context["adminform"].form.fields)
        r = self.client.post(reverse("admin:fleet_bodytype_delete", args=[b.pk]), {"post": "yes"})
        self.assertEqual(r.status_code, 403)
        self.assertTrue(BodyType.objects.filter(pk=b.pk).exists())
