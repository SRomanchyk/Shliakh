from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase

from .management.commands.load_demo_companies import demo_iban
from .models import Company, Membership
from .validators import iban_is_valid, validate_ua_iban


def make_company(**overrides):
    data = dict(
        legal_form=Company.LegalForm.TOV, name="Тест", code="99999901",
        legal_address="м. Київ", is_customer=True,
    )
    data.update(overrides)
    return Company(**data)


class CompanyValidationTests(TestCase):
    def test_valid_company(self):
        make_company().full_clean()

    def test_code_must_be_8_or_10_digits(self):
        for bad in ["1234567", "123456789", "12A45678"]:
            with self.assertRaises(ValidationError, msg=bad):
                make_company(code=bad).full_clean()
        make_company(code="1234567890").full_clean()

    def test_iban_checksum(self):
        # Приклад IBAN з документації НБУ
        self.assertTrue(iban_is_valid("UA213223130000026007233566001"))
        make_company(iban="UA213223130000026007233566001").full_clean()
        with self.assertRaises(ValidationError):
            make_company(iban="UA213223130000026007233566002").full_clean()
        with self.assertRaises(ValidationError):
            make_company(iban="UA21 3223 1300").full_clean()

    def test_company_needs_a_role(self):
        with self.assertRaises(ValidationError):
            make_company(is_customer=False).full_clean()
        with self.assertRaises(IntegrityError):
            make_company(is_customer=False).save()

    def test_str_and_roles(self):
        company = make_company(is_shipper=True)
        self.assertEqual(str(company), "ТОВ «Тест»")
        self.assertEqual(company.roles, ["замовник", "вантажовідправник"])
        fop = make_company(legal_form=Company.LegalForm.FOP, name="Іваненко І. І.")
        self.assertEqual(str(fop), "ФОП Іваненко І. І.")


class MembershipTests(TestCase):
    def test_one_company_per_user(self):
        company = make_company()
        company.save()
        other = make_company(code="99999902", name="Інша")
        other.save()
        user = get_user_model().objects.create_user("a@b.example", "s3cret-pass")
        Membership.objects.create(user=user, company=company, position="logist")
        # перевірка в адмінці: зрозуміле повідомлення
        with self.assertRaises(ValidationError) as ctx:
            Membership(user=user, company=other, position="logist").full_clean()
        self.assertIn("уже працює в іншій компанії", str(ctx.exception))
        # і обмеження в базі
        for target in (company, other):
            with self.subTest(target=target), transaction.atomic(), self.assertRaises(IntegrityError):
                Membership.objects.create(user=user, company=target, position="accountant")


class DemoDataTests(TestCase):
    def test_demo_iban_valid(self):
        for n in range(1, 20):
            validate_ua_iban(demo_iban(n))  # формат UA + 27 цифр і контрольна сума

    def test_load_demo_is_repeatable(self):
        out = StringIO()
        call_command("load_demo_companies", stdout=out)
        call_command("load_demo_companies", stdout=out)
        self.assertEqual(Company.objects.count(), 11)
        self.assertEqual(Membership.objects.count(), 11)
        self.assertEqual(Company.objects.filter(is_carrier=True).count(), 4)
