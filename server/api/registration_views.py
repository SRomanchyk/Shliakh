"""Реєстрація компанії (П-4): новий учасник заходить на платформу без оператора.

Один запит створює компанію, її першого користувача й членство «Керівник, адміністратор компанії»,
а потім одразу входить у кабінет. Нова компанія не акредитована (рівень 0): вона заповнює кабінет
і завантажує документи, а торгувати зможе після перевірки оператором.

Поки що реквізити вводяться вручну; згодом — автозаповнення з ЄДР і вхід через КЕП.
Після реєстрації надсилаємо лист для підтвердження пошти: до підтвердження людина працює в кабінеті,
але оператор не акредитує компанію (`companies.services.set_accreditation`).
"""

from django.contrib.auth import get_user_model, login
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts import email_flows, throttle
from audit.services import log
from companies.models import Company, Membership

from .actions import validation_errors
from .auth_views import check_csrf

COMPANY_FIELDS = ["legal_form", "name", "code", "is_vat_payer", "vat_number", "legal_address", "phone", "email", "iban"]
ROLE_FIELDS = ["is_customer", "is_carrier", "is_shipper", "is_consignee"]
USER_FIELDS = ["email", "last_name", "first_name", "phone"]

CODE_TAKEN = "Компанія з таким кодом уже зареєстрована. Якщо це ваша компанія, попросіть її адміністратора запросити вас."
EMAIL_TAKEN = "Користувач з такою поштою вже є. Увійдіть або вкажіть іншу пошту."


def _text(data, key) -> str:
    value = data.get(key)
    return value.strip() if isinstance(value, str) else ""


def _flag(data, key) -> bool:
    return data.get(key) is True


def _prefixed(error: ValidationError, prefix: str) -> dict[str, list[str]]:
    """Помилки моделі → {"company.code": [...]}; загальні — під ключем самого префікса."""
    result = {}
    for field, messages in error.message_dict.items():
        key = prefix if field == "__all__" else f"{prefix}.{field}"
        result.setdefault(key, []).extend(messages)
    return result


def _build_company(data) -> Company:
    values = {f: _text(data, f) for f in COMPANY_FIELDS if not f.startswith("is_")}
    values["code"] = values["code"].replace(" ", "")
    values["iban"] = values["iban"].replace(" ", "").upper()
    values["vat_number"] = values["vat_number"].replace(" ", "")
    values["email"] = values["email"].lower()
    is_vat_payer = _flag(data, "is_vat_payer")
    if not is_vat_payer:
        values["vat_number"] = ""
    return Company(
        **values,
        is_vat_payer=is_vat_payer,
        **{role: _flag(data, role) for role in ROLE_FIELDS},
        accreditation=Company.Accreditation.NONE,
    )


def _company_errors(company: Company) -> dict[str, list[str]]:
    errors: dict[str, list[str]] = {}
    try:
        # Унікальність коду й наявність ролі перевіряємо самі — з поясненням для людини.
        company.full_clean(validate_unique=False, validate_constraints=False)
    except ValidationError as e:
        errors.update(_prefixed(e, "company"))
    if company.is_vat_payer and not company.vat_number:
        errors.setdefault("company.vat_number", []).append("Вкажіть ІПН платника ПДВ.")
    if not any(getattr(company, role) for role in ROLE_FIELDS):
        errors["company.roles"] = ["Позначте хоча б одну роль компанії."]
    if "company.code" not in errors and Company.objects.filter(code=company.code).exists():
        errors["company.code"] = [CODE_TAKEN]
    return errors


def _user_errors(user, password: str) -> dict[str, list[str]]:
    errors: dict[str, list[str]] = {}
    try:
        user.full_clean(exclude=["password"], validate_unique=False)
    except ValidationError as e:
        errors.update(_prefixed(e, "user"))
    for field in ("last_name", "first_name"):
        if not getattr(user, field):
            errors.setdefault(f"user.{field}", []).append("Обов'язкове поле.")
    if "user.email" not in errors and get_user_model().objects.filter(email__iexact=user.email).exists():
        errors["user.email"] = [EMAIL_TAKEN]
    if not password:
        errors["user.password"] = ["Придумайте пароль."]
    else:
        try:
            validate_password(password, user)
        except ValidationError as e:
            errors["user.password"] = list(e.messages)
    return errors


@api_view(["POST"])
@permission_classes([AllowAny])
@validation_errors
def register(request):
    check_csrf(request)
    if request.user.is_authenticated:
        return Response(
            {"detail": "Ви вже увійшли. Щоб зареєструвати іншу компанію, спершу вийдіть із кабінету."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    # Захист від масової реєстрації й перебору: до 10 спроб з однієї IP за 15 хв.
    ip = throttle.by_ip(request)
    throttle.ensure_allowed((throttle.REGISTER_IP, ip))
    throttle.REGISTER_IP.fail(ip)

    company_data = request.data.get("company") if isinstance(request.data.get("company"), dict) else {}
    user_data = request.data.get("user") if isinstance(request.data.get("user"), dict) else {}
    password = user_data.get("password") if isinstance(user_data.get("password"), str) else ""

    company = _build_company(company_data)
    User = get_user_model()
    user = User(
        email=User.objects.normalize_email(_text(user_data, "email")),
        **{f: _text(user_data, f) for f in USER_FIELDS if f != "email"},
        email_verified=False,  # підтвердить посилання з листа
    )

    errors = {**_company_errors(company), **_user_errors(user, password)}
    if errors:
        raise ValidationError(errors)

    try:
        with transaction.atomic():
            company.save()
            user.set_password(password)
            user.save()
            Membership.objects.create(
                user=user, company=company, position=Membership.Position.DIRECTOR, is_admin=True,
            )
            log(user, "company_registered", company,
                f"Зареєстровано компанію {company} (ролі: {', '.join(company.roles)}); "
                f"адміністратор — {user.email}", company=company)
    except IntegrityError:
        # Хтось встиг зареєструвати той самий код чи пошту між перевіркою і збереженням.
        if Company.objects.filter(code=company.code).exists():
            raise ValidationError({"company.code": [CODE_TAKEN]})
        raise ValidationError({"user.email": [EMAIL_TAKEN]})

    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    sent = email_flows.send_verification_email(user)
    return Response(
        {"ok": True, "company": {"id": company.id, "name": str(company)}, "email": user.email,
         "verification_sent": sent},
        status=status.HTTP_201_CREATED,
    )
