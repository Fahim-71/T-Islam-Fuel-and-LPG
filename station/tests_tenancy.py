"""Multi-station isolation. Station B's records are all named "ZZB ..." so any leak into station A's pages is visible."""
import inspect
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import QuerySet
from django.test import override_settings
from django.urls import reverse

from assets.models import Asset, Document
from hr.models import Employee, Payslip
from notify.models import SmsLog
from supply import services as supply_services
from supply.models import Bank, BankAccount, CompanyStock, FuelCompany, SupplyOrder

from . import services, views, views_shifts, views_stations
from .forms import ProductForm
from .models import Customer, Expense, PaymentMethod, Product, Pump, Sale, Shift, Station, Supplier, Tank
from .tenancy import StationOwned, use_station
from .tests import Base

D = Decimal
User = get_user_model()


class TwoStations(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.A = cls.main
        cls.B = Station.objects.create(code="b", name="ZZB Station")
        cls.owner = User.objects.create_superuser("owner", password="pw")
        cls.b_user = User.objects.create_user("b_mgr", password="pw")
        cls.b_user.groups.add(*cls.manager.groups.all())
        cls.B.users.add(cls.b_user)
        company = FuelCompany.objects.create(name="Shared Oil", kind="fuel")
        CompanyStock.objects.create(company=company, category="petrol", available_qty=5000, unit_price=D("90"))
        with use_station(cls.B):
            cls.b_petrol = Product.objects.create(name="ZZB Petrol", category="petrol", price=D("200"))
            cls.b_tank = Tank.objects.create(name="ZZB Tank", product=cls.b_petrol, capacity=1000, level=500, reorder_level=50)
            cls.b_pump = Pump.objects.create(name="ZZB Pump", tank=cls.b_tank)
            cls.b_customer = Customer.objects.create(name="ZZB Customer", phone="01712345678", credit_limit=5000)
            cls.b_supplier = Supplier.objects.create(name="ZZB Supplier")
            cls.b_sale = services.create_sale(product=cls.b_petrol, quantity=D("10"), pump=cls.b_pump, payment_method=PaymentMethod.CASH,
                                              cashier=cls.b_user)
            cls.b_employee = Employee.objects.create(name="ZZB Employee", join_date=date(2025, 1, 1), monthly_salary=D("1000"))
            cls.b_payslip = Payslip.objects.create(employee=cls.b_employee, year=2026, month=1)
            cls.b_account = BankAccount.objects.create(bank=Bank.objects.get(short_name="IBBL"), account_name="ZZB Account", account_number="ZZB-1")
            supply_services.post_transaction(account=cls.b_account, kind="deposit", amount=D("100000"), user=cls.b_user)
            cls.b_order = supply_services.place_order(company=company, product=cls.b_petrol, tank=cls.b_tank, quantity=D("100"),
                                                      bank_account=cls.b_account, payment_method="transfer", user=cls.b_user)
            cls.b_document = Document.objects.create(title="ZZB Document", category="other")
            cls.b_shift = Shift.objects.create(opened_by=cls.b_user, opening_cash=D("100"), note="ZZB shift note")
            Expense.objects.create(category="other", amount=D("5"), note="ZZB expense")
            SmsLog.objects.create(to="8801712345678", message="ZZB message")
        cls.b_asset = Asset.all_stations.get(pump=cls.b_pump)


LIST_PAGES = [
    "dashboard", "about", "sale_list", "sale_create", "stock", "product_list", "product_create", "customer_list", "customer_create",
    "supplier_list", "supplier_create", "purchase_list", "purchase_create", "expense_list", "expense_create", "report",
    "adjustment_create", "tank_create", "pump_create", "shift_list", "shift_open", "shift_current", "meters", "bank_list",
    "bank_create", "availability", "order_list", "order_create", "employee_list", "employee_create", "attendance", "leave_list",
    "leave_create", "payroll", "resources", "asset_list", "asset_create", "document_list", "document_create", "insights",
    "sms_log", "station_overview",
]


class IsolationTests(TwoStations):
    def test_no_page_of_station_a_shows_station_b_data(self):
        self.client.force_login(self.manager)
        for name in LIST_PAGES + [("sales_report", "day"), ("sales_report", "month"), ("sales_report", "year")]:
            args = name[1:] if isinstance(name, tuple) else []
            url = reverse(name[0] if isinstance(name, tuple) else name, args=args)
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertNotIn("ZZB", r.content.decode(), f"station B data leaked into {url}")

    def test_detail_pages_of_other_station_are_404(self):
        self.client.force_login(self.manager)
        for name, pk in [("sale_detail", self.b_sale.pk), ("sale_receipt", self.b_sale.pk), ("customer_detail", self.b_customer.pk),
                         ("customer_update", self.b_customer.pk), ("employee_detail", self.b_employee.pk), ("payslip", self.b_payslip.pk),
                         ("asset_detail", self.b_asset.pk), ("bank_detail", self.b_account.pk), ("order_detail", self.b_order.pk),
                         ("shift_detail", self.b_shift.pk), ("document_update", self.b_document.pk), ("tank_update", self.b_tank.pk),
                         ("pump_update", self.b_pump.pk), ("product_update", self.b_petrol.pk)]:
            self.assertEqual(self.client.get(reverse(name, args=[pk])).status_code, 404, name)

    def test_actions_on_other_station_records_do_nothing(self):
        self.client.force_login(self.manager)
        for name, pk in [("sale_void", self.b_sale.pk), ("order_pay", self.b_order.pk), ("order_cancel", self.b_order.pk),
                         ("customer_pay", self.b_customer.pk), ("sms_remind", self.b_customer.pk)]:
            self.assertEqual(self.client.post(reverse(name, args=[pk]), {"amount": "1", "method": "cash"}).status_code, 404, name)
        self.b_sale.refresh_from_db()
        self.assertFalse(self.b_sale.is_void)
        self.assertEqual(SupplyOrder.all_stations.get(pk=self.b_order.pk).status, "placed")

    def test_cannot_sell_station_b_product_from_station_a(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("sale_create"), {"product": self.b_petrol.pk, "pump": self.b_pump.pk, "quantity": "5",
                                                      "payment_method": "cash", "discount": "0"})
        self.assertEqual(r.status_code, 200)  # form re-shown with an error
        self.assertEqual(Sale.all_stations.filter(station=self.B).count(), 1)  # still just the fixture sale
        self.b_tank.refresh_from_db()
        self.assertEqual(self.b_tank.level, D("490"))

    def test_service_refuses_to_mix_stations(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            services.create_sale(product=self.petrol, quantity=D("1"), pump=self.b_pump, payment_method=PaymentMethod.CASH, cashier=self.cashier)

    def test_same_names_allowed_in_different_stations_but_not_twice_in_one(self):
        self.assertTrue(Product.all_stations.filter(station=self.B, name="ZZB Petrol").exists())
        with use_station(self.B):
            Product.objects.create(name="Petrol", category="petrol", price=D("1"))  # "Petrol" also exists at A
        self.client.force_login(self.manager)
        r = self.client.post(reverse("product_create"), {"name": "Petrol", "category": "petrol", "price": "5", "vat_rate": "0",
                                                         "stock": "0", "empty_stock": "0", "reorder_level": "0", "is_active": "on"})
        self.assertEqual(r.status_code, 200)  # a form error, not a crash
        self.assertContains(r, "already exists")

    def test_new_records_go_to_the_active_station(self):
        self.client.force_login(self.b_user)
        self.client.post(reverse("customer_create"), {"name": "New B customer", "credit_limit": "0", "sms_opt_in": "on", "is_active": "on"})
        self.assertEqual(Customer.all_stations.get(name="New B customer").station, self.B)
        with use_station(self.A):
            self.assertFalse(Customer.objects.filter(name="New B customer").exists())

    def test_each_station_can_have_its_own_open_shift(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("shift_open"), {"opening_cash": "50"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Shift.all_stations.filter(closed_at__isnull=True).count(), 2)


class AccessAndSwitchingTests(TwoStations):
    def test_user_without_a_station_sees_nothing_and_is_told_why(self):
        loner = User.objects.create_user("loner", password="pw")
        loner.groups.add(*self.manager.groups.all())
        self.client.force_login(loner)
        r = self.client.get(reverse("sale_list"))
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "No station assigned", status_code=403)
        self.assertEqual(self.client.get("/login/").status_code, 200)

    def test_owner_sees_every_station_and_can_switch(self):
        self.client.force_login(self.owner)
        r = self.client.get(reverse("product_list"))
        self.assertContains(r, "Working on")
        self.assertNotContains(r, "ZZB Petrol")  # starts on the first station (A)
        self.client.post(reverse("station_switch"), {"station": self.B.pk})
        self.assertContains(self.client.get(reverse("product_list")), "ZZB Petrol")

    def test_cannot_switch_to_a_station_you_do_not_have(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("station_switch"), {"station": self.B.pk}, follow=True)
        self.assertContains(r, "do not have access")
        self.assertNotContains(self.client.get(reverse("product_list")), "ZZB Petrol")

    def test_switch_does_not_redirect_off_site(self):
        self.client.force_login(self.owner)
        r = self.client.post(reverse("station_switch"), {"station": self.B.pk, "next": "https://evil.example/x"})
        self.assertEqual(r["Location"], "/")

    def test_multi_station_user_can_switch_between_theirs(self):
        self.B.users.add(self.manager)
        self.client.force_login(self.manager)
        self.client.post(reverse("station_switch"), {"station": self.B.pk})
        self.assertContains(self.client.get(reverse("product_list")), "ZZB Petrol")
        self.client.post(reverse("station_switch"), {"station": self.A.pk})
        self.assertNotContains(self.client.get(reverse("product_list")), "ZZB Petrol")

    def test_overview_lists_only_your_stations(self):
        self.client.force_login(self.owner)
        r = self.client.get(reverse("station_overview"))
        self.assertContains(r, "ZZB Station")
        self.client.force_login(self.manager)
        self.assertNotContains(self.client.get(reverse("station_overview")), "ZZB Station")

    def test_only_owner_manages_stations(self):
        self.client.force_login(self.manager)
        for name in ("station_list", "station_create"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse("station_list")).status_code, 200)

    def test_create_station_with_copied_products_and_access(self):
        self.client.force_login(self.owner)
        r = self.client.post(reverse("station_create"), {"name": "Third", "code": "third", "copy_from": self.A.pk, "users": [self.manager.pk],
                                                         "is_active": "on", "receipt_footer": "Thanks"})
        self.assertEqual(r.status_code, 302)
        third = Station.objects.get(code="third")
        copied = Product.all_stations.filter(station=third)
        self.assertEqual(set(copied.values_list("name", flat=True)), {"Petrol", "Diesel", "LPG 12"})
        self.assertTrue(all(p.stock == 0 for p in copied))
        self.assertIn(self.manager, third.users.all())

    def test_new_station_starts_empty(self):
        third = Station.objects.create(code="third", name="Third")
        with use_station(third):
            self.assertEqual(Sale.objects.count(), 0)
            self.assertEqual(Product.objects.count(), 0)


class GuardTests(TwoStations):
    def test_no_view_holds_a_queryset_built_at_import_time(self):
        """A class-level `queryset = Model.objects...` is built before any station is chosen, so it would show every
        station's rows. Views must override get_queryset instead."""
        offenders = []
        for module in (views, views_shifts, views_stations):
            for name, cls in inspect.getmembers(module, inspect.isclass):
                qs = cls.__dict__.get("queryset")
                if isinstance(qs, QuerySet) and issubclass(qs.model, StationOwned):
                    offenders.append(f"{module.__name__}.{name}")
        import api.views, hr.views, assets.views, supply.views, notify.views, insights.views
        for module in (api.views, hr.views, assets.views, supply.views, notify.views, insights.views):
            for name, cls in inspect.getmembers(module, inspect.isclass):
                qs = cls.__dict__.get("queryset")
                if isinstance(qs, QuerySet) and issubclass(qs.model, StationOwned):
                    offenders.append(f"{module.__name__}.{name}")
        self.assertEqual(offenders, [])

    def test_every_business_model_is_station_owned(self):
        from django.apps import apps
        shared = {"Station", "Bank", "FuelCompany", "CompanyStock"}  # market-level data, not per station
        missing = [m.__name__ for app in ("station", "supply", "hr", "assets", "notify") for m in apps.get_app_config(app).get_models()
                   if m.__name__ not in shared and not issubclass(m, StationOwned)]
        self.assertEqual(missing, [])

    def test_modelform_fields_do_not_leak_other_stations(self):
        form = ProductForm()  # a ModelForm with no foreign keys
        self.assertNotIn("station", form.fields)
        from assets.forms import DocumentForm
        from .forms import PumpForm
        with use_station(self.A):
            self.assertNotIn(self.b_tank, list(PumpForm().fields["tank"].queryset))
            self.assertNotIn(self.b_asset, list(DocumentForm().fields["asset"].queryset))
