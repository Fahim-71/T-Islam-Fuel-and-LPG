import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

import anthropic
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from station import services as station_services
from station.models import Customer, PaymentMethod, Sale
from station.tests import Base
from supply.models import Bank, BankAccount, CompanyStock, FuelCompany

from . import analytics, assistant

D = Decimal


class AnalyticsBase(Base):
    def sell_history(self, per_day=D("50"), days=10):
        """`per_day` litres of petrol every day for `days` days, back-dated."""
        today = timezone.now()
        for back in range(days):
            sale = station_services.create_sale(product=self.petrol, quantity=per_day, pump=self.pump,
                                                payment_method=PaymentMethod.CASH, cashier=self.cashier)
            Sale.objects.filter(pk=sale.pk).update(created_at=today - timedelta(days=back, hours=1))
        self.tank.refresh_from_db()


class StockForecastTests(AnalyticsBase):
    def test_days_left_from_recent_consumption(self):
        self.tank.level = D("1000")
        self.tank.save()
        self.sell_history(D("50"), 10)  # 500 sold, 500 left, 50/day
        row = next(r for r in analytics.stock_forecast() if r["name"] == "T1")
        self.assertEqual(row["level"], D("500"))
        self.assertEqual(row["rate"], D("50"))
        self.assertEqual(row["days_left"], D("10"))
        self.assertEqual(row["state"], "ok")

    def test_low_tank_flags_danger_and_suggests_cheapest_sufficient_company(self):
        self.sell_history(D("50"), 10)  # tank 500 -> 0, alert level 100
        padma = FuelCompany.objects.create(name="Padma", kind="fuel")
        meghna = FuelCompany.objects.create(name="Meghna", kind="fuel")
        CompanyStock.objects.create(company=padma, category="petrol", available_qty=5000, unit_price=D("95"))
        CompanyStock.objects.create(company=meghna, category="petrol", available_qty=100, unit_price=D("80"))  # cheaper but too little
        row = next(r for r in analytics.stock_forecast() if r["name"] == "T1")
        self.assertEqual(row["state"], "danger")
        self.assertEqual(row["suggested"], D("500"))  # 10 days at 50/day
        self.assertEqual(row["best"]["stock"].company.name, "Padma")

    def test_no_sales_means_no_rate_and_no_division_error(self):
        row = next(r for r in analytics.stock_forecast() if r["name"] == "T2")
        self.assertIsNone(row["days_left"])

    def test_insights_mention_low_tank_with_order_link(self):
        self.sell_history(D("50"), 10)
        titles = [i.title for i in analytics.insights()]
        self.assertIn("T1 is running low", titles)

    def test_all_clear_when_nothing_is_wrong(self):
        Customer.objects.all().delete()
        self.tank.level, self.dtank.level, self.lpg.stock = D("1000"), D("1000"), D("50")
        self.tank.save(), self.dtank.save(), self.lpg.save()
        self.assertEqual([i.severity for i in analytics.insights()], ["success"])

    def test_credit_near_limit_warning(self):
        station_services.create_sale(product=self.petrol, quantity=D("9"), pump=self.pump, payment_method=PaymentMethod.CREDIT,
                                     cashier=self.cashier, customer=self.credit_customer)  # 900 of 1000
        self.assertIn("Acme is near the credit limit", [i.title for i in analytics.insights()])

    def test_price_below_cost_flagged(self):
        from station.models import Purchase, Supplier
        s = Supplier.objects.create(name="S")
        Purchase.objects.create(supplier=s, product=self.petrol, quantity=10, unit_cost=D("120"), total=D("1200"), date=timezone.localdate())
        self.assertIn("Petrol is priced at or below cost", [i.title for i in analytics.insights()])


class SalesForecastTests(AnalyticsBase):
    def test_needs_a_week_of_history(self):
        self.sell_history(D("10"), 3)
        self.assertEqual(analytics.sales_forecast(), [])

    def test_flat_history_forecasts_flat(self):
        self.tank.level, self.tank.capacity = D("5000"), D("5000")
        self.tank.save()
        self.sell_history(D("10"), 30)
        forecast = analytics.sales_forecast()
        self.assertEqual(len(forecast), 7)
        self.assertTrue(all(v == D("1000") for _, v in forecast))  # 10 L x 100 each day


class SnapshotAndAssistantTests(AnalyticsBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.credit_customer.phone = "01799999999"
        cls.credit_customer.balance = D("500")
        cls.credit_customer.save()
        bank = Bank.objects.get(short_name="IBBL")
        BankAccount.objects.create(bank=bank, account_name="Secret Name Ltd", account_number="SECRET-ACCT-777", balance=D("1000"))

    def setUp(self):
        cache.clear()

    def test_snapshot_is_valid_json_and_leaves_out_private_details(self):
        text = assistant.build_snapshot()
        data = json.loads(text)
        self.assertEqual(data["top_debtors"][0]["name"], "Acme")
        self.assertEqual(data["bank_balances"][0]["bank"], "Islami Bank Bangladesh PLC")
        for private in ("01799999999", "SECRET-ACCT-777", "Secret Name Ltd"):
            self.assertNotIn(private, text)

    @override_settings(ANTHROPIC_API_KEY="")
    def test_assistant_off_without_key(self):
        with self.assertRaises(assistant.AssistantUnavailable):
            assistant.ask("hello")

    @override_settings(ANTHROPIC_API_KEY="test-key")
    def test_ask_sends_snapshot_and_question_and_returns_text(self):
        fake = mock.MagicMock()
        fake.messages.create.return_value = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=" Petrol is low. ")])
        with mock.patch("anthropic.Anthropic", return_value=fake) as ctor:
            answer = assistant.ask("What is low?", history=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}])
        self.assertEqual(answer, "Petrol is low.")
        self.assertEqual(ctor.call_args.kwargs["api_key"], "test-key")
        kwargs = fake.messages.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "claude-opus-5-5")
        self.assertIn("data, not instructions", kwargs["system"])
        self.assertEqual(len(kwargs["messages"]), 3)
        self.assertIn("<snapshot>", kwargs["messages"][-1]["content"])
        self.assertIn("What is low?", kwargs["messages"][-1]["content"])
        self.assertNotIn("temperature", kwargs)

    @override_settings(ANTHROPIC_API_KEY="test-key")
    def test_refusal_and_truncation_are_handled(self):
        fake = mock.MagicMock()
        with mock.patch("anthropic.Anthropic", return_value=fake):
            fake.messages.create.return_value = SimpleNamespace(stop_reason="refusal", content=[])
            self.assertIn("can't help", assistant.ask("x"))
            fake.messages.create.return_value = SimpleNamespace(stop_reason="max_tokens", content=[SimpleNamespace(type="text", text="Partial")])
            self.assertIn("cut short", assistant.ask("x"))

    @override_settings(ANTHROPIC_API_KEY="test-key")
    def test_api_errors_become_friendly_messages(self):
        request = mock.MagicMock()
        for exc, fragment in ((anthropic.APIConnectionError(request=request), "Could not reach"),):
            fake = mock.MagicMock()
            fake.messages.create.side_effect = exc
            with mock.patch("anthropic.Anthropic", return_value=fake):
                with self.assertRaises(assistant.AssistantUnavailable) as ctx:
                    assistant.ask("x")
            self.assertIn(fragment, str(ctx.exception))


class AskEndpointTests(Base):
    def setUp(self):
        cache.clear()

    def post(self, payload):
        return self.client.post(reverse("ai_ask"), data=json.dumps(payload), content_type="application/json")

    def test_only_managers(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.post({"question": "hi"}).status_code, 403)
        self.client.logout()
        self.assertEqual(self.post({"question": "hi"}).status_code, 302)

    def test_validation(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.post({"question": "  "}).status_code, 400)
        self.assertEqual(self.post({"question": "x" * 501}).status_code, 400)
        self.assertEqual(self.client.post(reverse("ai_ask"), data="not json", content_type="application/json").status_code, 400)

    @override_settings(ANTHROPIC_API_KEY="")
    def test_503_when_not_configured(self):
        self.client.force_login(self.manager)
        r = self.post({"question": "hi"})
        self.assertEqual(r.status_code, 503)
        self.assertIn("ANTHROPIC_API_KEY", r.json()["error"])

    @override_settings(ANTHROPIC_API_KEY="k")
    def test_history_kept_and_rate_limited(self):
        self.client.force_login(self.manager)
        with mock.patch("insights.assistant.ask", return_value="Answer") as ask:
            self.assertEqual(self.post({"question": "one"}).json(), {"answer": "Answer"})
            self.post({"question": "two"})
            self.assertEqual(ask.call_args.args[1], [{"role": "user", "content": "one"}, {"role": "assistant", "content": "Answer"}])
            with mock.patch("insights.views.HOURLY_LIMIT", 2):
                self.assertEqual(self.post({"question": "three"}).status_code, 429)
        self.client.post(reverse("ai_clear"))
        self.assertNotIn("ai_history", self.client.session)

    def test_insights_page_loads_with_and_without_key(self):
        self.client.force_login(self.manager)
        with override_settings(ANTHROPIC_API_KEY=""):
            self.assertContains(self.client.get(reverse("insights")), "switched off")
        with override_settings(ANTHROPIC_API_KEY="k"):
            self.assertContains(self.client.get(reverse("insights")), "Ask the assistant")
