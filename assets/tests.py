from datetime import timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from station.models import Expense, Pump, Tank
from station.tests import Base

from . import services
from .models import Asset, Document, MaintenanceLog

D = Decimal


class AssetTests(Base):
    def test_pumps_and_tanks_get_equipment_records_automatically(self):
        self.assertEqual(self.pump.asset.category, "dispenser")
        self.assertEqual(self.tank.asset.category, "tank")
        self.assertEqual(Asset.objects.count(), 3)  # 2 tanks + 1 pump from the fixtures

    def test_new_pump_creates_asset_and_rename_follows(self):
        p = Pump.objects.create(name="P9", tank=self.dtank)
        self.assertTrue(Asset.objects.filter(pump=p).exists())
        p.name = "Pump Nine"
        p.save()
        self.assertEqual(Asset.objects.get(pump=p).name, "Pump Nine")

    def test_service_schedule_states(self):
        today = timezone.localdate()
        a = Asset.objects.create(name="Gen", category="generator", last_service=today - timedelta(days=100), service_interval_days=90)
        self.assertEqual(a.service_state, "overdue")
        a.last_service = today - timedelta(days=70)
        self.assertEqual(a.service_state, "soon")
        a.last_service = today
        self.assertEqual(a.service_state, "ok")
        self.assertEqual(Asset(name="x", category="other").service_state, "")

    def test_maintenance_moves_last_service_and_books_expense(self):
        a = Asset.objects.create(name="Gen", category="generator", service_interval_days=90)
        services.log_maintenance(a, self.manager, date=timezone.localdate(), kind="service", description="Oil change", cost=D("5000"))
        a.refresh_from_db()
        self.assertEqual(a.last_service, timezone.localdate())
        self.assertEqual(Expense.objects.get(category="maintenance").amount, D("5000"))

    def test_repair_does_not_reset_service_clock_but_clears_needs_repair(self):
        a = Asset.objects.create(name="CCTV", category="cctv", status="needs_repair")
        services.log_maintenance(a, self.manager, record_expense=False, date=timezone.localdate(), kind="repair", description="New DVR", cost=D("0"))
        a.refresh_from_db()
        self.assertIsNone(a.last_service)
        self.assertEqual(a.status, "working")
        self.assertFalse(Expense.objects.exists())

    def test_attention_list(self):
        today = timezone.localdate()
        Asset.objects.create(name="Old gen", category="generator", last_service=today - timedelta(days=400), service_interval_days=90)
        Asset.objects.create(name="Broken CCTV", category="cctv", status="out_of_service")
        Document.objects.create(title="Fire licence", category="fire", expiry_date=today - timedelta(days=1))
        Document.objects.create(title="Trade licence", category="trade", expiry_date=today + timedelta(days=10))
        Document.objects.create(title="Deed", category="land", expiry_date=today + timedelta(days=900))
        text = " | ".join(t for _, t, _ in services.attention_items())
        for expected in ("Old gen - service overdue", "Broken CCTV", "Fire licence - expired", "Trade licence - expires in 10"):
            self.assertIn(expected, text)
        self.assertNotIn("Deed", text)


class DocumentTests(Base):
    def test_document_states(self):
        today = timezone.localdate()
        self.assertEqual(Document(expiry_date=None).state, "none")
        self.assertEqual(Document(expiry_date=today - timedelta(days=1)).state, "expired")
        self.assertEqual(Document(expiry_date=today + timedelta(days=30)).state, "soon")
        self.assertEqual(Document(expiry_date=today + timedelta(days=31)).state, "valid")

    def test_upload_rejects_dangerous_file_types(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("document_create"), {"title": "Bad", "category": "other",
                                                          "file": SimpleUploadedFile("evil.html", b"<script>alert(1)</script>")})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Document.objects.exists())

    def test_upload_pdf_ok(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("document_create"), {"title": "Licence", "category": "trade", "expiry_date": "2030-01-01",
                                                          "file": SimpleUploadedFile("licence.pdf", b"%PDF-1.4 test", content_type="application/pdf")})
        self.assertEqual(r.status_code, 302)
        d = Document.objects.get()
        d.file.delete()

    def test_expiry_before_issue_rejected(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("document_create"), {"title": "X", "category": "other", "issue_date": "2026-05-01", "expiry_date": "2026-01-01"})
        self.assertContains(r, "expiry date is before the issue date")


class AssetViewTests(Base):
    def test_pages_and_access(self):
        a = Asset.objects.create(name="Gen", category="generator")
        self.client.force_login(self.manager)
        for name, args in [("resources", []), ("asset_list", []), ("asset_create", []), ("asset_detail", [a.pk]),
                           ("asset_update", [a.pk]), ("document_list", []), ("document_create", [])]:
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200, name)
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse("resources")).status_code, 403)

    def test_log_maintenance_through_form(self):
        a = Asset.objects.create(name="Gen", category="generator")
        self.client.force_login(self.manager)
        r = self.client.post(reverse("asset_detail", args=[a.pk]), {"date": "2026-02-01", "kind": "service", "description": "Filters",
                                                                   "cost": "1200", "performed_by": "Tech", "record_expense": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(MaintenanceLog.objects.get().cost, D("1200"))
        self.assertEqual(Expense.objects.get().amount, D("1200"))
