from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from .tenancy import StationOwned

ZERO = Decimal("0")
CENT = Decimal("0.01")
POSITIVE = [MinValueValidator(CENT)]
NON_NEGATIVE = [MinValueValidator(ZERO)]

User = settings.AUTH_USER_MODEL


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


class Station(models.Model):
    """One filling station. Everything else (stock, sales, staff...) belongs to exactly one station."""

    code = models.SlugField(max_length=30, unique=True, help_text="Short id used by the API, e.g. main or sylhet-2.")
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    bin_number = models.CharField("VAT registration (BIN)", max_length=30, blank=True)
    map_query = models.CharField("Map location", max_length=200, blank=True,
                                 help_text='"latitude,longitude" or an address, for the Google Map.')
    map_link = models.URLField("Google Maps link", blank=True)
    receipt_footer = models.CharField(max_length=120, blank=True, default="Thank you. Please visit again.")
    users = models.ManyToManyField(User, blank=True, related_name="stations",
                                   help_text="People who can sign in to and work on this station. Superusers see every station.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @classmethod
    def default(cls):
        """The first station, created from the STATION_* settings if the database has none yet."""
        station = cls.objects.filter(is_active=True).order_by("id").first() or cls.objects.order_by("id").first()
        if station is None:
            station = cls.objects.create(
                code="main", name=settings.STATION_NAME, address=settings.STATION_ADDRESS, phone=settings.STATION_PHONE,
                map_query=settings.STATION_MAP_QUERY, map_link=settings.STATION_MAP_LINK, bin_number=settings.STATION_BIN)
        return station


class Product(StationOwned):
    """A sellable item: a liquid fuel (stored in tanks) or an LPG cylinder size (counted)."""

    class Category(models.TextChoices):
        PETROL = "petrol", "Petrol"
        OCTANE = "octane", "Octane"
        DIESEL = "diesel", "Diesel"
        LPG = "lpg", "LPG cylinder"

    name = models.CharField(max_length=60)
    category = models.CharField(max_length=10, choices=Category.choices)
    unit = models.CharField(max_length=10, editable=False)
    price = models.DecimalField("Selling price per unit", max_digits=10, decimal_places=2, validators=POSITIVE)
    vat_rate = models.DecimalField("VAT rate (%)", max_digits=5, decimal_places=2, default=ZERO,
                                   validators=[MinValueValidator(ZERO), MaxValueValidator(Decimal("100"))],
                                   help_text="0 if no VAT is charged. Whether the price already includes VAT is set by PRICES_INCLUDE_VAT.")
    # LPG only: cylinders counted on the shelf.
    stock = models.DecimalField("Full cylinders in stock", max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)
    empty_stock = models.DecimalField("Empty cylinders on hand", max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)
    reorder_level = models.DecimalField("Low-stock alert at", max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE,
                                        help_text="LPG only. Fuel alerts are set per tank.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["category", "name"]
        constraints = [models.UniqueConstraint(fields=["station", "name"], name="uniq_product_name_per_station")]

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


class PriceChange(StationOwned):
    station_from = "product"
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="price_changes")
    old_price = models.DecimalField(max_digits=10, decimal_places=2)
    new_price = models.DecimalField(max_digits=10, decimal_places=2)
    changed_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    changed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-changed_at"]


class Tank(StationOwned):
    station_from = "product"
    name = models.CharField(max_length=40)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="tanks",
                                limit_choices_to=~models.Q(category="lpg"))
    capacity = models.DecimalField("Capacity (L)", max_digits=12, decimal_places=2, validators=POSITIVE)
    level = models.DecimalField("Current level (L)", max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)
    reorder_level = models.DecimalField("Low-level alert at (L)", max_digits=12, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)

    class Meta:
        ordering = ["product__name", "name"]
        constraints = [models.UniqueConstraint(fields=["station", "name"], name="uniq_tank_name_per_station")]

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


class Pump(StationOwned):
    """A dispenser nozzle, fed by one tank."""

    station_from = "tank"
    name = models.CharField(max_length=40)
    tank = models.ForeignKey(Tank, on_delete=models.PROTECT, related_name="pumps")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "dispenser"
        constraints = [models.UniqueConstraint(fields=["station", "name"], name="uniq_pump_name_per_station")]

    def __str__(self):
        return f"{self.name} - {self.tank.product}"

    @property
    def product(self):
        return self.tank.product


class Customer(StationOwned):
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, blank=True)
    sms_opt_in = models.BooleanField("Send SMS notices", default=True,
                                     help_text="Credit-sale and payment messages (needs a mobile number and SMS set up).")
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


class Supplier(StationOwned):
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, blank=True)
    address = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["station", "name"], name="uniq_supplier_name_per_station")]

    def __str__(self):
        return self.name


class PaymentMethod(models.TextChoices):
    CASH = "cash", "Cash"
    CARD = "card", "Card"
    MOBILE = "mobile", "Mobile banking"
    CREDIT = "credit", "Credit (pay later)"


class Shift(StationOwned):
    """A cashier's working period at the till. Opening and closing it gives a cash count and a handover record."""

    opened_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    opened_at = models.DateTimeField(default=timezone.now)
    opening_cash = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)
    closed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)
    expected_cash = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    counted_cash = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    cash_drop = models.DecimalField("Cash removed to safe / bank", max_digits=14, decimal_places=2, default=ZERO,
                                    validators=NON_NEGATIVE)
    note = models.CharField(max_length=250, blank=True)
    handed_over_to = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-opened_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["station"], condition=models.Q(closed_at__isnull=True),
                                               name="one_open_shift_per_station")]

    def __str__(self):
        return f"Shift {self.opened_at:%d %b %H:%M}"

    @property
    def is_open(self):
        return self.closed_at is None

    @property
    def variance(self):
        if self.counted_cash is None or self.expected_cash is None:
            return None
        return self.counted_cash - self.expected_cash

    @property
    def cash_left(self):
        """Cash that stays in the till for the next shift."""
        return None if self.counted_cash is None else self.counted_cash - self.cash_drop


class Sale(StationOwned):
    station_from = "product"
    invoice_no = models.CharField(max_length=20, unique=True, null=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    shift = models.ForeignKey(Shift, null=True, blank=True, on_delete=models.SET_NULL, related_name="sales")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="sales")
    pump = models.ForeignKey(Pump, null=True, blank=True, on_delete=models.PROTECT, related_name="sales")
    tank = models.ForeignKey(Tank, null=True, blank=True, on_delete=models.PROTECT, related_name="sales")
    quantity = models.DecimalField(max_digits=12, decimal_places=2, validators=POSITIVE)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    subtotal = models.DecimalField("Quantity x price", max_digits=14, decimal_places=2, default=ZERO)
    discount = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO, validators=NON_NEGATIVE)
    discount_reason = models.CharField(max_length=120, blank=True)
    vat_rate = models.DecimalField("VAT rate (%)", max_digits=5, decimal_places=2, default=ZERO)
    vat_amount = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    total = models.DecimalField("Total payable", max_digits=14, decimal_places=2)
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
            type(self).all_stations.filter(pk=self.pk).update(invoice_no=self.invoice_no)


class MeterReading(StationOwned):
    """A reading of a pump's cumulative litre counter (totaliser), used to check the pump against recorded sales."""

    station_from = "pump"
    pump = models.ForeignKey(Pump, on_delete=models.PROTECT, related_name="readings")
    reading = models.DecimalField("Meter reading (litres)", max_digits=14, decimal_places=2, validators=NON_NEGATIVE)
    taken_at = models.DateTimeField(default=timezone.now, db_index=True)
    shift = models.ForeignKey(Shift, null=True, blank=True, on_delete=models.SET_NULL, related_name="readings")
    is_reset = models.BooleanField("Meter was replaced or reset", default=False,
                                   help_text="Tick if the counter went back to a lower number; no comparison is made across it.")
    note = models.CharField(max_length=120, blank=True)
    recorded_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-taken_at", "-id"]


class Purchase(StationOwned):
    """Stock received from a supplier (a tanker delivery or a cylinder drop)."""

    station_from = "product"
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


class StockAdjustment(StationOwned):
    """Manual correction (evaporation, dip-stick difference, damaged cylinder...). Signed quantity."""

    station_from = "product"
    created_at = models.DateTimeField(default=timezone.now)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="adjustments")
    tank = models.ForeignKey(Tank, null=True, blank=True, on_delete=models.PROTECT, related_name="adjustments")
    quantity = models.DecimalField("Change (+/-)", max_digits=12, decimal_places=2)
    reason = models.CharField(max_length=200)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]


class CustomerPayment(StationOwned):
    station_from = "customer"
    created_at = models.DateTimeField(default=timezone.now)
    shift = models.ForeignKey(Shift, null=True, blank=True, on_delete=models.SET_NULL, related_name="payments")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=POSITIVE)
    method = models.CharField(max_length=10, choices=PaymentMethod.choices[:3], default=PaymentMethod.CASH)
    note = models.CharField(max_length=200, blank=True)
    received_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]


class Expense(StationOwned):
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
