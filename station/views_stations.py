"""Managing stations, switching between them, and the owner's all-stations overview."""
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.db.models import Sum
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import CreateView, ListView, TemplateView, UpdateView

from .access import SESSION_KEY
from .forms import BootstrapMixin
from .models import ZERO, Customer, Expense, Product, Sale, Station, Tank
from .tenancy import use_station


class SuperuserRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Only the owner (a Django superuser) manages stations and who may use them."""

    def test_func(self):
        return self.request.user.is_superuser


class StationForm(BootstrapMixin, forms.ModelForm):
    copy_from = forms.ModelChoiceField(
        Station.objects.none(), required=False, label="Copy products and prices from",
        help_text="New stations only. Copies product names, categories, prices and VAT rates (no stock).")

    class Meta:
        model = Station
        fields = ["name", "code", "address", "phone", "bin_number", "map_query", "map_link", "receipt_footer", "users", "is_active"]
        widgets = {"users": forms.SelectMultiple(attrs={"size": 6})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["copy_from"]
        else:
            self.fields["copy_from"].queryset = Station.objects.filter(is_active=True)


def copy_products(source, target):
    with use_station(target):
        for p in Product.all_stations.filter(station=source):
            Product.objects.create(name=p.name, category=p.category, price=p.price, vat_rate=p.vat_rate,
                                   reorder_level=p.reorder_level, is_active=p.is_active)


class StationList(SuperuserRequiredMixin, ListView):
    template_name = "station/station_list.html"
    queryset = Station.objects.prefetch_related("users")


class StationCreate(SuperuserRequiredMixin, CreateView):
    template_name = "station/form.html"
    form_class = StationForm
    success_url = reverse_lazy("station_list")
    extra_context = {"title": "Add a station", "cancel_url": reverse_lazy("station_list")}

    def form_valid(self, form):
        response = super().form_valid(form)
        source = form.cleaned_data.get("copy_from")
        if source:
            copy_products(source, self.object)
        messages.success(self.request, f"{self.object.name} added. Add its tanks, dispensers and staff next.")
        return response


class StationUpdate(SuperuserRequiredMixin, UpdateView):
    template_name = "station/form.html"
    form_class = StationForm
    model = Station
    success_url = reverse_lazy("station_list")
    extra_context = {"title": "Edit station", "cancel_url": reverse_lazy("station_list")}


class SwitchStation(LoginRequiredMixin, View):
    http_method_names = ["post"]

    def post(self, request):
        wanted = request.POST.get("station")
        chosen = next((s for s in request.accessible_stations if str(s.pk) == wanted), None)
        if chosen is None:
            messages.error(request, "You do not have access to that station.")
        else:
            request.session[SESSION_KEY] = chosen.pk
            messages.success(request, f"Now working on {chosen.name}.")
        target = request.POST.get("next", "")
        if not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
            target = "/"
        return redirect(target)


def snapshot(station):
    """Headline numbers for one station."""
    from supply.models import BankAccount

    with use_station(station):
        today = timezone.localdate()
        sales = Sale.objects.filter(is_void=False)
        month_start = today.replace(day=1)
        low = [t for t in Tank.objects.select_related("product") if t.is_low]
        low += [p for p in Product.objects.filter(category=Product.Category.LPG, is_active=True) if p.is_low]
        from .shifts import current_shift
        return {
            "station": station,
            "today": sales.filter(created_at__date=today).aggregate(t=Sum("total"))["t"] or ZERO,
            "today_count": sales.filter(created_at__date=today).count(),
            "month": sales.filter(created_at__date__gte=month_start).aggregate(t=Sum("total"))["t"] or ZERO,
            "expenses": Expense.objects.filter(date__gte=month_start).aggregate(t=Sum("amount"))["t"] or ZERO,
            "receivable": Customer.objects.aggregate(t=Sum("balance"))["t"] or ZERO,
            "bank": BankAccount.objects.filter(is_active=True).aggregate(t=Sum("balance"))["t"] or ZERO,
            "low": [getattr(x, "name", str(x)) for x in low],
            "shift": current_shift(),
        }


class Overview(LoginRequiredMixin, TemplateView):
    """Every station the signed-in person may use, side by side, with group totals."""
    template_name = "station/station_overview.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        rows = [snapshot(s) for s in self.request.accessible_stations]
        ctx["rows"] = rows
        ctx["totals"] = {k: sum((r[k] for r in rows), Decimal(0)) for k in ("today", "month", "expenses", "receivable", "bank")}
        return ctx
