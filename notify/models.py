from django.conf import settings
from django.db import models
from django.utils import timezone

from station.tenancy import StationOwned


class SmsLog(StationOwned):
    """Every SMS the system tried to send, with the outcome. With the default 'console' backend nothing leaves the
    server: the message is stored with status 'logged'."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        LOGGED = "logged", "Recorded only (no gateway)"

    class Kind(models.TextChoices):
        CREDIT_SALE = "credit_sale", "Credit sale notice"
        PAYMENT = "payment", "Payment receipt"
        LOW_STOCK = "low_stock", "Low stock alert"
        REMINDER = "reminder", "Due reminder"
        MANUAL = "manual", "Manual message"
        TEST = "test", "Test"

    to = models.CharField(max_length=20)
    message = models.CharField(max_length=480)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.MANUAL)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    detail = models.CharField(max_length=250, blank=True)
    customer = models.ForeignKey("station.Customer", null=True, blank=True, on_delete=models.SET_NULL, related_name="sms")
    created_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]
