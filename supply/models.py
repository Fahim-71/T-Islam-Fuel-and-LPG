from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from station.models import Product, Tank
from station.tenancy import StationOwned

ZERO = Decimal("0")
POSITIVE = [MinValueValidator(Decimal("0.01"))]
User = settings.AUTH_USER_MODEL


class Bank(models.Model):
    name = models.CharField(max_length=80, unique=True)
    short_name = models.CharField(max_length=20, blank=True)
    is_islamic = models.BooleanField("Islamic (Shariah) bank", default=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class BankAccount(StationOwned):
    """The station's own account at a bank. The balance is kept by the ledger below."""

    bank = models.ForeignKey(Bank, on_delete=models.PROTECT, related_name="accounts")
    account_name = models.CharField(max_length=120)
    account_number = models.CharField(max_length=30)
    branch = models.CharField(max_length=80, blank=True)
    balance = models.DecimalField(max_digits=16, decimal_places=2, default=ZERO, editable=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["bank__name", "account_number"]
        constraints = [models.UniqueConstraint(fields=["bank", "account_number"], name="uniq_bank_account")]

    def __str__(self):
        return f"{self.bank.short_name or self.bank.name} - {self.account_number}"


class BankTransaction(StationOwned):
    station_from = "account"

    class Kind(models.TextChoices):
        DEPOSIT = "deposit", "Deposit"
        WITHDRAWAL = "withdrawal", "Withdrawal"
        ORDER_PAYMENT = "order_payment", "Order payment"
        REFUND = "refund", "Refund"

    account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name="transactions")
    kind = models.CharField(max_length=15, choices=Kind.choices)
    amount = models.DecimalField(max_digits=16, decimal_places=2, validators=POSITIVE)
    balance_after = models.DecimalField(max_digits=16, decimal_places=2)
    reference = models.CharField(max_length=60, blank=True)
    note = models.CharField(max_length=200, blank=True)
    order = models.ForeignKey("SupplyOrder", null=True, blank=True, on_delete=models.PROTECT, related_name="transactions")
    created_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]

    @property
    def is_credit(self):
        return self.kind in (self.Kind.DEPOSIT, self.Kind.REFUND)


class FuelCompany(models.Model):
    class Kind(models.TextChoices):
        FUEL = "fuel", "Petroleum (petrol / octane / diesel)"
        LPG = "lpg", "LPG"

    name = models.CharField(max_length=120, unique=True)
    kind = models.CharField(max_length=5, choices=Kind.choices)
    depot = models.CharField("Depot / location", max_length=120, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["kind", "name"]
        verbose_name_plural = "fuel companies"

    def __str__(self):
        return self.name


class CompanyStock(models.Model):
    """What a company says it can deliver right now, per product category.

    This is maintained by hand (from the company's depot confirmation, phone call or portal).
    It is not a live feed from the companies.
    """

    company = models.ForeignKey(FuelCompany, on_delete=models.CASCADE, related_name="stocks")
    category = models.CharField(max_length=10, choices=Product.Category.choices)
    available_qty = models.DecimalField("Available (litres / cylinders)", max_digits=14, decimal_places=2, default=ZERO,
                                        validators=[MinValueValidator(ZERO)])
    unit_price = models.DecimalField("Price to us per unit", max_digits=10, decimal_places=2, validators=POSITIVE)
    note = models.CharField(max_length=200, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["company__name", "category"]
        constraints = [models.UniqueConstraint(fields=["company", "category"], name="uniq_company_category")]

    def __str__(self):
        return f"{self.company} / {self.get_category_display()}"

    @property
    def is_stale(self):
        return timezone.now() - self.updated_at > timedelta(days=2)


class SupplyOrder(StationOwned):
    station_from = "bank_account"

    class Status(models.TextChoices):
        PLACED = "placed", "Placed - awaiting payment"
        PAID = "paid", "Paid - awaiting delivery"
        DELIVERED = "delivered", "Delivered"
        CANCELLED = "cancelled", "Cancelled"

    class Method(models.TextChoices):
        TRANSFER = "transfer", "Bank transfer (BEFTN / RTGS)"
        ONLINE = "online", "Online banking"
        CHEQUE = "cheque", "Cheque"
        PAY_ORDER = "pay_order", "Pay order / demand draft"

    number = models.CharField(max_length=20, unique=True, null=True, editable=False)
    company = models.ForeignKey(FuelCompany, on_delete=models.PROTECT, related_name="orders")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="supply_orders")
    tank = models.ForeignKey(Tank, null=True, blank=True, on_delete=models.PROTECT, related_name="supply_orders",
                             help_text="Tank to unload into (fuel only).")
    quantity = models.DecimalField(max_digits=14, decimal_places=2, validators=POSITIVE)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    total = models.DecimalField(max_digits=16, decimal_places=2)
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name="orders")
    payment_method = models.CharField(max_length=10, choices=Method.choices, default=Method.TRANSFER)
    bank_reference = models.CharField("Bank transaction / cheque no.", max_length=60, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PLACED)
    expected_delivery = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    paid_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    purchase = models.OneToOneField("station.Purchase", null=True, blank=True, on_delete=models.PROTECT, related_name="supply_order")

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.number or f"Order #{self.pk}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.number:
            self.number = f"PO-{self.created_at:%y%m%d}-{self.pk:04d}"
            type(self).all_stations.filter(pk=self.pk).update(number=self.number)
