from django.contrib.auth import authenticate, get_user_model
from django.test import TestCase


class UserTests(TestCase):
    def test_create_user_with_email(self):
        user = get_user_model().objects.create_user("Logist@Agro.UA", "s3cret-pass")
        self.assertEqual(user.email, "Logist@agro.ua")
        self.assertFalse(user.is_staff)
        self.assertTrue(user.check_password("s3cret-pass"))

    def test_login_by_email(self):
        get_user_model().objects.create_user("driver@carrier.ua", "s3cret-pass")
        self.assertIsNotNone(authenticate(email="driver@carrier.ua", password="s3cret-pass"))
        self.assertIsNone(authenticate(email="driver@carrier.ua", password="wrong"))

    def test_create_superuser(self):
        admin = get_user_model().objects.create_superuser("admin@shliakh.ua", "s3cret-pass")
        self.assertTrue(admin.is_staff and admin.is_superuser)

    def test_email_required(self):
        with self.assertRaises(ValueError):
            get_user_model().objects.create_user("", "s3cret-pass")
