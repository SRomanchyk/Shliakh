from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models


class UserManager(BaseUserManager):
    """Користувачі входять за e-mail, а не за логіном."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("Потрібен e-mail")
        user = self.model(email=self.normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if not extra_fields["is_staff"] or not extra_fields["is_superuser"]:
            raise ValueError("Адміністратор повинен мати is_staff і is_superuser")
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    """Користувач платформи: працівник компанії, водій або оператор.

    Прив'язка до компанії й ролі в ній з'явиться в модулі компаній (С-1, С-2).
    """

    username = None
    email = models.EmailField("e-mail", unique=True)
    phone = models.CharField("телефон", max_length=20, blank=True)
    middle_name = models.CharField("по батькові", max_length=150, blank=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        verbose_name = "користувач"
        verbose_name_plural = "користувачі"

    def __str__(self):
        full = " ".join(p for p in (self.last_name, self.first_name) if p)
        return full or self.email
