from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import CreateView, DetailView, FormView, ListView, TemplateView

from station.models import Product
from station.permissions import ManagerRequiredMixin

from . import forms, services
from .models import ZERO, Bank, BankAccount, BankTransaction, CompanyStock, FuelCompany, SupplyOrder


def show_errors(form, error):
    for message in error.messages:
        form.add_error(None, message)


class FormPage(ManagerRequiredMixin):
    """Shared bits for pages that use the generic station/form.html."""
    template_name = "station/form.html"
    title = ""
    cancel_url = None
    submit = "Save"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(title=self.title, cancel_url=self.cancel_url, submit=self.submit)
        return ctx


# ------------------------------------------------------------------ banks
class BankAccountList(ManagerRequiredMixin, ListView):
    template_name = "supply/bank_list.html"
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return BankAccount.objects.select_related("bank")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["total"] = BankAccount.objects.filter(is_active=True).aggregate(t=Sum("balance"))["t"] or ZERO
        ctx["banks"] = Bank.objects.all()
        return ctx


class BankAccountCreate(FormPage, CreateView):
    form_class = forms.BankAccountForm
    title = "Add bank account"
    cancel_url = reverse_lazy("bank_list")
    success_url = reverse_lazy("bank_list")


class BankAccountDetail(ManagerRequiredMixin, DetailView):
    template_name = "supply/bank_detail.html"
    model = BankAccount

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["form"] = kwargs.get("form") or forms.BankTransactionForm()
        ctx["transactions"] = self.object.transactions.select_related("order", "created_by")[:50]
        return ctx

    def post(self, request, pk):
        self.object = self.get_object()
        form = forms.BankTransactionForm(request.POST)
        if form.is_valid():
            try:
                services.post_transaction(account=self.object, user=request.user, **form.cleaned_data)
                messages.success(request, "Transaction recorded.")
                return redirect("bank_detail", pk=pk)
            except ValidationError as e:
                show_errors(form, e)
        return self.render_to_response(self.get_context_data(form=form))


# ------------------------------------------------------------------ companies & availability
class CompanyList(ManagerRequiredMixin, ListView):
    """The availability board: what each company says it can deliver today."""
    template_name = "supply/company_list.html"
    queryset = FuelCompany.objects.prefetch_related("stocks")


class CompanyCreate(FormPage, CreateView):
    form_class = forms.CompanyForm
    title = "Add fuel company"
    cancel_url = reverse_lazy("company_list")
    success_url = reverse_lazy("company_list")


class CompanyStockEdit(FormPage, FormView):
    form_class = forms.CompanyStockForm
    title = "Update company stock / price"
    cancel_url = reverse_lazy("company_list")
    submit = "Save availability"

    def get_initial(self):
        initial = {}
        for key in ("company", "category"):
            if self.request.GET.get(key):
                initial[key] = self.request.GET[key]
        existing = CompanyStock.objects.filter(**initial).first() if len(initial) == 2 else None
        if existing:
            initial.update(available_qty=existing.available_qty, unit_price=existing.unit_price, note=existing.note)
        return initial

    def form_valid(self, form):
        d = form.cleaned_data
        CompanyStock.objects.update_or_create(
            company=d["company"], category=d["category"],
            defaults={"available_qty": d["available_qty"], "unit_price": d["unit_price"], "note": d["note"],
                      "updated_by": self.request.user})
        messages.success(self.request, "Availability updated.")
        return redirect("company_list")


class Availability(ManagerRequiredMixin, TemplateView):
    template_name = "supply/availability.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        form = forms.AvailabilityForm(self.request.GET or None)
        ctx["form"] = form
        if self.request.GET and form.is_valid():
            d = form.cleaned_data
            ctx["category"] = d["category"]
            ctx["category_label"] = dict(Product.Category.choices)[d["category"]]
            ctx["quantity"] = d["quantity"]
            ctx["rows"] = services.find_suppliers(d["category"], d["quantity"])
            ctx["sufficient"] = sum(1 for r in ctx["rows"] if r["enough"])
        return ctx


# ------------------------------------------------------------------ orders
class OrderList(ManagerRequiredMixin, ListView):
    template_name = "supply/order_list.html"
    paginate_by = 25

    def get_queryset(self):
        qs = SupplyOrder.objects.select_related("company", "product", "bank_account__bank")
        status = self.request.GET.get("status")
        return qs.filter(status=status) if status else qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["statuses"] = SupplyOrder.Status.choices
        ctx["current"] = self.request.GET.get("status", "")
        ctx["query"] = f"status={ctx['current']}" if ctx["current"] else ""
        return ctx


class OrderCreate(ManagerRequiredMixin, FormView):
    template_name = "supply/order_form.html"
    form_class = forms.OrderForm

    def get_initial(self):
        return {k: self.request.GET[k] for k in ("company", "product", "quantity") if self.request.GET.get(k)}

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from station.models import Tank
        ctx["tank_products"] = {t.pk: t.product_id for t in Tank.objects.all()}
        ctx["stocks"] = {f"{s.company_id}:{s.category}": {"qty": str(s.available_qty), "price": str(s.unit_price)}
                         for s in CompanyStock.objects.all()}
        ctx["product_categories"] = {p.pk: p.category for p in Product.objects.all()}
        return ctx

    def form_valid(self, form):
        try:
            order = services.place_order(user=self.request.user, **form.cleaned_data)
        except ValidationError as e:
            show_errors(form, e)
            return self.form_invalid(form)
        messages.success(self.request, f"Order {order.number} placed. Pay it from the bank account to confirm.")
        return redirect("order_detail", pk=order.pk)


class OrderDetail(ManagerRequiredMixin, DetailView):
    template_name = "supply/order_detail.html"
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return SupplyOrder.objects.select_related("company", "product", "tank", "bank_account__bank", "created_by")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["pay_form"] = forms.PayOrderForm()
        ctx["transactions"] = self.object.transactions.all()
        return ctx


class OrderAction(ManagerRequiredMixin, View):
    http_method_names = ["post"]
    action = None

    def post(self, request, pk):
        order = get_object_or_404(SupplyOrder, pk=pk)
        try:
            if self.action == "pay":
                form = forms.PayOrderForm(request.POST)
                services.pay_order(order, request.user, reference=form.data.get("reference", "").strip())
                messages.success(request, f"{order.number} paid from {order.bank_account}.")
            elif self.action == "deliver":
                services.deliver_order(order, request.user)
                messages.success(request, f"{order.number} delivered. Stock added to {order.tank or order.product}.")
            elif self.action == "cancel":
                services.cancel_order(order, request.user)
                messages.success(request, f"{order.number} cancelled.")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
        return redirect(reverse("order_detail", args=[pk]))
