"""Shifts (cash count and handover) and pump meter reconciliation.

Meter reconciliation compares what a pump's litre counter says it dispensed between two readings with what the
system recorded as sold through that pump in the same window. A difference bigger than the tolerance is flagged:
- counter higher than sales  -> fuel left the pump without a sale being recorded (unrecorded sale, theft, pump testing)
- counter lower than sales   -> more was recorded than dispensed (wrong pump chosen, double entry, meter fault)
"""
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from .models import ZERO, CustomerPayment, MeterReading, PaymentMethod, Pump, Sale, Shift


MAX_AMOUNT = Decimal("1e11")  # the database columns hold 14 digits with 2 decimals


# ------------------------------------------------------------------ meter readings
def parse_decimal(text, label="value"):
    try:
        value = Decimal(str(text).strip().replace(",", ""))
    except (InvalidOperation, AttributeError):
        raise ValidationError(f"{label}: '{text}' is not a number.")
    if not value.is_finite():
        raise ValidationError(f"{label}: '{text}' is not a number.")
    if abs(value) >= MAX_AMOUNT:
        raise ValidationError(f"{label}: '{text}' is too large.")
    return value.quantize(Decimal("0.01"))


@transaction.atomic
def record_readings(*, readings, user, shift=None, taken_at=None):
    """`readings` is a list of {"pump": Pump, "reading": Decimal, "is_reset": bool, "note": str}. All or nothing."""
    taken_at = taken_at or timezone.now()
    created = []
    errors = []
    for item in readings:
        pump, value = item["pump"], Decimal(item["reading"])
        if value < 0:
            errors.append(f"{pump.name}: the reading cannot be negative.")
            continue
        last = MeterReading.objects.filter(pump=pump).order_by("-taken_at", "-id").first()
        if last and value < last.reading and not item.get("is_reset"):
            errors.append(f"{pump.name}: {value:f} is lower than the last reading ({last.reading:f}). "
                          "If the meter was replaced or reset, tick that box.")
            continue
        created.append(MeterReading(pump=pump, reading=value, taken_at=taken_at, shift=shift, is_reset=bool(item.get("is_reset")),
                                    note=item.get("note", "")[:120], recorded_by=user))
    if errors:
        raise ValidationError(errors)
    for r in created:
        r.save()
    return created


def reconcile(pump=None, limit=None):
    """Consecutive-reading intervals with meter litres, recorded sales and the difference. Newest first."""
    pumps = [pump] if pump else list(Pump.objects.all())
    rows = []
    for p in pumps:
        readings = list(MeterReading.objects.filter(pump=p).order_by("taken_at", "id"))
        for a, b in zip(readings, readings[1:]):
            if b.is_reset:
                continue  # the counter restarted: nothing to compare across it
            dispensed = b.reading - a.reading
            sold = (Sale.objects.filter(pump=p, is_void=False, created_at__gt=a.taken_at, created_at__lte=b.taken_at)
                    .aggregate(q=Sum("quantity"))["q"] or ZERO)
            variance = dispensed - sold
            tolerance = max(settings.METER_TOLERANCE_LITRES, dispensed * settings.METER_TOLERANCE_PERCENT / 100)
            rows.append({"pump": p, "start": a, "end": b, "dispensed": dispensed, "sold": sold, "variance": variance,
                         "tolerance": tolerance, "flagged": abs(variance) > tolerance,
                         "percent": (variance / dispensed * 100) if dispensed else ZERO})
    rows.sort(key=lambda r: r["end"].taken_at, reverse=True)
    return rows[:limit] if limit else rows


def last_readings():
    """{pump_id: MeterReading} - the latest reading of each pump, to prefill forms."""
    out = {}
    for r in MeterReading.objects.order_by("taken_at", "id"):
        out[r.pump_id] = r
    return out


# ------------------------------------------------------------------ shifts
def current_shift():
    return Shift.objects.filter(closed_at__isnull=True).select_related("opened_by").first()


def suggested_opening_cash():
    """What the last closed shift handed over: counted cash minus the cash removed."""
    last = Shift.objects.filter(closed_at__isnull=False).order_by("-closed_at").first()
    return (last.counted_cash - last.cash_drop) if last and last.counted_cash is not None else ZERO


def summary(shift):
    """Totals for one shift. Expected cash = opening float + cash sales + cash received from customers."""
    sales = Sale.objects.filter(shift=shift, is_void=False)
    by_method = {r["payment_method"]: r["t"] for r in sales.values("payment_method").annotate(t=Sum("total"))}
    payments = CustomerPayment.objects.filter(shift=shift)
    cash_payments = payments.filter(method=PaymentMethod.CASH).aggregate(t=Sum("amount"))["t"] or ZERO
    other_payments = (payments.exclude(method=PaymentMethod.CASH).aggregate(t=Sum("amount"))["t"] or ZERO)
    cash_sales = by_method.get(PaymentMethod.CASH, ZERO)
    totals = sales.aggregate(total=Sum("total"), discount=Sum("discount"), vat=Sum("vat_amount"))
    return {
        "count": sales.count(), "total": totals["total"] or ZERO, "discount": totals["discount"] or ZERO,
        "vat": totals["vat"] or ZERO, "voided": Sale.objects.filter(shift=shift, is_void=True).count(),
        "by_method": by_method, "cash_sales": cash_sales, "cash_payments": cash_payments, "other_payments": other_payments,
        "by_product": list(sales.values("product__name", "product__unit").annotate(qty=Sum("quantity"), amount=Sum("total")).order_by("-amount")),
        "expected_cash": shift.opening_cash + cash_sales + cash_payments,
    }


@transaction.atomic
def open_shift(*, user, opening_cash, readings=None, note=""):
    if current_shift() is not None:
        raise ValidationError("A shift is already open. Close it (or hand over) first.")
    if Decimal(opening_cash) < 0:
        raise ValidationError("The opening cash cannot be negative.")
    try:
        with transaction.atomic():
            shift = Shift.objects.create(opened_by=user, opening_cash=opening_cash, note=note)
    except IntegrityError:
        raise ValidationError("A shift is already open. Close it (or hand over) first.")
    if readings:
        record_readings(readings=readings, user=user, shift=shift, taken_at=shift.opened_at)
    return shift


@transaction.atomic
def close_shift(shift, *, user, counted_cash, cash_drop=ZERO, note="", readings=None, hand_over_to=None):
    """Close a shift. With `hand_over_to` the next shift opens straight away, starting with the cash left in the till."""
    shift = Shift.objects.select_for_update().get(pk=shift.pk)
    if not shift.is_open:
        raise ValidationError("This shift is already closed.")
    counted_cash, cash_drop = Decimal(counted_cash), Decimal(cash_drop or 0)
    if counted_cash < 0 or cash_drop < 0:
        raise ValidationError("Cash amounts cannot be negative.")
    if cash_drop > counted_cash:
        raise ValidationError("You cannot remove more cash than was counted.")
    totals = summary(shift)
    now = timezone.now()
    shift.expected_cash, shift.counted_cash, shift.cash_drop = totals["expected_cash"], counted_cash, cash_drop
    shift.closed_by, shift.closed_at, shift.handed_over_to = user, now, hand_over_to
    shift.note = (note or shift.note)[:250]
    shift.save()
    if readings:
        record_readings(readings=readings, user=user, shift=shift, taken_at=now)
    next_shift = None
    if hand_over_to is not None:
        next_shift = open_shift(user=hand_over_to, opening_cash=counted_cash - cash_drop, note=f"Handed over by {user.get_username()}")
    return shift, next_shift
