from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from station import tests as base
from station.models import Product, Purchase

from . import services
from .models import Bank, BankAccount, BankTransaction, CompanyStock, FuelCompany, SupplyOrder

D = Decimal


class SupplyBase(base.Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.bank = Bank.objects.get(short_name="IBBL")
        cls.account = BankAccount.objects.create(bank=cls.bank, account_name="Station", account_number="111")
        services.post_transaction(account=cls.account, kind="deposit", amount=D("1000000"), user=cls.manager)
        cls.padma = FuelCompany.objects.create(name="Padma", kind="fuel")
        cls.meghna = FuelCompany.objects.create(name="Meghna", kind="fuel")
        cls.gas = FuelCompany.objects.create(name="Gas Co", kind="lpg")
        CompanyStock.objects.create(company=cls.padma, category="petrol", available_qty=10000, unit_price=D("95"))
        CompanyStock.objects.create(company=cls.meghna, category="petrol", available_qty=3000, unit_price=D("90"))
        CompanyStock.objects.create(company=cls.gas, category="lpg", available_qty=50, unit_price=D("1400"))

    def order(self, **kw):
        args = dict(company=self.padma, product=self.petrol, tank=self.tank, quantity=D("400"), bank_account=self.account,
                    payment_method="transfer", user=self.manager)
        args.update(kw)
        return services.place_order(**args)


class BanksTests(SupplyBase):
    def test_bangladeshi_banks_are_preloaded(self):
        names = set(Bank.objects.values_list("short_name", flat=True))
        self.assertTrue({"IBBL", "AIBL", "BRAC", "IFIC"} <= names)

    def test_withdrawal_cannot_overdraw(self):
        with self.assertRaises(ValidationError):
            services.post_transaction(account=self.account, kind="withdrawal", amount=D("2000000"), user=self.manager)

    def test_ledger_tracks_balance(self):
        services.post_transaction(account=self.account, kind="withdrawal", amount=D("250000"), user=self.manager)
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, D("750000.00"))
        self.assertEqual(self.account.transactions.first().balance_after, D("750000.00"))


class AvailabilityTests(SupplyBase):
    def test_sufficient_companies_listed_first_cheapest_first(self):
        rows = services.find_suppliers("petrol", D("2000"))
        self.assertEqual([r["stock"].company.name for r in rows], ["Meghna", "Padma"])
        self.assertTrue(all(r["enough"] for r in rows))

    def test_shortfall_is_reported(self):
        rows = services.find_suppliers("petrol", D("5000"))
        self.assertEqual(rows[0]["stock"].company.name, "Padma")
        self.assertTrue(rows[0]["enough"])
        self.assertFalse(rows[1]["enough"])
        self.assertEqual(rows[1]["shortfall"], D("2000"))


class OrderFlowTests(SupplyBase):
    def test_order_reserves_company_stock(self):
        o = self.order()
        self.assertEqual(o.total, D("38000.00"))
        self.assertEqual(CompanyStock.objects.get(company=self.padma).available_qty, D("9600"))

    def test_cannot_order_more_than_company_has(self):
        with self.assertRaises(ValidationError):
            self.order(company=self.meghna, quantity=D("3001"))

    def test_lpg_company_cannot_sell_fuel(self):
        with self.assertRaises(ValidationError):
            self.order(company=self.gas)

    def test_pay_debits_the_account_once(self):
        o = self.order()
        services.pay_order(o, self.manager, reference="BEFTN-1")
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, D("962000.00"))
        o.refresh_from_db()
        self.assertEqual((o.status, o.bank_reference), ("paid", "BEFTN-1"))
        with self.assertRaises(ValidationError):
            services.pay_order(o, self.manager)

    def test_pay_fails_when_balance_is_too_low(self):
        o = self.order(quantity=D("9000"))
        services.post_transaction(account=self.account, kind="withdrawal", amount=D("900000"), user=self.manager)
        with self.assertRaises(ValidationError):
            services.pay_order(o, self.manager)
        o.refresh_from_db()
        self.assertEqual(o.status, "placed")

    def test_cannot_deliver_unpaid_order(self):
        with self.assertRaises(ValidationError):
            services.deliver_order(self.order(), self.manager)

    def test_delivery_adds_stock_and_creates_purchase(self):
        o = self.order()
        services.pay_order(o, self.manager)
        services.deliver_order(o, self.manager)
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("900"))
        o.refresh_from_db()
        self.assertEqual(o.status, "delivered")
        self.assertEqual(Purchase.objects.get(supply_order=o).total, D("38000.00"))

    def test_lpg_delivery_adds_cylinders(self):
        o = self.order(company=self.gas, product=self.lpg, tank=None, quantity=D("20"))
        services.pay_order(o, self.manager)
        services.deliver_order(o, self.manager)
        self.lpg.refresh_from_db()
        self.assertEqual(self.lpg.stock, D("25"))

    def test_delivery_fails_if_tank_has_no_room(self):
        o = self.order(quantity=D("500"))
        services.pay_order(o, self.manager)
        self.tank.level = D("900")
        self.tank.save()
        with self.assertRaises(ValidationError):
            services.deliver_order(o, self.manager)
        o.refresh_from_db()
        self.assertEqual(o.status, "paid")

    def test_cancel_unpaid_restores_company_stock(self):
        o = self.order()
        services.cancel_order(o, self.manager)
        self.assertEqual(CompanyStock.objects.get(company=self.padma).available_qty, D("10000"))

    def test_cancel_paid_refunds_the_bank(self):
        o = self.order()
        services.pay_order(o, self.manager)
        services.cancel_order(o, self.manager)
        self.account.refresh_from_db()
        self.assertEqual(self.account.balance, D("1000000.00"))
        self.assertTrue(BankTransaction.objects.filter(order=o, kind="refund").exists())
        with self.assertRaises(ValidationError):
            services.cancel_order(o, self.manager)

    def test_delivered_order_cannot_be_cancelled(self):
        o = self.order()
        services.pay_order(o, self.manager)
        services.deliver_order(o, self.manager)
        with self.assertRaises(ValidationError):
            services.cancel_order(o, self.manager)


class SupplyViewTests(SupplyBase):
    def test_cashier_is_locked_out(self):
        self.client.force_login(self.cashier)
        for name in ("bank_list", "company_list", "availability", "order_list", "order_create"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_order_form_end_to_end(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("order_create"), {
            "company": self.padma.pk, "product": self.petrol.pk, "tank": self.tank.pk, "quantity": "100",
            "bank_account": self.account.pk, "payment_method": "transfer"})
        self.assertEqual(r.status_code, 302)
        order = SupplyOrder.objects.get()
        self.client.post(reverse("order_pay", args=[order.pk]), {"reference": "TXN9"})
        self.client.post(reverse("order_deliver", args=[order.pk]))
        order.refresh_from_db()
        self.assertEqual(order.status, "delivered")

    def test_availability_page(self):
        self.client.force_login(self.manager)
        r = self.client.get(reverse("availability"), {"category": "petrol", "quantity": "5000"})
        self.assertContains(r, "1 of 2")

    def test_company_stock_form_updates_existing_row(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("company_stock"), {"company": self.padma.pk, "category": "petrol",
                                                    "available_qty": "123", "unit_price": "99", "note": ""})
        stock = CompanyStock.objects.get(company=self.padma, category="petrol")
        self.assertEqual(stock.available_qty, D("123"))
        self.assertEqual(CompanyStock.objects.filter(company=self.padma, category="petrol").count(), 1)
