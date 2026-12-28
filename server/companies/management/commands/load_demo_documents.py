"""Демо-документи компаній для черги акредитації (ОП-1).

Запуск із папки server:  .venv\\Scripts\\python.exe manage.py load_demo_documents
Компанії, у яких документи вже є, пропускає. Файли — заглушки PDF з написом DEMO.
Строки дії зсуваються разом з усіма демо-датами (`--day РРРР-ММ-ДД`, див. trips/demo_clock.py):
прострочений поліс лишається простроченим, чинні — чинними.
"""

import datetime

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from companies.models import Company, CompanyDocument
from trips.demo_clock import add_day_argument, clock

K, S = CompanyDocument.Kind, CompanyDocument.Status

# код компанії: [(вид, номер, діє до (у демо-історії навколо 20.12.2026), стан, коментар оператора)]
# «{valid_to}» у коментарі замінюється на зсунуту дату
DEMO = {
    "99000101": [(K.EDR, "", None, S.APPROVED, "")],
    "99000102": [(K.EDR, "", None, S.APPROVED, ""), (K.AUTHORITY, "Дов. 14/26", "2027-12-31", S.PENDING, "")],
    "99000108": [(K.EDR, "", None, S.APPROVED, ""), (K.LICENSE, "АГ 581044", "2030-05-01", S.APPROVED, ""),
                 (K.LIABILITY, "ЦВ-77120", "2027-08-15", S.APPROVED, "")],
    "99000109": [(K.EDR, "", None, S.APPROVED, ""), (K.LICENSE, "АГ 600218", "2029-11-30", S.APPROVED, ""),
                 (K.LIABILITY, "ЦВ-80411", "2027-12-20", S.PENDING, "")],
    "9900011012": [(K.LICENSE, "АГ 512930", "2028-03-01", S.APPROVED, ""),
                   (K.LIABILITY, "ЦВ-81002", "2027-10-01", S.PENDING, ""),
                   (K.CARGO_INSURANCE, "ВН-3301", "2026-11-30", S.REJECTED,
                    "Поліс прострочено {valid_to} — завантажте чинний.")],
}


def demo_pdf(title: str) -> bytes:
    text = f"DEMO - Shliakh - {title}".encode("ascii", "replace")
    stream = b"BT /F1 18 Tf 60 760 Td (" + text + b") Tj ET"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


class Command(BaseCommand):
    help = "Демо-документи компаній для черги акредитації"

    def add_arguments(self, parser):
        add_day_argument(parser)

    @transaction.atomic
    def handle(self, *args, **options):
        created = 0
        c = clock(options.get("day"))
        now = c.now
        for code, docs in DEMO.items():
            company = Company.objects.filter(code=code).first()
            if company is None or company.documents.exists():
                continue
            for i, (kind, number, valid_to, status, note) in enumerate(docs):
                valid_to = c.date(valid_to) if valid_to else None
                if valid_to:
                    note = note.replace("{valid_to}", f"{valid_to:%d.%m.%Y}")
                doc = CompanyDocument(
                    company=company, kind=kind, number=number, status=status, review_note=note,
                    valid_to=valid_to,
                    reviewed_at=None if status == S.PENDING else now - datetime.timedelta(days=5 - i),
                )
                doc.file.save(f"{kind}-{code}.pdf", ContentFile(demo_pdf(kind)), save=False)
                doc.save()
                # завантажено за тиждень до дня показу — раніше за перевірку
                CompanyDocument.objects.filter(pk=doc.pk).update(uploaded_at=now - datetime.timedelta(days=7 - i))
                created += 1
        self.stdout.write(self.style.SUCCESS(f"Демо-документів: {created}"))
