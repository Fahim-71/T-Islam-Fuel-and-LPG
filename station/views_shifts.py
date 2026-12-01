"""Shift open / close / handover pages and the dispenser meter page."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import DetailView, ListView, TemplateView

from . import shifts
from .models import Pump, Shift
from .permissions import RoleRequiredMixin


def collect_readings(request):
    """Read `pump_<id>` (and `reset_<id>`) fields from a POST. Blank means 'not read this time'."""
    out = []
    for pump in Pump.objects.filter(is_active=True):
        raw = request.POST.get(f"pump_{pump.pk}", "").strip()
        if raw:
            out.append({"pump": pump, "reading": shifts.parse_decimal(raw, pump.name),
                        "is_reset": bool(request.POST.get(f"reset_{pump.pk}"))})
    return out


def pump_rows():
    last = shifts.last_readings()
    return [(p, last.get(p.pk)) for p in Pump.objects.filter(is_active=True).select_related("tank__product")]


class ShiftList(RoleRequiredMixin, ListView):
    template_name = "station/shift_list.html"
    paginate_by = 20
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return Shift.objects.select_related("opened_by", "closed_by")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["open_shift"] = shifts.current_shift()
        return ctx


class ShiftOpen(RoleRequiredMixin, TemplateView):
    template_name = "station/shift_open.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(pumps=pump_rows(), suggested=shifts.suggested_opening_cash(), open_shift=shifts.current_shift())
        return ctx

    def post(self, request):
        try:
            cash = shifts.parse_decimal(request.POST.get("opening_cash", "0") or "0", "Opening cash")
            shift = shifts.open_shift(user=request.user, opening_cash=cash, note=request.POST.get("note", "")[:250],
                                      readings=collect_readings(request))
        except ValidationError as e:
            for m in e.messages:
                messages.error(request, m)
            return self.render_to_response(self.get_context_data())
        messages.success(request, "Shift opened. Sales are now recorded against it.")
        return redirect("shift_current")


class ShiftCurrent(RoleRequiredMixin, TemplateView):
    """Live totals for the open shift, and the form that closes it (optionally handing over to the next person)."""
    template_name = "station/shift_current.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        shift = shifts.current_shift()
        ctx["shift"] = shift
        if shift:
            ctx["totals"] = shifts.summary(shift)
            ctx["pumps"] = pump_rows()
            ctx["colleagues"] = self.request.station.users.filter(is_active=True).exclude(pk=self.request.user.pk) if self.request.station else []
        return ctx

    def post(self, request):
        shift = shifts.current_shift()
        if shift is None:
            messages.error(request, "There is no open shift.")
            return redirect("shift_open")
        try:
            counted = shifts.parse_decimal(request.POST.get("counted_cash", ""), "Counted cash")
            drop = shifts.parse_decimal(request.POST.get("cash_drop", "0") or "0", "Cash removed")
            next_user = None
            if request.POST.get("hand_over_to"):
                next_user = get_object_or_404(request.station.users.filter(is_active=True), pk=request.POST["hand_over_to"])
            closed, nxt = shifts.close_shift(shift, user=request.user, counted_cash=counted, cash_drop=drop,
                                             note=request.POST.get("note", ""), readings=collect_readings(request),
                                             hand_over_to=next_user)
        except ValidationError as e:
            for m in e.messages:
                messages.error(request, m)
            return self.render_to_response(self.get_context_data())
        diff = closed.variance
        text = "Shift closed. Cash matches the sales." if diff == 0 else f"Shift closed. Cash is {'over' if diff > 0 else 'short'} by {abs(diff):.2f}."
        if nxt:
            text += f" Handed over to {nxt.opened_by.get_username()} with {nxt.opening_cash:.2f} in the till."
        (messages.success if diff == 0 else messages.warning)(request, text)
        return redirect("shift_detail", pk=closed.pk)


class ShiftDetail(RoleRequiredMixin, DetailView):
    template_name = "station/shift_detail.html"
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return Shift.objects.select_related("opened_by", "closed_by", "handed_over_to")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["totals"] = shifts.summary(self.object)
        ctx["readings"] = self.object.readings.select_related("pump")
        return ctx


class Meters(RoleRequiredMixin, TemplateView):
    template_name = "station/meters.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        pump = None
        if self.request.GET.get("pump"):
            pump = Pump.objects.filter(pk=self.request.GET["pump"]).first()
        ctx.update(pumps=pump_rows(), rows=shifts.reconcile(pump=pump, limit=60), selected=pump,
                   all_pumps=Pump.objects.all())
        ctx["flagged"] = sum(1 for r in ctx["rows"] if r["flagged"])
        return ctx

    def post(self, request):
        try:
            readings = collect_readings(request)
            if not readings:
                raise ValidationError("Enter at least one dispenser reading.")
            shifts.record_readings(readings=readings, user=request.user, shift=shifts.current_shift())
        except ValidationError as e:
            for m in e.messages:
                messages.error(request, m)
            return self.render_to_response(self.get_context_data())
        messages.success(request, f"{len(readings)} meter reading(s) saved.")
        return redirect("meters")
