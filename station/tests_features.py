import socket
import threading
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from . import receipt, services, shifts
from .models import Customer, CustomerPayment, MeterReading, PaymentMethod, Sale, Shift
from .tests import Base

D = Decimal


class VatAndDiscountTests(Base):
    def sell(self, **kw):
        args = dict(product=self.petrol, quantity=D("10"), pump=self.pump, payment_method=PaymentMethod.CASH, cashier=self.cashier)
        args.update(kw)
        return services.create_sale(**args)

    def test_no_vat_no_discount_total_is_quantity_times_price(self):
        s = self.sell()
        self.assertEqual((s.subtotal, s.discount, s.vat_amount, s.total), (D("1000.00"), D("0"), D("0"), D("1000.00")))

    @override_settings(PRICES_INCLUDE_VAT=True)
    def test_vat_included_in_the_price(self):
        self.petrol.vat_rate = D("15")
        self.petrol.save()
        s = self.sell()  # 1000 shelf price already contains 15% VAT
        self.assertEqual(s.total, D("1000.00"))
        self.assertEqual(s.vat_amount, D("130.43"))  # 1000 x 15 / 115
        self.assertEqual(s.vat_rate, D("15"))

    @override_settings(PRICES_INCLUDE_VAT=False)
    def test_vat_added_on_top(self):
        self.petrol.vat_rate = D("15")
        self.petrol.save()
        s = self.sell()
        self.assertEqual((s.vat_amount, s.total), (D("150.00"), D("1150.00")))

    @override_settings(PRICES_INCLUDE_VAT=True)
    def test_discount_applies_before_vat(self):
        self.petrol.vat_rate = D("15")
        self.petrol.save()
        s = self.sell(discount=D("100"), discount_reason="Regular customer")
        self.assertEqual(s.total, D("900.00"))
        self.assertEqual(s.vat_amount, D("117.39"))  # 900 x 15 / 115

    def test_price_change_later_does_not_alter_recorded_vat_rate(self):
        self.petrol.vat_rate = D("5")
        self.petrol.save()
        s = self.sell()
        self.petrol.vat_rate = D("15")
        self.petrol.save()
        s.refresh_from_db()
        self.assertEqual(s.vat_rate, D("5"))

    def test_discount_needs_a_reason(self):
        with self.assertRaises(ValidationError):
            self.sell(discount=D("10"))

    def test_discount_cannot_exceed_the_sale(self):
        with self.assertRaises(ValidationError):
            self.sell(discount=D("1000.01"), discount_reason="x")
        with self.assertRaises(ValidationError):
            self.sell(discount=D("-1"), discount_reason="x")

    def test_cashier_discount_is_capped_but_manager_is_not(self):
        with self.assertRaises(ValidationError) as ctx:
            self.sell(discount=D("40"), discount_reason="x", max_discount_percent=3)  # 3% of 1000 = 30
        self.assertIn("at most 3%", str(ctx.exception))
        self.assertEqual(self.sell(discount=D("30"), discount_reason="x", max_discount_percent=3).total, D("970.00"))
        self.assertEqual(self.sell(discount=D("400"), discount_reason="x", max_discount_percent=None).total, D("600.00"))

    def test_failed_discount_leaves_stock_untouched(self):
        with self.assertRaises(ValidationError):
            self.sell(discount=D("10"))
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("500"))

    def test_credit_uses_discounted_total(self):
        self.sell(quantity=D("9"), discount=D("100"), discount_reason="x", payment_method=PaymentMethod.CREDIT, customer=self.credit_customer)
        self.credit_customer.refresh_from_db()
        self.assertEqual(self.credit_customer.balance, D("800.00"))  # 900 - 100

    def test_sale_form_cashier_limit_and_reason(self):
        self.client.force_login(self.cashier)
        base = {"product": self.petrol.pk, "pump": self.pump.pk, "quantity": "10", "payment_method": "cash"}
        r = self.client.post(reverse("sale_create"), {**base, "discount": "50", "discount_reason": "Friend"})
        self.assertContains(r, "at most 3%")
        r = self.client.post(reverse("sale_create"), {**base, "discount": "20"})
        self.assertContains(r, "reason")
        self.assertEqual(self.client.post(reverse("sale_create"), {**base, "discount": "20", "discount_reason": "Loyal"}).status_code, 302)
        self.client.force_login(self.manager)
        self.assertEqual(self.client.post(reverse("sale_create"), {**base, "discount": "200", "discount_reason": "Owner's call"}).status_code, 302)

    def test_receipt_page_and_report_show_vat_and_discount(self):
        self.petrol.vat_rate = D("15")
        self.petrol.save()
        sale = self.sell(discount=D("100"), discount_reason="Promo")
        self.client.force_login(self.manager)
        page = self.client.get(reverse("sale_detail", args=[sale.pk]))
        self.assertContains(page, "Promo")
        self.assertContains(page, "VAT 15%")
        rep = self.client.get(reverse("sales_report", args=["day"]))
        self.assertEqual(rep.context["vat"], sale.vat_amount)
        self.assertEqual(rep.context["discounts"], D("100.00"))


class ShiftTests(Base):
    def sell(self, qty="10", method=PaymentMethod.CASH, **kw):
        return services.create_sale(product=self.petrol, quantity=D(qty), pump=self.pump, payment_method=method, cashier=self.cashier, **kw)

    def test_sales_belong_to_the_open_shift(self):
        before = self.sell()
        self.assertIsNone(before.shift)
        shift = shifts.open_shift(user=self.cashier, opening_cash=D("500"))
        sale = self.sell()
        self.assertEqual(sale.shift, shift)

    def test_only_one_shift_open_per_station(self):
        shifts.open_shift(user=self.cashier, opening_cash=D("0"))
        with self.assertRaises(ValidationError):
            shifts.open_shift(user=self.manager, opening_cash=D("0"))

    def test_expected_cash_counts_cash_sales_and_cash_payments_only(self):
        shift = shifts.open_shift(user=self.cashier, opening_cash=D("500"))
        self.sell("10")                                                   # cash 1000
        self.sell("5", method=PaymentMethod.CARD)                          # not cash
        self.sell("2", method=PaymentMethod.CREDIT, customer=self.credit_customer)  # owed 200, not cash
        services.record_payment(customer=self.credit_customer, amount=D("50"), method="cash", user=self.cashier)
        services.record_payment(customer=self.credit_customer, amount=D("20"), method="mobile", user=self.cashier)
        totals = shifts.summary(shift)
        self.assertEqual(totals["cash_sales"], D("1000.00"))
        self.assertEqual(totals["cash_payments"], D("50.00"))
        self.assertEqual(totals["expected_cash"], D("1550.00"))
        self.assertEqual(totals["count"], 3)

    def test_close_records_the_count_and_the_difference(self):
        shift = shifts.open_shift(user=self.cashier, opening_cash=D("500"))
        self.sell("10")
        closed, nxt = shifts.close_shift(shift, user=self.cashier, counted_cash=D("1480"), cash_drop=D("1000"))
        self.assertIsNone(nxt)
        self.assertEqual((closed.expected_cash, closed.counted_cash, closed.variance), (D("1500.00"), D("1480"), D("-20.00")))
        self.assertEqual(closed.cash_left, D("480"))
        self.assertFalse(closed.is_open)
        self.assertEqual(shifts.suggested_opening_cash(), D("480"))

    def test_handover_opens_the_next_shift_with_the_cash_left(self):
        shift = shifts.open_shift(user=self.cashier, opening_cash=D("500"))
        self.sell("10")
        closed, nxt = shifts.close_shift(shift, user=self.cashier, counted_cash=D("1500"), cash_drop=D("1000"), hand_over_to=self.manager)
        self.assertTrue(nxt.is_open)
        self.assertEqual((nxt.opened_by, nxt.opening_cash), (self.manager, D("500")))
        self.assertEqual(closed.handed_over_to, self.manager)
        self.assertEqual(self.sell().shift, nxt)

    def test_close_validation(self):
        shift = shifts.open_shift(user=self.cashier, opening_cash=D("0"))
        with self.assertRaises(ValidationError):
            shifts.close_shift(shift, user=self.cashier, counted_cash=D("100"), cash_drop=D("200"))
        with self.assertRaises(ValidationError):
            shifts.close_shift(shift, user=self.cashier, counted_cash=D("-1"))
        shifts.close_shift(shift, user=self.cashier, counted_cash=D("0"))
        with self.assertRaises(ValidationError):
            shifts.close_shift(shift, user=self.cashier, counted_cash=D("0"))

    @override_settings(REQUIRE_OPEN_SHIFT=True)
    def test_sales_can_be_blocked_until_a_shift_is_open(self):
        with self.assertRaises(ValidationError):
            self.sell()
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("500"))
        shifts.open_shift(user=self.cashier, opening_cash=D("0"))
        self.sell()

    def test_pages_and_full_flow_through_the_views(self):
        self.client.force_login(self.cashier)
        for name in ("shift_list", "shift_open", "shift_current", "meters"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.post(reverse("shift_open"), {"opening_cash": "200", f"pump_{self.pump.pk}": "1000"}).status_code, 302)
        self.assertContains(self.client.get(reverse("sale_create")), "New sale")
        self.sell("10")
        r = self.client.post(reverse("shift_current"), {"counted_cash": "1200", "cash_drop": "0", f"pump_{self.pump.pk}": "1010"})
        shift = Shift.objects.get()
        self.assertRedirects(r, reverse("shift_detail", args=[shift.pk]))
        self.assertContains(self.client.get(reverse("shift_detail", args=[shift.pk])), "Shift report")
        self.assertEqual(MeterReading.objects.count(), 2)

    def test_handover_through_the_view(self):
        shifts.open_shift(user=self.cashier, opening_cash=D("100"))
        self.client.force_login(self.cashier)
        self.client.post(reverse("shift_current"), {"counted_cash": "100", "cash_drop": "0", "hand_over_to": self.manager.pk})
        current = shifts.current_shift()
        self.assertEqual(current.opened_by, self.manager)


class MeterTests(Base):
    def read(self, value, when=None, **kw):
        return shifts.record_readings(readings=[{"pump": self.pump, "reading": D(value), **kw}], user=self.cashier, taken_at=when)[0]

    def sale_at(self, qty, when):
        sale = services.create_sale(product=self.petrol, quantity=D(qty), pump=self.pump, payment_method=PaymentMethod.CASH, cashier=self.cashier)
        Sale.objects.filter(pk=sale.pk).update(created_at=when)

    def test_matching_meter_and_sales_is_fine(self):
        t0 = timezone.now() - timedelta(hours=8)
        self.read("1000", t0)
        self.sale_at("40", t0 + timedelta(hours=2))
        self.sale_at("60", t0 + timedelta(hours=5))
        self.read("1100", t0 + timedelta(hours=8))
        (row,) = shifts.reconcile()
        self.assertEqual((row["dispensed"], row["sold"], row["variance"], row["flagged"]), (D("100"), D("100"), D("0"), False))

    def test_unrecorded_fuel_is_flagged(self):
        t0 = timezone.now() - timedelta(hours=8)
        self.read("1000", t0)
        self.sale_at("60", t0 + timedelta(hours=2))
        self.read("1100", t0 + timedelta(hours=8))  # meter says 100, only 60 recorded
        (row,) = shifts.reconcile()
        self.assertEqual(row["variance"], D("40"))
        self.assertTrue(row["flagged"])

    def test_small_difference_within_tolerance_is_not_flagged(self):
        t0 = timezone.now() - timedelta(hours=8)
        self.read("1000", t0)
        self.sale_at("98", t0 + timedelta(hours=2))
        self.read("1100", t0 + timedelta(hours=8))  # 2 L off, tolerance is max(3 L, 0.5% of 100)
        self.assertFalse(shifts.reconcile()[0]["flagged"])

    def test_more_recorded_than_dispensed_is_flagged_the_other_way(self):
        t0 = timezone.now() - timedelta(hours=8)
        self.read("1000", t0)
        self.sale_at("100", t0 + timedelta(hours=2))
        self.read("1050", t0 + timedelta(hours=8))
        row = shifts.reconcile()[0]
        self.assertEqual(row["variance"], D("-50"))
        self.assertTrue(row["flagged"])

    def test_voided_sales_do_not_count_as_sold(self):
        t0 = timezone.now() - timedelta(hours=8)
        self.read("1000", t0)
        sale = services.create_sale(product=self.petrol, quantity=D("50"), pump=self.pump, payment_method=PaymentMethod.CASH, cashier=self.cashier)
        Sale.objects.filter(pk=sale.pk).update(created_at=t0 + timedelta(hours=1))
        services.void_sale(sale, self.manager)
        self.read("1050", t0 + timedelta(hours=8))
        self.assertEqual(shifts.reconcile()[0]["variance"], D("50"))  # the pump gave 50 L and no sale stands

    def test_sales_outside_the_window_are_ignored(self):
        t0 = timezone.now() - timedelta(hours=8)
        self.sale_at("30", t0 - timedelta(hours=1))
        self.read("1000", t0)
        self.read("1000", t0 + timedelta(hours=8))
        self.assertEqual(shifts.reconcile()[0]["sold"], D("0"))

    def test_reading_lower_than_last_is_rejected_unless_the_meter_was_reset(self):
        self.read("5000")
        with self.assertRaises(ValidationError):
            self.read("100")
        self.read("100", is_reset=True)

    def test_no_comparison_across_a_reset(self):
        t0 = timezone.now() - timedelta(hours=8)
        self.read("5000", t0)
        self.read("10", t0 + timedelta(hours=4), is_reset=True)
        self.read("60", t0 + timedelta(hours=8))
        rows = shifts.reconcile()
        self.assertEqual(len(rows), 1)  # only 10 -> 60
        self.assertEqual(rows[0]["dispensed"], D("50"))

    def test_batch_is_all_or_nothing(self):
        self.read("5000")
        other = self.pump.__class__.objects.create(name="P2", tank=self.dtank)
        with self.assertRaises(ValidationError):
            shifts.record_readings(readings=[{"pump": other, "reading": D("10")}, {"pump": self.pump, "reading": D("1")}], user=self.cashier)
        self.assertEqual(MeterReading.objects.count(), 1)

    def test_garbage_input_is_a_clean_error(self):
        for bad in ("abc", "", "NaN", "1e999999"):
            with self.assertRaises(ValidationError):
                shifts.parse_decimal(bad, "x")

    def test_meter_page_shows_flag_and_saves_readings(self):
        self.client.force_login(self.cashier)
        t0 = timezone.now() - timedelta(hours=8)
        self.read("1000", t0)
        self.sale_at("10", t0 + timedelta(hours=1))
        self.assertEqual(self.client.post(reverse("meters"), {f"pump_{self.pump.pk}": "1100"}).status_code, 302)
        page = self.client.get(reverse("meters"))
        self.assertContains(page, "outside the tolerance")
        self.assertEqual(self.client.post(reverse("meters"), {}).status_code, 200)  # nothing entered: an error, not a crash

    def test_flagged_meter_shows_in_ai_alerts(self):
        from insights import analytics
        t0 = timezone.now() - timedelta(hours=8)
        self.read("1000", t0)
        self.read("1100", t0 + timedelta(hours=8))
        self.assertTrue(any("meter and sales differ" in i.title for i in analytics.insights()))


class ReceiptTests(Base):
    def make_sale(self):
        return services.create_sale(product=self.petrol, quantity=D("10"), pump=self.pump, payment_method=PaymentMethod.CASH, cashier=self.cashier,
                                    discount=D("50"), discount_reason="Promo")

    def test_text_receipt_has_the_essentials_and_fits_the_paper(self):
        self.petrol.vat_rate = D("15")
        self.petrol.save()
        sale = self.make_sale()
        sale.station.bin_number = "BIN-123"
        text = receipt.render_text(sale, width=42)
        for expected in (sale.invoice_no, "Petrol", "10 L x 100.00", "Discount", "-50.00", "VAT 15%", "TOTAL", "Tk 950.00", "Cash"):
            self.assertIn(expected, text)
        self.assertTrue(all(len(line) <= 42 for line in text.splitlines()), text)

    def test_text_is_plain_ascii(self):
        sale = self.make_sale()
        sale.customer = Customer.objects.create(name="Rahim অমিত ৳")
        sale.station.name = "T-Islam ৳ Fuel"
        out = receipt.render_text(sale)
        self.assertTrue(out.isascii())
        self.assertIn("T-Islam Tk  Fuel", out)

    def test_escpos_commands(self):
        data = receipt.escpos_bytes(self.make_sale())
        self.assertTrue(data.startswith(b"\x1b@"))       # initialise
        self.assertTrue(data.endswith(b"\x1dVB\x00"))     # cut
        self.assertIn(b"TOTAL", data)
        self.assertIn(b"\x1bE\x01", data)                 # bold on somewhere

    def test_sends_bytes_to_a_network_printer(self):
        got = []
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)

        def accept():
            conn, _ = server.accept()
            with conn:
                chunks = []
                while True:
                    part = conn.recv(4096)
                    if not part:
                        break
                    chunks.append(part)
                got.append(b"".join(chunks))
        t = threading.Thread(target=accept)
        t.start()
        sale = self.make_sale()
        receipt.send_to_printer(receipt.escpos_bytes(sale), host="127.0.0.1", port=server.getsockname()[1])
        t.join(5)
        server.close()
        self.assertTrue(got and sale.invoice_no.encode() in got[0])

    def test_printer_errors_are_clean(self):
        with self.assertRaises(ValidationError):
            receipt.send_to_printer(b"x", host="")
        with self.assertRaises(ValidationError):
            receipt.send_to_printer(b"x", host="127.0.0.1", port=1, timeout=1)  # nothing listens on port 1

    def test_views(self):
        sale = self.make_sale()
        self.client.force_login(self.cashier)
        r = self.client.get(reverse("sale_receipt", args=[sale.pk]), {"print": "1"})
        self.assertContains(r, sale.invoice_no)
        self.assertContains(r, "window.print()")
        r = self.client.get(reverse("sale_receipt_escpos", args=[sale.pk]))
        self.assertEqual(r["Content-Type"], "application/octet-stream")
        self.assertTrue(r.content.startswith(b"\x1b@"))
        r = self.client.post(reverse("sale_print", args=[sale.pk]), follow=True)  # no printer configured
        self.assertContains(r, "No receipt printer")
        self.assertEqual(self.client.get(reverse("sale_print", args=[sale.pk])).status_code, 405)
