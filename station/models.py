from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

ZERO = Decimal("0")
CENT = Decimal("0.01")
POSITIVE = [MinValueValidator(CENT)]
NON_NEGATIVE = [MinValueValidator(ZERO)]

User = settings.AUTH_USER_MODEL


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


class Product(models.Model):
    """A sellable item: a liquid fuel (stored in tanks) or an LPG cylinder size (counted)."""

    class Category(models.TextChoices):
        PETROL = "petrol", "Petrol"
        OCTANE = "octane", "Octane"
        DIESEL = "diesel", "Diesel"
        LPG = "lpg", "LPG cylinder"

    name = models.CharField(max_length=60, unique=True)
    category = models.CharField(max_length=10, choices=Category.choices)
    unit = models.CharField(max_length=10, editable=False)
    price = models.DecimalField("Selling price per unit", max_digits=10, decimal_places=2, validators=POSITIVE)
    # LPG only: cylinders counted on the shelf.
    stock = models.DecimalField("Full cylinders in stock", max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)
    empty_stock = models.DecimalField("Empty cylinders on hand", max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)
    reorder_level = models.DecimalField("Low-stock alert at", max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE,
                                        help_text="LPG only. Fuel alerts are set per tank.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["category", "name"]

    def __str__(self):
        return self.name

    @property
    def is_fuel(self):
        return self.category != self.Category.LPG

    def save(self, *args, **kwargs):
        self.unit = "L" if self.is_fuel else "cyl"
        super().save(*args, **kwargs)

    def clean(self):
        if self.is_fuel and (self.stock or self.empty_stock):
            raise ValidationError("Fuel stock is held in tanks, not on the product.")

    @property
    def available(self):
        """Stock on hand: tank total for fuel, shelf count for LPG."""
        if self.is_fuel:
            return self.tanks.aggregate(t=models.Sum("level"))["t"] or ZERO
        return self.stock

    @property
    def is_low(self):
        return not self.is_fuel and self.stock <= self.reorder_level


class PriceChange(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="price_changes")
    old_price = models.DecimalField(max_digits=10, decimal_places=2)
    new_price = models.DecimalField(max_digits=10, decimal_places=2)
    changed_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    changed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-changed_at"]


class Tank(models.Model):
    name = models.CharField(max_length=40, unique=True)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="tanks",
                                limit_choices_to=~models.Q(category="lpg"))
    capacity = models.DecimalField("Capacity (L)", max_digits=12, decimal_places=2, validators=POSITIVE)
    level = models.DecimalField("Current level (L)", max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)
    reorder_level = models.DecimalField("Low-level alert at (L)", max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)

    class Meta:
        ordering = ["product__name", "name"]

    def __str__(self):
        return f"{self.name} ({self.product})"

    def clean(self):
        if self.product_id and not self.product.is_fuel:
            raise ValidationError({"product": "A tank can only hold a liquid fuel."})
        if self.capacity is not None and self.level is not None and self.level > self.capacity:
            raise ValidationError({"level": "Level cannot exceed the tank capacity."})

    @property
    def percent(self):
        return int(min(100, self.level / self.capacity * 100)) if self.capacity else 0

    @property
    def is_low(self):
        return self.level <= self.reorder_level


class Pump(models.Model):
    """A dispenser nozzle, fed by one tank."""

    name = models.CharField(max_length=40, unique=True)
    tank = models.ForeignKey(Tank, on_delete=models.PROTECT, related_name="pumps")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} - {self.tank.product}"

    @property
    def product(self):
        return self.tank.product


class Customer(models.Model):
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, blank=True)
    address = models.CharField(max_length=200, blank=True)
    credit_limit = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE,
                                       help_text="0 means no credit allowed.")
    balance = models.DecimalField("Amount owed", max_digits=12, decimal_places=2, default=ZERO, editable=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.phone})" if self.phone else self.name

    @property
    def credit_available(self):
        return max(ZERO, self.credit_limit - self.balance)


class Supplier(models.Model):
    name = models.CharField(max_length=120, unique=True)
    phone = models.CharField(max_length=20, blank=True)
    address = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PaymentMethod(models.TextChoices):
    CASH = "cash", "Cash"
    CARD = "card", "Card"
    MOBILE = "mobile", "Mobile banking"
    CREDIT = "credit", "Credit (pay later)"


class Sale(models.Model):
    invoice_no = models.CharField(max_length=20, unique=True, null=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales")
    pump = models.ForeignKey(Pump, null=True, blank=True, on_delete=models.PROTECT, related_name="sales")
    tank = models.ForeignKey(Tank, null=True, blank=True, on_delete=models.PROTECT, related_name="sales")
    quantity = models.DecimalField(max_digits=12, decimal_places=2, validators=POSITIVE)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    total = models.DecimalField(max_digits=14, decimal_places=2)
    payment_method = models.CharField(max_length=10, choices=PaymentMethod.choices, default=PaymentMethod.CASH)
    customer = models.ForeignKey(Customer, null=True, blank=True, on_delete=models.PROTECT, related_name="sales")
    vehicle_no = models.CharField(max_length=30, blank=True)
    cylinder_exchange = models.BooleanField("Empty cylinder exchanged", default=False)
    cashier = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="sales")
    is_void = models.BooleanField(default=False)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.invoice_no or f"Sale #{self.pk}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.invoice_no:
            self.invoice_no = f"INV-{self.created_at:%y%m%d}-{self.pk:05d}"
            type(self).objects.filter(pk=self.pk).update(invoice_no=self.invoice_no)


class Purchase(models.Model):
    """Stock received from a supplier (a tanker delivery or a cylinder drop)."""

    date = models.DateField(default=timezone.localdate)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="purchases")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="purchases")
    tank = models.ForeignKey(Tank, null=True, blank=True, on_delete=models.PROTECT, related_name="purchases",
                             help_text="Required for fuel; leave empty for LPG.")
    quantity = models.DecimalField(max_digits=12, decimal_places=2, validators=POSITIVE)
    unit_cost = models.DecimalField("Cost per unit", max_digits=10, decimal_places=2, validators=POSITIVE)
    total = models.DecimalField(max_digits=14, decimal_places=2, editable=False)
    amount_paid = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)
    reference = models.CharField("Supplier invoice / challan no.", max_length=40, blank=True)
    received_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]

    @property
    def due(self):
        return self.total - self.amount_paid


class StockAdjustment(models.Model):
    """Manual correction (evaporation, dip-stick difference, damaged cylinder...). Signed quantity."""

    created_at = models.DateTimeField(default=timezone.now)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="adjustments")
    tank = models.ForeignKey(Tank, null=True, blank=True, on_delete=models.PROTECT, related_name="adjustments")
    quantity = models.DecimalField("Change (+/-)", max_digits=12, decimal_places=2)
    reason = models.CharField(max_length=200)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]


class CustomerPayment(models.Model):
    created_at = models.DateTimeField(default=timezone.now)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=POSITIVE)
    method = models.CharField(max_length=10, choices=PaymentMethod.choices[:3], default=PaymentMethod.CASH)
    note = models.CharField(max_length=200, blank=True)
    received_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]


class Expense(models.Model):
    class Category(models.TextChoices):
        SALARY = "salary", "Salary"
        UTILITY = "utility", "Electricity / utilities"
        MAINTENANCE = "maintenance", "Maintenance"
        RENT = "rent", "Rent"
        OTHER = "other", "Other"

    date = models.DateField(default=timezone.localdate)
    category = models.CharField(max_length=15, choices=Category.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=POSITIVE)
    note = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date", "-id"]
