"""Переадресація: доплата (рішення 29.12.2026, хвиля 2) — доплата й простій на попередній точці в резерві
й рахунку, плата платформи без доплати, «Фінанси» й Excel; пропозиція складу змінити маршрут; новий
одержувач — у «Контрагентах»."""

import datetime
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from billing import freight_bills, invoices, services
from billing.models import Invoice, TripPayment
from notifications.models import Notification
from trips.models import Trip, TripChangeRequest, TripRouteProposal

from .test_redirect import AGRO, DUNAI, NYVA, PT, TERMINAL, P, RedirectBase

R = TripChangeRequest


def D(v) -> Decimal:
    return Decimal(str(v))  # суми в JSON — числа
S = Trip.Status


class RedirectBillingTests(RedirectBase):
    def approve_redirect(self, trip, **kw):
        self.login(AGRO)
        r = self.redirect(trip, **kw)
        self.assertEqual(r.status_code, 201, r.content)
        req = R.objects.filter(trip=trip).latest("id")
        self.login(PT)  # перевізник з однієї людини — може погодити доплату
        self.assertEqual(self.act(req, "approve").status_code, 200)
        req.refresh_from_db()
        return req

    def deliver(self, trip, unloaded="24.800"):
        now = timezone.now()
        Trip.objects.filter(pk=trip.pk).update(
            status=S.DELIVERED, arrived_unloading_at=now - datetime.timedelta(hours=1), delivered_at=now,
            unloaded_t=Decimal(unloaded), signed_consignee_at=now)
        trip.refresh_from_db()
        trip.invoices.all().delete()
        result = {i.kind: i for i in invoices.issue_invoices(trip)}
        # рахунок на фрахт — рахунок і акт перевізника з цієї ТТН; Invoice.Kind.FREIGHT — її рядок
        bill = freight_bills.create(trip.allocation.carrier, [trip.pk])
        result[Invoice.Kind.FREIGHT] = bill.lines.get()
        result["bill"] = bill
        return result

    def accountant(self):
        return self.colleague("buh@agro-shid.example", self.agro, P.ACCOUNTANT)

    def test_surcharge_reserved_separately_and_in_invoice(self):
        trip = self.in_transit
        TripPayment.objects.filter(trip=trip).delete()
        req = self.approve_redirect(trip, rate="1500")
        self.assertEqual(services.redirect_total(trip), Decimal("1500.00"))
        a = services.amounts(trip)
        self.assertEqual(a["redirect"], Decimal("1500.00"))
        self.assertEqual(a["total"], a["freight"] + a["commission"])  # доплата — окремо від фрахту й плати

        # резерву ще не було — доплата резервується разом із фрахтом, але окремою сумою
        self.login(self.accountant())
        r = self.client.post(reverse("api:trip-reserve", args=[trip.id]))
        self.assertEqual(r.status_code, 200, r.content)
        payment = TripPayment.objects.get(trip=trip)
        self.assertEqual(payment.reserved_amount, a["total"])
        self.assertEqual(payment.redirect_reserved, Decimal("1500.00"))
        self.assertEqual(D(r.json()["redirect_to_reserve"]), Decimal(0))
        self.assertFalse(r.json()["can_reserve_redirect"])

        # рахунок на фрахт: окремий рядок доплати, ПДВ від усієї суми; плата платформи — лише від тонн
        inv = self.deliver(trip)
        freight, commission, bill = inv[Invoice.Kind.FREIGHT], inv[Invoice.Kind.COMMISSION], inv["bill"]
        a = services.amounts(trip)
        self.assertEqual(freight.redirect_total, Decimal("1500.00"))
        self.assertEqual(freight.total, a["freight"] + freight.idle_sum + Decimal("1500.00"))
        self.assertEqual(bill.vat, invoices.vat_of(bill.total, bill.vat_payer))
        self.assertEqual(freight.freight, a["freight"])
        last = freight.redirect_lines[-1]
        self.assertEqual((last["unit"], Decimal(last["quantity"]), Decimal(last["total"])),
                         ("рейс", Decimal(1), Decimal("1500.00")))
        self.assertIn(req.addendum_number, last["description"])
        self.assertEqual(commission.total, services.money(a["fee_per_t"] * a["weight_t"]))
        self.assertEqual(commission.redirect_total, Decimal(0))

        # Excel «Рахунки» — колонка доплати
        csv = b"".join(self.client.get("/api/reports/invoices/", {"format": "csv"}).streaming_content).decode()
        self.assertIn("доплата за зміну маршруту", csv)
        self.assertIn("1500", csv)

    def test_additional_reserve_after_approval(self):
        trip = self.in_transit
        TripPayment.objects.filter(trip=trip).delete()
        services.reserve(trip)
        req = self.approve_redirect(trip, rate="40", unit="per_t")
        tonnes = trip.loaded_t
        self.assertEqual(req.surcharge_amount, services.money(Decimal(40) * tonnes))
        # нагадування замовнику (хто резервує) — зарезервувати доплату
        self.assertTrue(Notification.objects.filter(company=self.agro, text__startswith="Зарезервуйте доплату")
                        .exists())

        buh = self.accountant()
        self.login(buh)
        row = next(r for r in self.client.get(reverse("api:finance"), {"side": "customer"}).json()["customer"]["rows"]
                   if r["id"] == trip.id)
        self.assertEqual(D(row["redirect"]), req.surcharge_amount)
        self.assertEqual(D(row["redirect_to_reserve"]), req.surcharge_amount)
        self.assertTrue(row["can_reserve_redirect"])
        totals = self.client.get(reverse("api:finance"), {"side": "customer"}).json()["customer"]["totals"]
        self.assertGreaterEqual(D(totals["redirect_awaiting"]), req.surcharge_amount)

        # логіст не резервує
        self.login(AGRO)
        self.assertEqual(self.client.post(reverse("api:trip-reserve-redirect", args=[trip.id])).status_code, 403)
        self.login(buh)
        r = self.client.post(reverse("api:trip-reserve-redirect", args=[trip.id]))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(D(r.json()["redirect_reserved"]), req.surcharge_amount)
        self.assertEqual(self.client.post(reverse("api:trip-reserve-redirect", args=[trip.id])).status_code, 400)
        self.assertTrue(Notification.objects.filter(user__email=PT, text__contains="зарезервував доплату").exists())

        # Excel «Фінанси» — доплата й резерв доплати окремими колонками
        csv = b"".join(self.client.get("/api/reports/finance/", {"format": "csv"}).streaming_content).decode()
        self.assertIn("Доплата за зміну маршруту", csv)
        self.assertIn("Доплату зарезервовано", csv)

        # у рахунку доплата за тонну — за вагою фрахту після приймання
        inv = self.deliver(trip, unloaded="24.000")[Invoice.Kind.FREIGHT]
        weight = services.amounts(trip)["freight_weight_t"]
        line = inv.redirect_lines[0]
        self.assertEqual((line["unit"], Decimal(line["quantity"])), ("т", weight))
        self.assertEqual(inv.redirect_total, services.money(Decimal(40) * weight))

    def test_idle_at_old_point_is_separate_line(self):
        trip = self.in_transit
        Trip.objects.filter(pk=trip.pk).update(status=S.UNLOADING,
                                               arrived_unloading_at=timezone.now() - datetime.timedelta(hours=5))
        req = self.approve_redirect(trip, rate="")  # без доплати, але з простоєм на старій точці
        self.assertEqual(req.idle_amount, Decimal("700.00"))
        self.assertTrue(req.addendum_number)
        self.assertEqual(services.redirect_total(trip), Decimal("700.00"))
        inv = self.deliver(trip)[Invoice.Kind.FREIGHT]
        self.assertEqual(len(inv.redirect_lines), 1)
        line = inv.redirect_lines[0]
        self.assertEqual((line["unit"], Decimal(line["quantity"]), Decimal(line["price"]), Decimal(line["total"])),
                         ("год", Decimal("2.00"), Decimal(350), Decimal("700.00")))
        self.assertIn("попередній точці", line["description"])

    def test_carrier_finance_sees_surcharge(self):
        trip = self.in_transit
        self.approve_redirect(trip, rate="900")
        self.login(PT)
        rows = self.client.get(reverse("api:finance"), {"side": "carrier"}).json()["carrier"]["rows"]
        row = next(r for r in rows if r["id"] == trip.id)
        self.assertEqual(D(row["redirect"]), Decimal("900.00"))
        self.assertNotIn("can_reserve_redirect", row)


class RouteProposalTests(RedirectBase):
    def propose(self, trip, **data):
        body = {"kind": "redirect", "point": self.izmail.id, "consignee": self.dunai.id,
                "reason": "Термінал переповнений", **data}
        return self.client.post(reverse("api:trip-route-propose", args=[trip.id]), body,
                                content_type="application/json")

    def test_consignee_proposes_customer_uses_in_one_click(self):
        trip = self.in_transit
        self.login(TERMINAL)
        state = self.state(trip).json()
        self.assertTrue(state["can_propose_route"])
        self.assertNotIn("relocate_loading", state["propose"]["modes"])  # одержувач не пропонує точку завантаження
        self.assertEqual(self.propose(trip, kind="relocate", stage="loading", point=self.vorskla.id).status_code, 400)
        r = self.propose(trip)
        self.assertEqual(r.status_code, 201, r.content)
        proposal = TripRouteProposal.objects.get(trip=trip)
        self.assertEqual((proposal.side, proposal.company), ("consignee", self.terminal))
        self.assertFalse(R.objects.filter(trip=trip).exists())  # склад запит перевізнику не створює
        self.assertEqual(self.propose(trip).status_code, 400)  # одна відкрита пропозиція
        note = Notification.objects.filter(user__email=AGRO, kind=Notification.Kind.CHANGE_REQUESTED).latest("id")
        self.assertEqual(note.link, f"/cabinet/trips/{trip.id}?route_proposal={proposal.id}")
        self.assertIn("пропонує", note.text)

        self.login(AGRO)
        data = self.state(trip).json()
        item = data["route_proposals"][0]
        self.assertTrue(item["can_use"])
        self.assertEqual((item["mode"], item["point"]["id"], item["consignee"]["id"]),
                         ("redirect", self.izmail.id, self.dunai.id))
        r = self.redirect(trip, rate="1000", proposal=proposal.id)
        self.assertEqual(r.status_code, 201, r.content)
        proposal.refresh_from_db()
        self.assertEqual(proposal.state, TripRouteProposal.State.USED)
        self.assertEqual(proposal.request, R.objects.get(trip=trip))
        self.assertTrue(Notification.objects.filter(user__email=TERMINAL, text__contains="за вашою пропозицією")
                        .exists())

    def test_shipper_proposes_loading_point_and_customer_dismisses(self):
        trip = self.planned
        self.login(NYVA)
        self.assertIn("relocate_loading", self.state(trip).json()["propose"]["modes"])
        r = self.propose(trip, kind="relocate", stage="loading", point=self.vorskla.id, consignee=None)
        self.assertEqual(r.status_code, 201, r.content)
        proposal = TripRouteProposal.objects.get(trip=trip)
        self.login(NYVA)
        self.assertEqual(self.client.post(reverse("api:route-proposal-dismiss", args=[proposal.id])).status_code, 403)
        self.login(AGRO)
        r = self.client.post(reverse("api:route-proposal-dismiss", args=[proposal.id]), {"note": "Зерно є"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        proposal.refresh_from_db()
        self.assertEqual(proposal.state, TripRouteProposal.State.DISMISSED)
        self.assertTrue(Notification.objects.filter(user__email=NYVA, text__contains="відхилив").exists())

    def test_customer_and_carrier_cannot_propose(self):
        self.login(AGRO)
        self.assertFalse(self.state(self.in_transit).json()["can_propose_route"])
        self.assertEqual(self.propose(self.in_transit).status_code, 403)
        self.login(PT)
        self.assertEqual(self.propose(self.in_transit).status_code, 403)


class RedirectCounterpartyTests(RedirectBase):
    def ids(self):
        rows = self.client.get(reverse("api:counterparties")).json()
        rows = rows["results"] if isinstance(rows, dict) else rows
        return {c["id"]: c for c in rows}

    def test_new_consignee_becomes_counterparty(self):
        trip = self.in_transit
        self.login(AGRO)
        self.redirect(trip, rate="")
        req = R.objects.get(trip=trip)
        self.login(PT)
        self.assertNotIn(self.dunai.id, self.ids())
        self.act(req, "approve")
        mine = self.ids()
        self.assertIn(self.dunai.id, mine)  # перевізник
        self.assertIn("consignee", [r["code"] for r in mine[self.dunai.id]["roles"]])
        self.assertEqual(self.client.get(reverse("api:counterparty", args=[self.dunai.id])).status_code, 200)
        self.login(AGRO)
        self.assertIn(self.dunai.id, self.ids())  # замовник
        self.login(DUNAI)  # новий одержувач бачить замовника й перевізника
        theirs = self.ids()
        self.assertIn(self.agro.id, theirs)
        self.assertIn(trip.allocation.carrier_id, theirs)
        self.assertIn(trip.id, [t["id"] for t in self.client.get(
            reverse("api:counterparty", args=[trip.allocation.carrier_id])).json()["trips"]])
