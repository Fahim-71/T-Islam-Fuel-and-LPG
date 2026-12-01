from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from . import services
from .models import Customer, PaymentMethod, Product, Pump, Station, Supplier, Tank
from .permissions import CASHIER, MANAGER

D = Decimal


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.manager = User.objects.create_user("m", password="pw")
        cls.manager.groups.add(Group.objects.get_or_create(name=MANAGER)[0])
        cls.cashier = User.objects.create_user("c", password="pw")
        cls.cashier.groups.add(Group.objects.get_or_create(name=CASHIER)[0])
        cls.main = Station.default()
        cls.main.users.add(cls.manager, cls.cashier)
        cls.petrol = Product.objects.create(name="Petrol", category="petrol", price=D("100"))
        cls.diesel = Product.objects.create(name="Diesel", category="diesel", price=D("90"))
        cls.lpg = Product.objects.create(name="LPG 12", category="lpg", price=D("1500"), stock=D("5"))
        cls.tank = Tank.objects.create(name="T1", product=cls.petrol, capacity=1000, level=500, reorder_level=100)
        cls.dtank = Tank.objects.create(name="T2", product=cls.diesel, capacity=1000, level=500)
        cls.pump = Pump.objects.create(name="P1", tank=cls.tank)
        cls.credit_customer = Customer.objects.create(name="Acme", credit_limit=1000)


class SaleServiceTests(Base):
    def sell(self, **kw):
        args = dict(product=self.petrol, quantity=D("10"), pump=self.pump, payment_method=PaymentMethod.CASH, cashier=self.cashier)
        args.update(kw)
        return services.create_sale(**args)

    def test_fuel_sale_reduces_tank_and_totals(self):
        sale = self.sell()
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("490"))
        self.assertEqual(sale.total, D("1000.00"))
        self.assertTrue(sale.invoice_no.startswith("INV-"))

    def test_cannot_oversell_tank(self):
        with self.assertRaises(ValidationError):
            self.sell(quantity=D("501"))
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("500"))

    def test_pump_must_match_product(self):
        with self.assertRaises(ValidationError):
            self.sell(product=self.diesel)

    def test_lpg_sale_and_exchange(self):
        services.create_sale(product=self.lpg, quantity=D("2"), payment_method=PaymentMethod.CASH,
                             cashier=self.cashier, cylinder_exchange=True)
        self.lpg.refresh_from_db()
        self.assertEqual((self.lpg.stock, self.lpg.empty_stock), (D("3"), D("2")))

    def test_lpg_whole_cylinders_only(self):
        with self.assertRaises(ValidationError):
            services.create_sale(product=self.lpg, quantity=D("1.5"), payment_method=PaymentMethod.CASH, cashier=self.cashier)

    def test_credit_sale_respects_limit(self):
        self.sell(quantity=D("8"), payment_method=PaymentMethod.CREDIT, customer=self.credit_customer)
        self.credit_customer.refresh_from_db()
        self.assertEqual(self.credit_customer.balance, D("800.00"))
        with self.assertRaises(ValidationError):
            self.sell(quantity=D("3"), payment_method=PaymentMethod.CREDIT, customer=self.credit_customer)

    def test_credit_needs_customer(self):
        with self.assertRaises(ValidationError):
            self.sell(payment_method=PaymentMethod.CREDIT)

    def test_void_restores_everything(self):
        sale = self.sell(quantity=D("8"), payment_method=PaymentMethod.CREDIT, customer=self.credit_customer)
        services.void_sale(sale, self.manager)
        self.tank.refresh_from_db()
        self.credit_customer.refresh_from_db()
        self.assertEqual(self.tank.level, D("500"))
        self.assertEqual(self.credit_customer.balance, D("0"))
        with self.assertRaises(ValidationError):
            services.void_sale(sale, self.manager)

    def test_payment_reduces_balance_and_cannot_overpay(self):
        self.sell(quantity=D("5"), payment_method=PaymentMethod.CREDIT, customer=self.credit_customer)
        services.record_payment(customer=self.credit_customer, amount=D("200"), method="cash", user=self.cashier)
        self.credit_customer.refresh_from_db()
        self.assertEqual(self.credit_customer.balance, D("300.00"))
        with self.assertRaises(ValidationError):
            services.record_payment(customer=self.credit_customer, amount=D("301"), method="cash", user=self.cashier)


class StockServiceTests(Base):
    def test_purchase_adds_to_tank_and_checks_capacity(self):
        sup = Supplier.objects.create(name="S")
        kw = dict(supplier=sup, product=self.petrol, tank=self.tank, unit_cost=D("80"), amount_paid=D("0"),
                  date="2026-01-01", user=self.manager)
        services.receive_purchase(quantity=D("400"), **kw)
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("900"))
        with self.assertRaises(ValidationError):
            services.receive_purchase(quantity=D("101"), **kw)

    def test_adjustment_cannot_go_negative(self):
        with self.assertRaises(ValidationError):
            services.adjust_stock(product=self.petrol, tank=self.tank, quantity=D("-501"), reason="x", user=self.manager)
        services.adjust_stock(product=self.petrol, tank=self.tank, quantity=D("-20"), reason="evaporation", user=self.manager)
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("480"))

    def test_price_change_is_logged(self):
        services.set_price(self.petrol, D("110"), self.manager)
        self.petrol.refresh_from_db()
        self.assertEqual(self.petrol.price, D("110"))
        self.assertEqual(self.petrol.price_changes.count(), 1)


class AccessTests(Base):
    def test_anonymous_redirected_to_login(self):
        r = self.client.get(reverse("dashboard"))
        self.assertRedirects(r, "/login/?next=/")

    def test_cashier_can_sell_but_not_see_reports_or_void(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse("sale_create")).status_code, 200)
        self.assertEqual(self.client.get(reverse("report")).status_code, 403)
        self.assertEqual(self.client.get(reverse("purchase_list")).status_code, 403)
        sale = services.create_sale(product=self.petrol, quantity=D("1"), pump=self.pump,
                                    payment_method=PaymentMethod.CASH, cashier=self.cashier)
        self.assertEqual(self.client.post(reverse("sale_void", args=[sale.pk])).status_code, 403)

    def test_manager_pages_load(self):
        self.client.force_login(self.manager)
        sale = services.create_sale(product=self.petrol, quantity=D("1"), pump=self.pump,
                                    payment_method=PaymentMethod.CASH, cashier=self.cashier)
        for name, args in [("dashboard", []), ("sale_list", []), ("sale_create", []), ("sale_detail", [sale.pk]),
                           ("purchase_list", []), ("purchase_create", []), ("stock", []), ("adjustment_create", []),
                           ("product_list", []), ("product_create", []), ("product_update", [self.petrol.pk]),
                           ("tank_create", []), ("tank_update", [self.tank.pk]), ("pump_create", []),
                           ("customer_list", []), ("customer_create", []), ("customer_detail", [self.credit_customer.pk]),
                           ("supplier_list", []), ("supplier_create", []), ("expense_list", []), ("expense_create", []),
                           ("report", [])]:
            with self.subTest(name):
                self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200)

    def test_sale_form_end_to_end(self):
        self.client.force_login(self.cashier)
        r = self.client.post(reverse("sale_create"), {
            "product": self.petrol.pk, "pump": self.pump.pk, "quantity": "20", "payment_method": "cash",
            "vehicle_no": "dhaka-1234"})
        self.assertEqual(r.status_code, 302)
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("480"))

    def test_sale_form_shows_service_error(self):
        self.client.force_login(self.cashier)
        r = self.client.post(reverse("sale_create"), {
            "product": self.petrol.pk, "pump": self.pump.pk, "quantity": "9999", "payment_method": "cash"})
        self.assertContains(r, "left in T1")

    def test_price_edit_through_form_is_logged(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("product_update", args=[self.petrol.pk]), {
            "name": "Petrol", "category": "petrol", "price": "111.00", "vat_rate": "0", "reorder_level": "0", "is_active": "on"})
        self.assertEqual(r.status_code, 302)
        self.petrol.refresh_from_db()
        self.assertEqual(self.petrol.price, D("111.00"))
        self.assertEqual(self.petrol.price_changes.count(), 1)

    def _sale_on(self, when, qty="10", **kw):
        from .models import Sale
        sale = services.create_sale(product=self.petrol, quantity=D(qty), pump=self.pump, payment_method=PaymentMethod.CASH,
                                    cashier=self.cashier, **kw)
        Sale.objects.filter(pk=sale.pk).update(created_at=when)
        return sale

    def test_day_month_year_reports_total_the_right_sales(self):
        from datetime import datetime, timezone as tz
        t = lambda y, m, d, h=10: datetime(y, m, d, h, 0, tzinfo=tz.utc)
        self._sale_on(t(2026, 3, 10), "10")            # 1000 on the day
        self._sale_on(t(2026, 3, 10, 14), "5")         # +500 same day
        self._sale_on(t(2026, 3, 20), "20")            # 2000 later in March
        self._sale_on(t(2026, 4, 2), "30")             # 3000 in April
        voided = self._sale_on(t(2026, 3, 10, 16), "50")
        services.void_sale(voided, self.manager)       # must not count
        self.client.force_login(self.manager)

        day = self.client.get(reverse("sales_report", args=["day"]), {"date": "2026-03-10"})
        self.assertEqual(day.context["revenue"], D("1500"))
        self.assertEqual(day.context["count"], 2)
        self.assertEqual(day.context["voided"], 1)
        self.assertEqual(len(day.context["series"]), 24)

        month = self.client.get(reverse("sales_report", args=["month"]), {"date": "2026-03"})
        self.assertEqual(month.context["revenue"], D("3500"))
        self.assertEqual(len(month.context["series"]), 31)
        self.assertEqual(month.context["prev_revenue"], D("0"))

        year = self.client.get(reverse("sales_report", args=["year"]), {"date": "2026"})
        self.assertEqual(year.context["revenue"], D("6500"))
        self.assertEqual(len(year.context["series"]), 12)
        self.assertEqual(year.context["best"][0], "Mar")  # March 3500 beats April 3000

        april = self.client.get(reverse("sales_report", args=["month"]), {"date": "2026-04"})
        self.assertEqual(april.context["prev_revenue"], D("3500"))
        self.assertAlmostEqual(float(april.context["change"]), -14.29, places=1)

    def test_report_bad_input_falls_back_and_unknown_kind_404s(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("sales_report", args=["day"]), {"date": "garbage"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("sales_report", args=["year"]), {"date": "-5x"}).status_code, 200)
        self.assertEqual(self.client.get("/reports/sales/week/").status_code, 404)
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse("sales_report", args=["day"])).status_code, 403)

    def test_about_page_shows_map_only_when_configured(self):
        self.client.force_login(self.cashier)
        self.assertContains(self.client.get(reverse("about")), "has not been set yet")
        Station.objects.filter(pk=self.main.pk).update(map_query="24.9,91.8", address="Test Road", phone="0170000")
        r = self.client.get(reverse("about"))
        self.assertContains(r, "maps.google.com/maps?q=24.9%2C91.8")
        self.assertContains(r, "Test Road")
        self.assertContains(r, "google.com/maps/search")
        # a map link must be https: a javascript: link is never rendered
        Station.objects.filter(pk=self.main.pk).update(map_link="https://example.com/m")
        self.assertContains(self.client.get(reverse("about")), 'href="https://example.com/m"')

    def test_login_page_shows_only_the_one_photo(self):
        html = self.client.get(reverse("login")).content.decode()
        self.assertEqual(html.count("station/img/photos/"), 1)
        self.assertIn("photos/station-main.jpg", html)

    def test_csv_export(self):
        self.client.force_login(self.manager)
        r = self.client.get(reverse("sales_csv"), {"start": "2020-01-01", "end": "2099-01-01"})
        self.assertEqual(r["Content-Type"], "text/csv")
