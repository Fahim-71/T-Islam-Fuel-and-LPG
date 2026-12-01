"""All stock and money movements live here, each inside one transaction.

Views and forms call these functions instead of touching tank levels or customer
balances directly, so the rules (no negative stock, credit limits, void restores
everything) are enforced in exactly one place.
"""
import logging
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (ZERO, Customer, CustomerPayment, PaymentMethod, PriceChange, Product,
                     Pump, Purchase, Sale, Shift, StockAdjustment, Tank, money)

logger = logging.getLogger(__name__)


def _lock(model, obj):
    return model.objects.select_for_update().get(pk=obj.pk)


def _same_station(product, *others):
    """Refuse to mix records from different stations (the caller should never be able to, but the money is at stake)."""
    for obj in others:
        if obj is not None and obj.station_id != product.station_id:
            raise ValidationError(f"{obj} belongs to a different station.")


def _open_shift():
    return Shift.objects.filter(closed_at__isnull=True).first()


def price_breakdown(subtotal, discount, vat_rate):
    """Split a sale into (net, vat, total). With PRICES_INCLUDE_VAT the shelf price already contains VAT."""
    net = subtotal - discount
    rate = Decimal(vat_rate)
    if settings.PRICES_INCLUDE_VAT:
        return net, money(net * rate / (100 + rate)), net
    vat = money(net * rate / 100)
    return net, vat, net + vat


@transaction.atomic
def create_sale(*, product, quantity, payment_method, cashier, pump=None, customer=None,
                vehicle_no="", cylinder_exchange=False, discount=ZERO, discount_reason="", max_discount_percent=None):
    """Record a sale. `max_discount_percent=None` means no cap (a manager); a cashier is capped."""
    quantity = Decimal(quantity)
    if quantity <= 0:
        raise ValidationError("Quantity must be greater than zero.")
    product = _lock(Product, product)
    if not product.is_active:
        raise ValidationError(f"{product} is not on sale.")
    _same_station(product, pump, customer)
    shift = _open_shift()
    if shift is None and settings.REQUIRE_OPEN_SHIFT:
        raise ValidationError("Open a shift before making sales.")

    subtotal = money(quantity * product.price)
    discount = money(Decimal(discount or 0))
    if discount < 0:
        raise ValidationError("The discount cannot be negative.")
    if discount > subtotal:
        raise ValidationError("The discount cannot be more than the sale amount.")
    if discount > 0:
        if not (discount_reason or "").strip():
            raise ValidationError("Give a reason for the discount.")
        if max_discount_percent is not None:
            allowed = money(subtotal * Decimal(max_discount_percent) / 100)
            if discount > allowed:
                raise ValidationError(f"You can give at most {max_discount_percent}% off this sale ({allowed:.2f}). Ask a manager for more.")
    _, vat_amount, total = price_breakdown(subtotal, discount, product.vat_rate)

    tank = None
    low_alert = None
    if product.is_fuel:
        if pump is None:
            raise ValidationError("Choose the dispenser that dispensed the fuel.")
        pump = Pump.objects.select_related("tank").get(pk=pump.pk)
        if not pump.is_active:
            raise ValidationError(f"{pump.name} is out of service.")
        if pump.tank.product_id != product.pk:
            raise ValidationError(f"{pump.name} dispenses {pump.product}, not {product}.")
        tank = _lock(Tank, pump.tank)
        if tank.level < quantity:
            raise ValidationError(f"Only {tank.level.normalize():f} L left in {tank.name}.")
        was_low = tank.is_low
        tank.level -= quantity
        tank.save(update_fields=["level"])
        if tank.is_low and not was_low:
            low_alert = ("tank", tank.pk)
        cylinder_exchange = False
    else:
        pump = None
        if quantity != quantity.to_integral_value():
            raise ValidationError("Cylinders must be sold in whole numbers.")
        if product.stock < quantity:
            raise ValidationError(f"Only {product.stock.normalize():f} full cylinders in stock.")
        was_low = product.is_low
        product.stock -= quantity
        if cylinder_exchange:
            product.empty_stock += quantity
        product.save(update_fields=["stock", "empty_stock"])
        if product.is_low and not was_low:
            low_alert = ("product", product.pk)

    if payment_method == PaymentMethod.CREDIT:
        if customer is None:
            raise ValidationError("Pick a customer for a credit sale.")
        customer = _lock(Customer, customer)
        if not customer.is_active:
            raise ValidationError(f"{customer.name} is inactive.")
        if customer.balance + total > customer.credit_limit:
            raise ValidationError(
                f"Credit limit exceeded: {customer.name} may still borrow {customer.credit_available:.2f}.")
        customer.balance += total
        customer.save(update_fields=["balance"])
    elif customer is not None:
        customer = Customer.objects.get(pk=customer.pk)  # just link, no balance change

    sale = Sale.objects.create(
        product=product, pump=pump, tank=tank, shift=shift, quantity=quantity, unit_price=product.price,
        subtotal=subtotal, discount=discount, discount_reason=(discount_reason or "").strip(),
        vat_rate=product.vat_rate, vat_amount=vat_amount, total=total, payment_method=payment_method,
        customer=customer, vehicle_no=vehicle_no.strip().upper(), cylinder_exchange=cylinder_exchange, cashier=cashier,
    )
    _after_commit("sale_created", sale.pk, low_alert)
    return sale


def _after_commit(event, *args):
    """Run an SMS notification once the transaction has been saved. A failure here must never undo or block a sale."""
    def run():
        try:
            from notify import events
            getattr(events, event)(*args)
        except Exception:  # noqa: BLE001 - notifications are best-effort
            logger.exception("Notification %s failed", event)
    transaction.on_commit(run)


@transaction.atomic
def void_sale(sale, user):
    """Cancel a sale: put stock back and take the amount off the customer's account."""
    sale = Sale.objects.select_for_update().get(pk=sale.pk)
    if sale.is_void:
        raise ValidationError("This sale is already void.")
    if sale.tank_id:
        tank = _lock(Tank, sale.tank)
        tank.level += sale.quantity
        tank.save(update_fields=["level"])
    else:
        product = _lock(Product, sale.product)
        product.stock += sale.quantity
        if sale.cylinder_exchange:
            product.empty_stock = max(ZERO, product.empty_stock - sale.quantity)
        product.save(update_fields=["stock", "empty_stock"])
    if sale.payment_method == PaymentMethod.CREDIT and sale.customer_id:
        customer = _lock(Customer, sale.customer)
        customer.balance -= sale.total
        customer.save(update_fields=["balance"])
    sale.is_void = True
    sale.voided_at = timezone.now()
    sale.voided_by = user
    sale.save(update_fields=["is_void", "voided_at", "voided_by"])
    return sale


@transaction.atomic
def receive_purchase(*, supplier, product, quantity, unit_cost, amount_paid, date, user, tank=None, reference=""):
    quantity = Decimal(quantity)
    product = _lock(Product, product)
    if product.is_fuel:
        if tank is None:
            raise ValidationError("Choose the tank that received the fuel.")
        tank = _lock(Tank, tank)
        if tank.product_id != product.pk:
            raise ValidationError(f"{tank.name} holds {tank.product}, not {product}.")
        if tank.level + quantity > tank.capacity:
            room = tank.capacity - tank.level
            raise ValidationError(f"{tank.name} only has room for {room.normalize():f} L.")
        tank.level += quantity
        tank.save(update_fields=["level"])
    else:
        if quantity != quantity.to_integral_value():
            raise ValidationError("Cylinders must be received in whole numbers.")
        tank = None
        product.stock += quantity
        product.save(update_fields=["stock"])
    total = money(quantity * Decimal(unit_cost))
    if amount_paid > total:
        raise ValidationError("Amount paid cannot exceed the purchase total.")
    return Purchase.objects.create(
        date=date, supplier=supplier, product=product, tank=tank, quantity=quantity,
        unit_cost=unit_cost, total=total, amount_paid=amount_paid, reference=reference, received_by=user)


@transaction.atomic
def adjust_stock(*, product, quantity, reason, user, tank=None):
    quantity = Decimal(quantity)
    if quantity == 0:
        raise ValidationError("The change cannot be zero.")
    product = _lock(Product, product)
    if product.is_fuel:
        if tank is None:
            raise ValidationError("Choose the tank to adjust.")
        tank = _lock(Tank, tank)
        if tank.product_id != product.pk:
            raise ValidationError(f"{tank.name} holds {tank.product}, not {product}.")
        new_level = tank.level + quantity
        if new_level < 0 or new_level > tank.capacity:
            raise ValidationError(f"Level must stay between 0 and {tank.capacity.normalize():f} L.")
        tank.level = new_level
        tank.save(update_fields=["level"])
    else:
        tank = None
        if product.stock + quantity < 0:
            raise ValidationError("Stock cannot go below zero.")
        product.stock += quantity
        product.save(update_fields=["stock"])
    return StockAdjustment.objects.create(product=product, tank=tank, quantity=quantity, reason=reason, created_by=user)


@transaction.atomic
def record_payment(*, customer, amount, method, user, note=""):
    amount = Decimal(amount)
    customer = _lock(Customer, customer)
    if amount <= 0:
        raise ValidationError("Amount must be greater than zero.")
    if amount > customer.balance:
        raise ValidationError(f"{customer.name} only owes {customer.balance:.2f}.")
    customer.balance -= amount
    customer.save(update_fields=["balance"])
    payment = CustomerPayment.objects.create(customer=customer, amount=amount, method=method, note=note,
                                             received_by=user, shift=_open_shift())
    _after_commit("payment_received", payment.pk)
    return payment


@transaction.atomic
def set_price(product, new_price, user):
    """Update a price and keep an audit trail."""
    product = _lock(Product, product)
    if product.price != new_price:
        PriceChange.objects.create(product=product, old_price=product.price, new_price=new_price, changed_by=user)
        product.price = new_price
        product.save(update_fields=["price"])
    return product
