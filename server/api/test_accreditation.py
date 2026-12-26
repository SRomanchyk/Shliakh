"""Акредитація (ОП-1): документи компанії, черга оператора, рішення й журнал (ОП-5)."""

import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from audit.models import AuditEntry
from companies.models import Company, CompanyDocument

TMP_MEDIA = tempfile.mkdtemp(prefix="shliakh-test-media-")
ZL = "dispatch@zernolog.example"
MLYN = "lab@stolychnyi-mlyn.example"


def pdf(name="licence.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4 demo", content_type="application/pdf")


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class AccreditationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_demo_companies", stdout=io.StringIO())
        User = get_user_model()
        cls.zl_user = User.objects.get(email=ZL)
        cls.zl = cls.zl_user.memberships.get().company
        cls.operator = User.objects.create_superuser(email="operator@shliakh.test", password="x-Strong-123")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)

    def url(self, company=None):
        return reverse("api:company-documents", args=[(company or self.zl).id])

    def upload(self, **extra):
        data = {"kind": "license", "number": "АГ 123456", "valid_to": "2028-01-31", "file": pdf()} | extra
        return self.client.post(self.url(), data)

    def test_company_uploads_and_sees_only_own_documents(self):
        self.client.force_login(self.zl_user)
        r = self.upload()
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["status"], "pending")
        data = self.client.get(self.url()).json()
        self.assertEqual(len(data["documents"]), 1)
        self.assertTrue(any(k["value"] == "liability" for k in data["kinds"]))
        doc_id = r.json()["id"]
        self.assertEqual(self.client.get(reverse("api:company-document-file", args=[doc_id])).status_code, 200)
        self.assertTrue(AuditEntry.objects.filter(action="document_uploaded", company=self.zl).exists())

        self.client.force_login(get_user_model().objects.get(email=MLYN))
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(self.upload().status_code, 404)
        self.assertEqual(self.client.get(reverse("api:company-document-file", args=[doc_id])).status_code, 404)

    def test_bad_uploads(self):
        self.client.force_login(self.zl_user)
        exe = SimpleUploadedFile("virus.exe", b"MZ", content_type="application/octet-stream")
        self.assertEqual(self.upload(file=exe).status_code, 400)
        self.assertEqual(self.upload(kind="passport").status_code, 400)
        self.assertEqual(self.upload(valid_to="31.01.2028").status_code, 400)
        r = self.client.post(self.url(), {"kind": "license"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(CompanyDocument.objects.count(), 0)

    def test_operator_reviews_in_admin_and_raises_level(self):
        self.client.force_login(self.zl_user)
        doc_id = self.upload().json()["id"]
        self.client.force_login(self.operator)
        queue = self.client.get(reverse("admin:companies_companydocument_changelist"))
        self.assertContains(queue, "АГ 123456")
        change = reverse("admin:companies_companydocument_change", args=[doc_id])
        r = self.client.post(change, {"status": "rejected", "review_note": ""})
        self.assertEqual(r.status_code, 200)  # форма з помилкою: потрібен коментар
        self.assertEqual(CompanyDocument.objects.get(pk=doc_id).status, "pending")
        r = self.client.post(change, {"status": "approved", "review_note": ""})
        self.assertEqual(r.status_code, 302)
        doc = CompanyDocument.objects.get(pk=doc_id)
        self.assertEqual((doc.status, doc.reviewed_by), ("approved", self.operator))

        level_before = self.zl.accreditation
        from companies import services
        services.set_accreditation(self.zl, Company.Accreditation.FULL, self.operator, "тест")
        entries = AuditEntry.objects.filter(company=self.zl).values_list("action", flat=True)
        self.assertIn("document_approved", entries)
        if level_before != Company.Accreditation.FULL:
            self.assertIn("accreditation", entries)

        self.client.force_login(self.zl_user)
        self.assertEqual(self.client.get(self.url()).json()["documents"][0]["status"], "approved")

    def test_audit_log_is_read_only_in_admin(self):
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(reverse("admin:audit_auditentry_changelist")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:audit_auditentry_add")).status_code, 403)
