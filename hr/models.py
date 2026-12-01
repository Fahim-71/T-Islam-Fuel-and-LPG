from datetime import date, datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

ZERO = Decimal("0")
from station.tenancy import StationOwned

User = settings.AUTH_USER_MODEL

# Yearly paid-leave quotas (days), following the Bangladesh Labour Act 2006 norms. Adjust to your policy.
LEAVE_QUOTA = {"casual": 10, "sick": 14, "annual": 14, "occasional": 11}


class Employee(StationOwned):
    class Role(models.TextChoices):
        MANAGER = "manager", "Station manager"
        ATTENDANT = "attendant", "Dispenser attendant / operator"
        CASHIER = "cashier", "Cashier"
        LPG = "lpg", "LPG handler"
        ELECTRICIAN = "electrician", "Electrician / technician"
        SECURITY = "security", "Security guard"
        CLEANER = "cleaner", "Cleaner"
        OTHER = "other", "Other"

    class PayType(models.TextChoices):
        MONTHLY = "monthly", "Monthly salary"
        HOURLY = "hourly", "Hourly wage"

    user = models.OneToOneField(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="employee",
                                help_text="Optional: the login this person uses.")
    code = models.CharField("Employee ID", max_length=20, unique=True, null=True, editable=False)
    name = models.CharField(max_length=120)
    role = models.CharField(max_length=15, choices=Role.choices, default=Role.ATTENDANT)
    phone = models.CharField(max_length=20, blank=True)
    nid = models.CharField("National ID no.", max_length=20, blank=True)
    address = models.CharField(max_length=200, blank=True)
    emergency_contact = models.CharField(max_length=120, blank=True)
    photo = models.ImageField(upload_to="employees/", blank=True)
    join_date = models.DateField()
    pay_type = models.CharField(max_length=10, choices=PayType.choices, default=PayType.MONTHLY)
    monthly_salary = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, validators=[MinValueValidator(ZERO)])
    hourly_rate = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO, validators=[MinValueValidator(ZERO)])
    shift_hours = models.DecimalField("Normal shift (hours/day)", max_digits=4, decimal_places=1, default=8,
                                      validators=[MinValueValidator(Decimal("1"))])
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.code})" if self.code else self.name

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.code:
            self.code = f"EMP-{self.pk:04d}"
            type(self).all_stations.filter(pk=self.pk).update(code=self.code)

    def clean(self):
        if self.pay_type == self.PayType.MONTHLY and self.monthly_salary <= 0:
            raise ValidationError({"monthly_salary": "Enter the monthly salary."})
        if self.pay_type == self.PayType.HOURLY and self.hourly_rate <= 0:
            raise ValidationError({"hourly_rate": "Enter the hourly rate."})


class Attendance(StationOwned):
    station_from = "employee"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="attendance")
    date = models.DateField()
    check_in = models.TimeField(null=True, blank=True)
    check_out = models.TimeField(null=True, blank=True)
    note = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["-date", "employee__name"]
        constraints = [models.UniqueConstraint(fields=["employee", "date"], name="uniq_attendance_day")]

    @property
    def hours(self):
        """Hours worked. A check-out earlier than the check-in means the shift ran past midnight."""
        if not (self.check_in and self.check_out):
            return ZERO
        start = datetime.combine(self.date, self.check_in)
        end = datetime.combine(self.date, self.check_out)
        if end <= start:
            end += timedelta(days=1)
        return (Decimal((end - start).total_seconds()) / Decimal(3600)).quantize(Decimal("0.01"))


class LeaveRequest(StationOwned):
    station_from = "employee"

    class Type(models.TextChoices):
        CASUAL = "casual", "Casual leave"
        SICK = "sick", "Sick leave"
        ANNUAL = "annual", "Annual (earned) leave"
        OCCASIONAL = "occasional", "Occasional / festival leave"
        UNPAID = "unpaid", "Unpaid leave"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="leaves")
    leave_type = models.CharField(max_length=12, choices=Type.choices)
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    decided_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start_date", "-id"]

    @property
    def days(self):
        return (self.end_date - self.start_date).days + 1

    @property
    def is_paid(self):
        return self.leave_type != self.Type.UNPAID

    def clean(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "The end date is before the start date."})

    def dates(self):
        return [self.start_date + timedelta(days=i) for i in range(self.days)]


class Payslip(StationOwned):
    station_from = "employee"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payslips")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    days_present = models.PositiveSmallIntegerField(default=0)
    paid_leave_days = models.PositiveSmallIntegerField(default=0)
    unpaid_leave_days = models.PositiveSmallIntegerField(default=0)
    hours_worked = models.DecimalField(max_digits=8, decimal_places=2, default=ZERO)
    overtime_hours = models.DecimalField(max_digits=8, decimal_places=2, default=ZERO)
    base_pay = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    overtime_pay = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    bonus = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, validators=[MinValueValidator(ZERO)])
    deductions = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO, validators=[MinValueValidator(ZERO)])
    net_pay = models.DecimalField(max_digits=12, decimal_places=2, default=ZERO)
    is_paid = models.BooleanField(default=False)
    paid_on = models.DateField(null=True, blank=True)
    expense = models.OneToOneField("station.Expense", null=True, blank=True, on_delete=models.SET_NULL, related_name="payslip")

    class Meta:
        ordering = ["-year", "-month", "employee__name"]
        constraints = [models.UniqueConstraint(fields=["employee", "year", "month"], name="uniq_payslip_month")]

    @property
    def period(self):
        return date(self.year, self.month, 1)

    def recalc_net(self):
        self.net_pay = self.base_pay + self.overtime_pay + self.bonus - self.deductions
