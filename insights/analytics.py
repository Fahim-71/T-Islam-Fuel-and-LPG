"""Statistical insights computed from the station's own data. No external service, no randomness.

Method notes (kept simple on purpose so the numbers can be explained to a manager):
- Consumption rate = average daily quantity sold over the last 14 days that had at least one sale on the station.
- Sales forecast = for each upcoming weekday, the mean of the last 4 same-weekdays, scaled by recent trend.
- Anomaly = a day whose total is more than 2.5 standard deviations from the mean of the previous 30 days.
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from statistics import mean, pstdev

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.urls import reverse
from django.utils import timezone

from station.models import Customer, Product, Purchase, Sale, Tank
from supply import services as supply_services

ZERO = Decimal("0")
WINDOW_DAYS = 14


@dataclass
class Insight:
    severity: str  # "danger" | "warning" | "info" | "success"
    title: str
    detail: str
    url: str = ""


def _daily_totals(days, field="total", **filters):
    """{date: Decimal} of non-void sales for the last `days` days (today included)."""
    today = timezone.localdate()
    first = today - timedelta(days=days - 1)
    rows = (Sale.objects.filter(is_void=False, created_at__date__gte=first, **filters)
            .annotate(day=TruncDate("created_at")).values("day").annotate(v=Sum(field)))
    return {r["day"]: r["v"] or ZERO for r in rows}


def daily_rate(qs_filter):
    """Average quantity sold per day over the window, counting only days that had trading."""
    totals = _daily_totals(WINDOW_DAYS, field="quantity", **qs_filter)
    days_traded = len(_daily_totals(WINDOW_DAYS))
    if not days_traded:
        return ZERO
    return sum(totals.values(), ZERO) / days_traded


def stock_forecast():
    """One row per tank and LPG product: level, daily use, days left, and what to order."""
    rows = []
    for tank in Tank.objects.select_related("product"):
        rate = daily_rate({"tank": tank})
        rows.append(_forecast_row(tank.name, tank.product, tank.level, rate, tank.capacity, tank.reorder_level, tank=tank))
    for p in Product.objects.filter(category=Product.Category.LPG, is_active=True):
        rate = daily_rate({"product": p})
        rows.append(_forecast_row(p.name, p, p.stock, rate, None, p.reorder_level))
    return rows


def _forecast_row(name, product, level, rate, capacity, reorder_level, tank=None):
    days_left = (level / rate) if rate > 0 else None
    # Order enough for ~10 days of selling (or fill to 90% of the tank), whichever is smaller.
    if capacity:
        target = capacity * Decimal("0.9")
        suggested = max(ZERO, min(target - level, rate * 10 if rate else target - level))
    else:
        suggested = max(ZERO, (rate * 10 - level)) if rate else ZERO
    suggested = suggested.quantize(Decimal("1"))
    best = None
    if suggested > 0:
        options = [r for r in supply_services.find_suppliers(product.category, suggested) if r["enough"]]
        best = options[0] if options else None
    state = "ok"
    if days_left is not None and days_left <= 2 or level <= reorder_level:
        state = "danger"
    elif days_left is not None and days_left <= 5:
        state = "warning"
    return {"name": name, "product": product, "level": level, "rate": rate, "days_left": days_left, "state": state,
            "suggested": suggested, "best": best, "unit": product.unit, "tank": tank}


def sales_forecast(days=7):
    """Predicted revenue for the next `days` days."""
    today = timezone.localdate()
    history = _daily_totals(35)
    if len(history) < 7:
        return []
    out = []
    recent = [v for d, v in history.items() if d > today - timedelta(days=7)]
    older = [v for d, v in history.items() if today - timedelta(days=14) < d <= today - timedelta(days=7)]
    trend = (mean(recent) / mean(older)) if recent and older and mean(older) else Decimal(1)
    trend = max(Decimal("0.8"), min(Decimal("1.2"), Decimal(trend)))  # do not extrapolate wildly
    for i in range(1, days + 1):
        day = today + timedelta(days=i)
        same = [history.get(day - timedelta(days=7 * k)) for k in range(1, 5)]
        same = [v for v in same if v is not None]
        base = mean(same) if same else mean(history.values())
        out.append((day, (Decimal(base) * trend).quantize(Decimal("1"))))
    return out


def insights():
    today = timezone.localdate()
    items = []

    for row in stock_forecast():
        if row["state"] == "ok":
            continue
        left = f"about {row['days_left']:.1f} days of sales" if row["days_left"] is not None else "below its alert level"
        detail = f"{row['level']:.0f} {row['unit']} left, {left}."
        if row["suggested"] > 0 and row["best"]:
            s = row["best"]["stock"]
            detail += f" Order about {row['suggested']:.0f}: {s.company.name} has it at {s.unit_price:.2f} each."
            url = f"{reverse('order_create')}?company={s.company_id}&quantity={row['suggested']}"
        elif row["suggested"] > 0:
            detail += f" Order about {row['suggested']:.0f}, but no listed company has enough - check availability."
            url = reverse("availability")
        else:
            url = reverse("stock")
        items.append(Insight(row["state"], f"{row['name']} is running low", detail, url))

    totals = _daily_totals(31)
    if today in totals and len(totals) > 8:
        history = [v for d, v in totals.items() if d < today]
        if len(history) >= 7:
            m, sd = mean(map(float, history)), pstdev(map(float, history))
            z = (float(totals[today]) - m) / sd if sd else 0
            if abs(z) >= 2.5:
                word = "higher" if z > 0 else "lower"
                items.append(Insight("warning", f"Today's sales are unusually {word}",
                                     f"{totals[today]:.0f} so far against a usual {m:.0f} (a {abs(z):.1f} standard-deviation difference). "
                                     "Check for a missed entry, a price error or a large one-off sale.", reverse("sales_report", args=["day"])))

    voids = (Sale.objects.filter(is_void=True, voided_at__date__gte=today - timedelta(days=7))
             .values("voided_by__username").annotate(n=Count("id")).filter(n__gte=3))
    for v in voids:
        items.append(Insight("warning", "Several voided sales", f"{v['voided_by__username'] or 'Someone'} voided {v['n']} sales in 7 days. Worth a look.", reverse("sale_list")))

    for c in Customer.objects.filter(is_active=True, credit_limit__gt=0):
        if c.balance >= c.credit_limit * Decimal("0.8"):
            items.append(Insight("warning", f"{c.name} is near the credit limit",
                                 f"Owes {c.balance:.0f} of {c.credit_limit:.0f}. Ask for a payment before the next credit sale.",
                                 reverse("customer_detail", args=[c.pk])))

    from station import shifts  # local import: station.shifts needs the models loaded first

    recent = today - timedelta(days=7)
    for r in shifts.reconcile(limit=60):
        if r["flagged"] and timezone.localtime(r["end"].taken_at).date() >= recent:
            more = r["variance"] > 0
            items.append(Insight(
                "warning", f"{r['pump'].name}: meter and sales differ by {abs(r['variance']):.1f} L",
                (f"Between {timezone.localtime(r['start'].taken_at):%d %b %H:%M} and {timezone.localtime(r['end'].taken_at):%d %b %H:%M} the meter "
                 f"shows {r['dispensed']:.1f} L but {r['sold']:.1f} L was recorded as sold. "
                 + ("Fuel left the dispenser without a recorded sale: check for unrecorded sales or dispenser testing." if more
                    else "More was recorded than the dispenser delivered: check for a wrong dispenser choice or a double entry.")),
                reverse("meters")))

    latest_cost = _latest_cost()
    for p in Product.objects.filter(is_active=True):
        cost = latest_cost.get(p.pk)
        if cost and p.price <= cost:
            items.append(Insight("danger", f"{p.name} is priced at or below cost",
                                 f"Selling at {p.price:.2f} but the last purchase cost {cost:.2f}.", reverse("product_list")))
        elif cost and (p.price - cost) / p.price < Decimal("0.02"):
            items.append(Insight("info", f"{p.name} has a thin margin",
                                 f"Margin is {(p.price - cost) / p.price * 100:.1f}% over the last purchase cost.", reverse("product_list")))

    order = {"danger": 0, "warning": 1, "info": 2, "success": 3}
    items.sort(key=lambda i: order[i.severity])
    if not items:
        items.append(Insight("success", "All clear", "No stock, sales, credit or margin problems detected right now."))
    return items


def _latest_cost():
    """{product_id: unit cost of its most recent purchase}."""
    out = {}
    for p in Purchase.objects.order_by("date", "id"):
        out[p.product_id] = p.unit_cost
    return out
