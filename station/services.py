"""All stock and money movements live here, each inside one transaction.

Views and forms call these functions instead of touching tank levels or customer
balances directly, so the rules (no negative stock, credit limits, void restores
everything) are enforced in exactly one place.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (ZERO, Customer, CustomerPayment, PaymentMethod, PriceChange, Product,
                     Pump, Purchase, Sale, StockAdjustment, Tank, money)


def _lock(model, obj):
    return model.objects.select_for_update().get(pk=obj.pk)


@transaction.atomic
def create_sale(*, product, quantity, payment_method, cashier, pump=None, customer=None,
                vehicle_no="", cylinder_exchange=False):
    quantity = Decimal(quantity)
    if quantity <= 0:
        raise ValidationError("Quantity must be greater than zero.")
    product = _lock(Product, product)
    if not product.is_active:
        raise ValidationError(f"{product} is not on sale.")

    tank = None
    if product.is_fuel:
        if pump is None:
            raise ValidationError("Choose the pump that dispensed the fuel.")
        pump = Pump.objects.select_related("tank").get(pk=pump.pk)
        if not pump.is_active:
            raise ValidationError(f"{pump.name} is out of service.")
        if pump.tank.product_id != product.pk:
            raise ValidationError(f"{pump.name} dispenses {pump.product}, not {product}.")
        tank = _lock(Tank, pump.tank)
        if tank.level < quantity:
            raise ValidationError(f"Only {tank.level.normalize():f} L left in {tank.name}.")
        tank.level -= quantity
        tank.save(update_fields=["level"])
        cylinder_exchange = False
    else:
        pump = None
        if quantity != quantity.to_integral_value():
            raise ValidationError("Cylinders must be sold in whole numbers.")
        if product.stock < quantity:
            raise ValidationError(f"Only {product.stock.normalize():f} full cylinders in stock.")
        product.stock -= quantity
        if cylinder_exchange:
            product.empty_stock += quantity
        product.save(update_fields=["stock", "empty_stock"])

    total = money(quantity * product.price)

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

    return Sale.objects.create(
        product=product, pump=pump, tank=tank, quantity=quantity, unit_price=product.price,
        total=total, payment_method=payment_method, customer=customer, vehicle_no=vehicle_no.strip().upper(),
        cylinder_exchange=cylinder_exchange, cashier=cashier,
    )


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
    return CustomerPayment.objects.create(customer=customer, amount=amount, method=method, note=note, received_by=user)


@transaction.atomic
def set_price(product, new_price, user):
    """Update a price and keep an audit trail."""
    product = _lock(Product, product)
    if product.price != new_price:
        PriceChange.objects.create(product=product, old_price=product.price, new_price=new_price, changed_by=user)
        product.price = new_price
        product.save(update_fields=["price"])
    return product
