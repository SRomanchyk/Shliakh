"""Страхування вантажу замовлення (поле «застраховано», розділ 8 структури).

Поки замовник вносить дані поліса вручну; справжнє страхування підключиться через
integrations.insurance після договору зі страховою. Поліс замовлення діє для кожного його рейсу.
"""

from decimal import Decimal, InvalidOperation

from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from audit.services import log
from companies import roles as perm
from orders.models import Order

from . import access


def insurance_data(order: Order) -> dict:
    return {
        "insured": order.insured,
        "insured_sum": order.insured_sum,
        "insurer": order.insurer,
        "policy_number": order.policy_number,
    }


@api_view(["POST"])
def order_insurance(request, pk):
    """Замовник вмикає/вимикає «застраховано» і вносить суму, страховика й номер поліса."""
    access.require_writable(request.user)
    order = get_object_or_404(Order.objects.filter(customer_id__in=access.company_ids(request.user)), pk=pk)
    access.require(request.user, perm.ORDERS)
    if order.status == Order.Status.CANCELLED:
        raise ValidationError({"detail": "Замовлення скасовано."})
    data = request.data
    insured = data.get("insured") in (True, "true", "1", 1, "on")
    if not insured:
        order.insured, order.insured_sum, order.insurer, order.policy_number = False, None, "", ""
    else:
        errors = {}
        try:
            amount = Decimal(str(data.get("insured_sum") or "").replace(" ", "").replace(",", "."))
            if amount < 1 or amount >= Decimal("1e10"):
                raise InvalidOperation
        except InvalidOperation:
            errors["insured_sum"] = "Вкажіть страхову суму в гривнях."
            amount = None
        insurer = str(data.get("insurer") or "").strip()
        policy = str(data.get("policy_number") or "").strip()
        if not insurer:
            errors["insurer"] = "Вкажіть страховика."
        elif len(insurer) > 200:
            errors["insurer"] = "Назва страховика — до 200 символів."
        if not policy:
            errors["policy_number"] = "Вкажіть номер поліса."
        elif len(policy) > 50:
            errors["policy_number"] = "Номер поліса — до 50 символів."
        if errors:
            raise ValidationError(errors)
        order.insured, order.insured_sum, order.insurer, order.policy_number = True, amount.quantize(
            Decimal("0.01")), insurer, policy
    order.save(update_fields=["insured", "insured_sum", "insurer", "policy_number", "updated_at"])
    log(request.user, "order_insurance", order,
        (f"Страхування вантажу: {order.insurer}, поліс № {order.policy_number}, сума {order.insured_sum} грн"
         if order.insured else "Страхування вантажу знято"), company=order.customer)
    return Response(insurance_data(order))
