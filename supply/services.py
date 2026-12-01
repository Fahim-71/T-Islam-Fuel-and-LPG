"""Ordering stock from fuel companies and paying for it through a bank account.

The bank side is a ledger inside this system: it records what the station paid and keeps the
account balance consistent. It does not talk to any bank. The reference number you type in is the
one the bank gave you (transfer id, cheque number, pay-order number).
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from station import services as station_services
from station.models import Supplier, money

from .models import BankAccount, BankTransaction, CompanyStock, FuelCompany, SupplyOrder


def find_suppliers(category, quantity):
    """Companies that can cover `quantity` of a category, cheapest first, then the ones that cannot."""
    quantity = Decimal(quantity)
    rows = []
    for s in CompanyStock.objects.select_related("company").filter(category=category, company__is_active=True):
        rows.append({"stock": s, "enough": s.available_qty >= quantity, "shortfall": max(Decimal(0), quantity - s.available_qty),
                     "total": money(quantity * s.unit_price)})
    rows.sort(key=lambda r: (not r["enough"], r["stock"].unit_price if r["enough"] else r["shortfall"]))
    return rows


def _post(account, kind, amount, user, reference="", note="", order=None):
    account = BankAccount.objects.select_for_update().get(pk=account.pk)
    amount = Decimal(amount)
    if amount <= 0:
        raise ValidationError("Amount must be greater than zero.")
    if kind in (BankTransaction.Kind.DEPOSIT, BankTransaction.Kind.REFUND):
        account.balance += amount
    else:
        if account.balance < amount:
            raise ValidationError(f"Insufficient balance: {account} holds {account.balance:.2f}.")
        account.balance -= amount
    account.save(update_fields=["balance"])
    return BankTransaction.objects.create(account=account, kind=kind, amount=amount, balance_after=account.balance,
                                          reference=reference, note=note, order=order, created_by=user)


@transaction.atomic
def post_transaction(*, account, kind, amount, user, reference="", note=""):
    if kind not in (BankTransaction.Kind.DEPOSIT, BankTransaction.Kind.WITHDRAWAL):
        raise ValidationError("Only deposits and withdrawals can be entered by hand.")
    return _post(account, kind, amount, user, reference, note)


@transaction.atomic
def place_order(*, company, product, quantity, bank_account, payment_method, user, tank=None,
                expected_delivery=None, note=""):
    quantity = Decimal(quantity)
    if quantity <= 0:
        raise ValidationError("Quantity must be greater than zero.")
    if not company.is_active:
        raise ValidationError(f"{company} is not an active supplier.")
    if (company.kind == FuelCompany.Kind.LPG) == product.is_fuel:
        raise ValidationError(f"{company} does not supply {product}.")
    if product.is_fuel:
        if tank is None or tank.product_id != product.pk:
            raise ValidationError("Choose a tank that holds this fuel.")
    else:
        tank = None
        if quantity != quantity.to_integral_value():
            raise ValidationError("Cylinders must be ordered in whole numbers.")
    try:
        stock = CompanyStock.objects.select_for_update().get(company=company, category=product.category)
    except CompanyStock.DoesNotExist:
        raise ValidationError(f"{company} has no {product.get_category_display()} listed.")
    if stock.available_qty < quantity:
        raise ValidationError(f"{company} can only supply {stock.available_qty.normalize():f} of {product} right now.")
    if not bank_account.is_active:
        raise ValidationError("That bank account is not active.")
    stock.available_qty -= quantity  # reserve it so two orders cannot take the same stock
    stock.save(update_fields=["available_qty", "updated_at"])
    return SupplyOrder.objects.create(
        company=company, product=product, tank=tank, quantity=quantity, unit_price=stock.unit_price,
        total=money(quantity * stock.unit_price), bank_account=bank_account, payment_method=payment_method,
        expected_delivery=expected_delivery, note=note, created_by=user)


@transaction.atomic
def pay_order(order, user, reference=""):
    order = SupplyOrder.objects.select_for_update().get(pk=order.pk)
    if order.status != SupplyOrder.Status.PLACED:
        raise ValidationError("Only an unpaid order can be paid.")
    txn = _post(order.bank_account, BankTransaction.Kind.ORDER_PAYMENT, order.total, user, reference=reference,
                note=f"{order.number} - {order.company}", order=order)
    order.status = SupplyOrder.Status.PAID
    order.paid_at = timezone.now()
    order.bank_reference = reference or f"TXN-{txn.pk:06d}"
    order.save(update_fields=["status", "paid_at", "bank_reference"])
    return order


@transaction.atomic
def deliver_order(order, user, reference=""):
    """Goods arrived: add them to the tank / cylinder stock and record the purchase."""
    # of=("self",): lock only the order row. `tank` is nullable, and PostgreSQL refuses FOR UPDATE on an outer join.
    order = SupplyOrder.objects.select_for_update(of=("self",)).select_related("company", "product", "tank").get(pk=order.pk)
    if order.status != SupplyOrder.Status.PAID:
        raise ValidationError("Pay the order before marking it delivered.")
    supplier, _ = Supplier.objects.get_or_create(name=order.company.name, defaults={"phone": order.company.phone})
    purchase = station_services.receive_purchase(
        supplier=supplier, product=order.product, tank=order.tank, quantity=order.quantity,
        unit_cost=order.unit_price, amount_paid=order.total, date=timezone.localdate(), user=user,
        reference=reference or order.number)
    order.status = SupplyOrder.Status.DELIVERED
    order.delivered_at = timezone.now()
    order.purchase = purchase
    order.save(update_fields=["status", "delivered_at", "purchase"])
    return order


@transaction.atomic
def cancel_order(order, user):
    order = SupplyOrder.objects.select_for_update().get(pk=order.pk)
    if order.status not in (SupplyOrder.Status.PLACED, SupplyOrder.Status.PAID):
        raise ValidationError("A delivered or cancelled order cannot be cancelled.")
    if order.status == SupplyOrder.Status.PAID:
        _post(order.bank_account, BankTransaction.Kind.REFUND, order.total, user,
              note=f"Refund for cancelled {order.number}", order=order)
    stock, _ = CompanyStock.objects.select_for_update().get_or_create(
        company=order.company, category=order.product.category, defaults={"unit_price": order.unit_price})
    stock.available_qty += order.quantity
    stock.save(update_fields=["available_qty", "updated_at"])
    order.status = SupplyOrder.Status.CANCELLED
    order.save(update_fields=["status"])
    return order
