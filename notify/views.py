from django.conf import settings
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.views import View
from django.views.generic import ListView

from station.models import Customer
from station.permissions import ManagerRequiredMixin

from . import events
from .models import SmsLog
from .services import normalize_bd, send_sms


class SmsLogList(ManagerRequiredMixin, ListView):
    template_name = "notify/sms_log.html"
    paginate_by = 30
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return SmsLog.objects.select_related("customer", "created_by")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(backend=settings.SMS_BACKEND, alert_numbers=settings.SMS_ALERT_NUMBERS,
                   due_count=Customer.objects.filter(balance__gt=0, sms_opt_in=True).exclude(phone="").count())
        return ctx


def _report(request, log):
    if log.status == SmsLog.Status.SENT:
        messages.success(request, f"SMS sent to {log.to}.")
    elif log.status == SmsLog.Status.LOGGED:
        messages.info(request, "SMS recorded in the log. No gateway is set up, so nothing was actually sent.")
    else:
        messages.error(request, f"SMS to {log.to or 'that number'} failed: {log.detail}")


class SendTest(ManagerRequiredMixin, View):
    http_method_names = ["post"]

    def post(self, request):
        number = request.POST.get("to", "").strip()
        if not normalize_bd(number):
            messages.error(request, "Enter a Bangladesh mobile number such as 01712345678.")
        else:
            _report(request, send_sms(number, f"Test message from {request.station.name}.", kind=SmsLog.Kind.TEST, user=request.user))
        return redirect("sms_log")


class RemindCustomer(ManagerRequiredMixin, View):
    http_method_names = ["post"]

    def post(self, request, pk):
        customer = get_object_or_404(Customer, pk=pk)
        if customer.balance <= 0:
            messages.info(request, f"{customer.name} owes nothing.")
        elif not normalize_bd(customer.phone):
            messages.error(request, f"{customer.name} has no valid mobile number.")
        else:
            _report(request, events.due_reminder(customer, request.user))
        return redirect("customer_detail", pk=pk)


class RemindAll(ManagerRequiredMixin, View):
    http_method_names = ["post"]

    def post(self, request):
        sent = skipped = 0
        for customer in Customer.objects.filter(balance__gt=0, sms_opt_in=True):
            if normalize_bd(customer.phone):
                events.due_reminder(customer, request.user)
                sent += 1
            else:
                skipped += 1
        messages.success(request, f"Reminders queued for {sent} customer(s)" + (f"; {skipped} skipped (no valid mobile)." if skipped else "."))
        return redirect("sms_log")
