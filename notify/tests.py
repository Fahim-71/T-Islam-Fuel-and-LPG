import io
import urllib.error
from decimal import Decimal
from unittest import mock

from django.test import override_settings
from django.urls import reverse

from station import services
from station.models import Customer, PaymentMethod
from station.tests import Base

from . import events
from .models import SmsLog
from .services import normalize_bd, send_sms

D = Decimal


class PhoneTests(Base):
    def test_normalises_bangladesh_mobiles(self):
        for raw in ("01712345678", "+8801712345678", "8801712345678", "017-1234 5678", "1712345678", "008801712345678"):
            self.assertEqual(normalize_bd(raw), "8801712345678", raw)

    def test_rejects_everything_else(self):
        for raw in ("", None, "0171234567", "02-9876543", "01212345678", "abc", "+441234567890", "017123456789"):
            self.assertIsNone(normalize_bd(raw), raw)


class BackendTests(Base):
    def test_console_backend_only_records(self):
        log = send_sms("01712345678", "hello", kind=SmsLog.Kind.TEST)
        self.assertEqual((log.status, log.to), ("logged", "8801712345678"))

    def test_invalid_number_fails_cleanly(self):
        log = send_sms("12345", "hello")
        self.assertEqual(log.status, "failed")
        self.assertIn("valid", log.detail)

    @override_settings(SMS_BACKEND="http", SMS_HTTP_URL="https://sms.example/send", SMS_HTTP_METHOD="POST", SMS_API_KEY="SECRET-KEY",
                       SMS_SENDER_ID="TISLAM", SMS_HTTP_PARAMS='{"key": "{key}", "number": "{to}", "text": "{message}", "from": "{sender}"}')
    def test_http_post_sends_the_configured_fields(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"OK 1001"
        with mock.patch("urllib.request.urlopen", return_value=response) as opened:
            log = send_sms("01712345678", "Fuel {braces} & more")
        request = opened.call_args.args[0]
        body = request.data.decode()
        self.assertEqual(log.status, "sent")
        self.assertIn("key=SECRET-KEY", body)
        self.assertIn("number=8801712345678", body)
        self.assertIn("text=Fuel+%7Bbraces%7D+%26+more", body)  # braces and & survive, encoded
        self.assertIn("from=TISLAM", body)
        self.assertEqual(request.get_method(), "POST")
        self.assertNotIn("SECRET-KEY", log.detail + log.message)

    @override_settings(SMS_BACKEND="http", SMS_HTTP_URL="https://sms.example/send", SMS_HTTP_METHOD="GET", SMS_API_KEY="K",
                       SMS_HTTP_PARAMS='{"k": "{key}", "to": "{to}", "m": "{message}"}')
    def test_http_get_puts_fields_in_the_url(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"ok"
        with mock.patch("urllib.request.urlopen", return_value=response) as opened:
            send_sms("01712345678", "hi")
        self.assertEqual(opened.call_args.args[0].full_url, "https://sms.example/send?k=K&to=8801712345678&m=hi")

    @override_settings(SMS_BACKEND="http", SMS_HTTP_URL="https://sms.example/send", SMS_API_KEY="SECRET-KEY")
    def test_gateway_errors_are_logged_never_raised(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.HTTPError("u", 401, "no", {}, io.BytesIO(b""))):
            log = send_sms("01712345678", "x")
        self.assertEqual((log.status, log.detail), ("failed", "Gateway returned HTTP 401."))
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError()):
            self.assertEqual(send_sms("01712345678", "x").status, "failed")

    @override_settings(SMS_BACKEND="http", SMS_HTTP_URL="https://sms.example/send", SMS_HTTP_SUCCESS_TEXT="SUCCESS")
    def test_success_text_must_appear_in_the_reply(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"ERROR: bad key"
        with mock.patch("urllib.request.urlopen", return_value=response):
            log = send_sms("01712345678", "x")
        self.assertEqual(log.status, "failed")
        self.assertIn("bad key", log.detail)

    @override_settings(SMS_BACKEND="http", SMS_HTTP_URL="", SMS_HTTP_PARAMS="not json")
    def test_misconfiguration_is_reported(self):
        self.assertIn("SMS_HTTP_URL", send_sms("01712345678", "x").detail)
        with override_settings(SMS_HTTP_URL="https://x.example", SMS_HTTP_PARAMS="not json"):
            self.assertIn("JSON", send_sms("01712345678", "x").detail)
        with override_settings(SMS_BACKEND="carrier-pigeon"):
            self.assertIn("Unknown", send_sms("01712345678", "x").detail)


class EventTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.credit_customer.phone = "01712345678"
        cls.credit_customer.credit_limit = D("100000")
        cls.credit_customer.save()

    def credit_sale(self, qty="5"):
        return services.create_sale(product=self.petrol, quantity=D(qty), pump=self.pump, payment_method=PaymentMethod.CREDIT,
                                    cashier=self.cashier, customer=self.credit_customer)

    def test_credit_sale_texts_the_customer_after_commit(self):
        with self.captureOnCommitCallbacks(execute=True):
            sale = self.credit_sale()
        log = SmsLog.objects.get(kind="credit_sale")
        self.assertEqual(log.to, "8801712345678")
        self.assertIn(sale.invoice_no, log.message)
        self.assertIn("Balance due Tk 500.00", log.message)
        self.assertEqual(log.customer, self.credit_customer)

    def test_nothing_is_sent_before_the_sale_is_committed(self):
        with self.captureOnCommitCallbacks(execute=False):
            self.credit_sale()
        self.assertFalse(SmsLog.objects.exists())

    def test_no_text_for_cash_sales_opted_out_or_numberless_customers(self):
        with self.captureOnCommitCallbacks(execute=True):
            services.create_sale(product=self.petrol, quantity=D("1"), pump=self.pump, payment_method=PaymentMethod.CASH,
                                 cashier=self.cashier, customer=self.credit_customer)
            Customer.objects.filter(pk=self.credit_customer.pk).update(sms_opt_in=False)
            self.credit_sale()
            Customer.objects.filter(pk=self.credit_customer.pk).update(sms_opt_in=True, phone="")
            self.credit_sale()
        self.assertFalse(SmsLog.objects.exists())

    @override_settings(SMS_ON_CREDIT_SALE=False)
    def test_event_can_be_switched_off(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.credit_sale()
        self.assertFalse(SmsLog.objects.exists())

    def test_payment_receipt(self):
        self.credit_sale()
        with self.captureOnCommitCallbacks(execute=True):
            services.record_payment(customer=self.credit_customer, amount=D("200"), method="cash", user=self.cashier)
        log = SmsLog.objects.get(kind="payment")
        self.assertIn("received Tk 200.00", log.message)
        self.assertIn("Remaining due Tk 300.00", log.message)

    @override_settings(SMS_ALERT_NUMBERS=["01811111111", "01911111111"])
    def test_low_stock_alert_goes_to_managers_once_when_the_level_is_crossed(self):
        # tank is at 500 L with an alert level of 100
        with self.captureOnCommitCallbacks(execute=True):
            services.create_sale(product=self.petrol, quantity=D("350"), pump=self.pump, payment_method="cash", cashier=self.cashier)
        self.assertFalse(SmsLog.objects.filter(kind="low_stock").exists())  # 150 left: still above
        with self.captureOnCommitCallbacks(execute=True):
            services.create_sale(product=self.petrol, quantity=D("100"), pump=self.pump, payment_method="cash", cashier=self.cashier)
        alerts = SmsLog.objects.filter(kind="low_stock")
        self.assertEqual(sorted(a.to for a in alerts), ["8801811111111", "8801911111111"])
        self.assertIn("T1", alerts[0].message)
        with self.captureOnCommitCallbacks(execute=True):
            services.create_sale(product=self.petrol, quantity=D("10"), pump=self.pump, payment_method="cash", cashier=self.cashier)
        self.assertEqual(SmsLog.objects.filter(kind="low_stock").count(), 2)  # no repeat while already low

    def test_a_failing_notification_never_breaks_the_sale(self):
        with mock.patch("notify.events.sale_created", side_effect=RuntimeError("boom")):
            with self.captureOnCommitCallbacks(execute=True):
                sale = self.credit_sale()
        self.assertTrue(sale.pk)
        self.credit_customer.refresh_from_db()
        self.assertEqual(self.credit_customer.balance, D("500.00"))


class ViewTests(Base):
    def test_log_page_test_send_and_reminders(self):
        self.credit_customer.phone, self.credit_customer.balance = "01712345678", D("800")
        self.credit_customer.save()
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse("sms_log")), "SMS messages")
        self.client.post(reverse("sms_test"), {"to": "01712345678"})
        self.assertTrue(SmsLog.objects.filter(kind="test").exists())
        self.assertContains(self.client.post(reverse("sms_test"), {"to": "123"}, follow=True), "Enter a Bangladesh mobile number")
        self.client.post(reverse("sms_remind", args=[self.credit_customer.pk]))
        self.assertIn("800.00", SmsLog.objects.get(kind="reminder").message)
        self.client.post(reverse("sms_remind_all"))
        self.assertEqual(SmsLog.objects.filter(kind="reminder").count(), 2)

    def test_cashiers_cannot_use_sms_pages(self):
        self.client.force_login(self.cashier)
        for name in ("sms_log",):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403)
        self.assertEqual(self.client.post(reverse("sms_test"), {"to": "01712345678"}).status_code, 403)
        self.assertFalse(SmsLog.objects.exists())

    def test_reminder_skips_customers_who_owe_nothing(self):
        self.credit_customer.phone = "01712345678"
        self.credit_customer.save()
        self.client.force_login(self.manager)
        self.client.post(reverse("sms_remind", args=[self.credit_customer.pk]))
        self.assertFalse(SmsLog.objects.exists())
