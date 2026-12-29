"""Перехід наявних точок на спільний довідник (Д-1).

Правило:
1. Створюємо демо-набір КАТОТТГ (коди DEMO…, позначка «демо»).
2. Компанія, що створила точку, лишається її власником (`company`) і записується як «хто додав»;
   їй — зв'язок «власник складу».
3. Населений пункт шукаємо в старій адресі за «м.», «с.», «смт», «селище» + назва; якщо в довіднику
   рівно один такий пункт — прив'язуємо. Вулицю й номер беремо з «вул./просп./пров./пл./шосе …, N».
   Решта старої адреси («тік №2», «в'їзд №3») не губиться: без вулиці — йде в «вулицю»,
   інакше — на початок приміток для водіїв. Не знайшли пункт — адреса лишається текстом, як була.
4. Очевидні дублікати: ближче 100 м одна до одної І (однакова назва або однакова вулиця з номером).
   Лишаємо найстарішу точку, замовлення переводимо на неї, зв'язки компаній переносимо,
   дублікат видаляємо; у примітці оператора старшої точки — що з чим злито.
"""

import re

from django.db import migrations

from points.katottg import load_demo, match_settlement, parse_legacy_address
from points.models import distance_m, normalize_building, normalize_street


def _leftover(address, street, building, settlement_name):
    parts = [p.strip() for p in address.split(",") if p.strip()]
    rest = []
    for p in parts:
        low = p.lower()
        if "обл" in low or "р-н" in low or "район" in low:
            continue
        if settlement_name and settlement_name in p and re.match(r"^(м\.|с\.|смт|селище|сел\.)", p):
            continue
        if street and p == street:
            continue
        if building and p == building:
            continue
        rest.append(p)
    return ", ".join(rest)


def forwards(apps, schema_editor):
    Territory = apps.get_model("points", "Territory")
    Point = apps.get_model("points", "Point")
    PointLink = apps.get_model("points", "PointLink")
    Order = apps.get_model("orders", "Order")
    load_demo(Territory)

    for p in Point.objects.all().order_by("id"):
        if p.company_id:
            p.added_by_id = p.company_id
            PointLink.objects.get_or_create(point=p, company_id=p.company_id, defaults={"source": "owner"})
        settlement = match_settlement(Territory, p.address)
        if settlement is not None:
            _, name, street, building = parse_legacy_address(p.address)
            rest = _leftover(p.address, street, building, name)
            p.settlement = settlement
            if street:
                p.street, p.building = street[:200], building[:30]
                if rest and rest not in p.entrance_note:
                    p.entrance_note = f"{rest}. {p.entrance_note}".strip()[:1000]
            else:
                p.street = rest[:200]
            chain, node = [], settlement
            while node is not None:
                if node.category != "H":
                    chain.append(node)
                node = node.parent
            labels = []
            for t in chain:
                if t.category == "O":
                    labels.append(f"{t.name} обл.")
                elif t.category in ("P", "B"):
                    labels.append(f"{t.name} р-н")
                else:
                    prefix = {"M": "м.", "K": "м.", "T": "смт", "X": "селище", "C": "с."}.get(t.category, "")
                    labels.append(f"{prefix} {t.name}".strip())
            p.address = ", ".join([x for x in (p.street, p.building) if x] + labels)[:300]
        p.save()

    # Очевидні дублікати
    points = list(Point.objects.all().order_by("created_at", "id"))
    removed = set()
    for i, keep in enumerate(points):
        if keep.id in removed:
            continue
        merged = []
        for dup in points[i + 1:]:
            if dup.id in removed:
                continue
            if distance_m(keep.lat, keep.lng, dup.lat, dup.lng) > 100:
                continue
            same_name = " ".join(keep.name.lower().split()) == " ".join(dup.name.lower().split())
            same_street = bool(keep.street) and normalize_street(keep.street) == normalize_street(dup.street) \
                and normalize_building(keep.building) == normalize_building(dup.building)
            if not (same_name or same_street):
                continue
            Order.objects.filter(loading_point_id=dup.id).update(loading_point_id=keep.id)
            Order.objects.filter(unloading_point_id=dup.id).update(unloading_point_id=keep.id)
            for link in PointLink.objects.filter(point_id=dup.id):
                source = "added" if link.source == "owner" and keep.company_id != link.company_id else link.source
                PointLink.objects.get_or_create(point_id=keep.id, company_id=link.company_id,
                                                defaults={"source": source})
            if keep.use != dup.use:
                keep.use = "both"
            merged.append(f"#{dup.id} «{dup.name}» ({dup.company_id or '—'})")
            removed.add(dup.id)
            dup.delete()
        if merged:
            keep.verification_note = f"Злито дублікати: {', '.join(merged)}"[:300]
            keep.save()


class Migration(migrations.Migration):

    dependencies = [
        ("points", "0002_shared_catalog"),
        ("orders", "0008_split_idle_terms"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
