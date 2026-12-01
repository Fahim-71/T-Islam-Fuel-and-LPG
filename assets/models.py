from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from station.tenancy import StationOwned

User = settings.AUTH_USER_MODEL
ZERO = Decimal("0")
SOON = 30  # days before a service or expiry date that counts as "due soon"


class Asset(StationOwned):
    """Any physical resource of the station. Dispensers and tanks are linked to the pump / tank they describe."""

    class Category(models.TextChoices):
        DISPENSER = "dispenser", "Fuel dispenser"
        TANK = "tank", "Storage tank"
        ELECTRIC_BOARD = "electric_board", "Electric board / panel"
        METER = "meter", "Electric meter / transformer"
        GENERATOR = "generator", "Generator"
        COMPRESSOR = "compressor", "Air compressor"
        LPG = "lpg", "LPG equipment (scale, rack, filling)"
        FIRE = "fire", "Fire safety"
        CCTV = "cctv", "CCTV / security"
        WATER = "water", "Water pump / plumbing"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        WORKING = "working", "Working"
        NEEDS_REPAIR = "needs_repair", "Needs repair"
        OUT_OF_SERVICE = "out_of_service", "Out of service"

    name = models.CharField(max_length=100)
    category = models.CharField(max_length=15, choices=Category.choices)
    make = models.CharField("Manufacturer / brand", max_length=80, blank=True)
    model_no = models.CharField("Model", max_length=80, blank=True)
    serial_no = models.CharField("Serial no.", max_length=80, blank=True)
    location = models.CharField(max_length=100, blank=True)
    rating = models.CharField("Capacity / rating", max_length=80, blank=True,
                              help_text="e.g. 20,000 L, 100 kVA, 400 V 3-phase, 4-nozzle")
    specs = models.TextField("Other details", blank=True,
                             help_text="Meter number, utility provider (DESCO, PBS...), fuel used, circuit list, anything useful.")
    installed_on = models.DateField(null=True, blank=True)
    warranty_until = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.WORKING)
    last_service = models.DateField(null=True, blank=True)
    service_interval_days = models.PositiveIntegerField(null=True, blank=True, validators=[MinValueValidator(1)],
                                                        help_text="Days between services. Leave empty if none.")
    pump = models.OneToOneField("station.Pump", null=True, blank=True, on_delete=models.CASCADE, related_name="asset")
    tank = models.OneToOneField("station.Tank", null=True, blank=True, on_delete=models.CASCADE, related_name="asset")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["category", "name"]

    def __str__(self):
        return self.name

    @property
    def next_service(self):
        if self.last_service and self.service_interval_days:
            return self.last_service + timedelta(days=self.service_interval_days)
        return None

    @property
    def service_state(self):
        """'overdue', 'soon', 'ok' or '' when no schedule is set."""
        due = self.next_service
        if not due:
            return ""
        today = timezone.localdate()
        if due < today:
            return "overdue"
        return "soon" if (due - today).days <= SOON else "ok"

    @property
    def warranty_active(self):
        return bool(self.warranty_until and self.warranty_until >= timezone.localdate())


class MaintenanceLog(StationOwned):
    station_from = "asset"

    class Kind(models.TextChoices):
        SERVICE = "service", "Routine service"
        REPAIR = "repair", "Repair"
        INSPECTION = "inspection", "Inspection"
        CALIBRATION = "calibration", "Calibration / testing"

    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="logs")
    date = models.DateField(default=timezone.localdate)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.SERVICE)
    description = models.CharField(max_length=250)
    cost = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, validators=[MinValueValidator(ZERO)])
    performed_by = models.CharField("Done by (technician / company)", max_length=100, blank=True)
    expense = models.OneToOneField("station.Expense", null=True, blank=True, on_delete=models.SET_NULL, related_name="maintenance")
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-date", "-id"]


class Document(StationOwned):
    class Category(models.TextChoices):
        TRADE = "trade", "Trade licence"
        EXPLOSIVES = "explosives", "Explosives / petroleum licence"
        FIRE = "fire", "Fire service licence"
        ENVIRONMENT = "environment", "Environmental clearance (DoE)"
        DEALER = "dealer", "Dealership / company agreement"
        LPG = "lpg", "LPG distribution licence"
        BSTI = "bsti", "Dispenser calibration (BSTI / metrology)"
        TAX = "tax", "Tax / VAT (TIN, BIN)"
        INSURANCE = "insurance", "Insurance"
        LAND = "land", "Land / lease / deed"
        EMPLOYMENT = "employment", "Employment contract"
        OTHER = "other", "Other"

    title = models.CharField(max_length=150)
    category = models.CharField(max_length=12, choices=Category.choices)
    reference_no = models.CharField(max_length=80, blank=True)
    issued_by = models.CharField("Issuing authority", max_length=120, blank=True)
    issue_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True, help_text="Leave empty if it never expires.")
    file = models.FileField(upload_to="documents/", blank=True, validators=[
        FileExtensionValidator(["pdf", "jpg", "jpeg", "png", "doc", "docx", "xls", "xlsx"])])
    asset = models.ForeignKey(Asset, null=True, blank=True, on_delete=models.SET_NULL, related_name="documents")
    employee = models.ForeignKey("hr.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="documents")
    notes = models.CharField(max_length=250, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["expiry_date", "title"]

    def __str__(self):
        return self.title

    @property
    def state(self):
        """'expired', 'soon', 'valid' or 'none' (no expiry date)."""
        if not self.expiry_date:
            return "none"
        today = timezone.localdate()
        if self.expiry_date < today:
            return "expired"
        return "soon" if (self.expiry_date - today).days <= SOON else "valid"

    @property
    def days_left(self):
        return (self.expiry_date - timezone.localdate()).days if self.expiry_date else None
