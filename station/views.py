import calendar
import csv
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import TruncDate, TruncDay, TruncHour, TruncMonth
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DetailView, FormView, ListView, TemplateView, UpdateView

from . import excel, forms, periods, receipt, services, shifts
from .models import (ZERO, Customer, CustomerPayment, Expense, PaymentMethod, PriceChange, Product,
                     Pump, Purchase, Sale, Station, StockAdjustment, Supplier, Tank)
from .permissions import ManagerRequiredMixin, RoleRequiredMixin, is_manager


def valid_sales():
    return Sale.objects.filter(is_void=False)


def add_service_error(form, error):
    for message in error.messages:
        form.add_error(None, message)


# --------------------------------------------------------------------------- dashboard
class Dashboard(RoleRequiredMixin, TemplateView):
    template_name = "station/dashboard.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        today = timezone.localdate()
        todays = valid_sales().filter(created_at__date=today)
        ctx["today"] = today
        ctx["today_total"] = todays.aggregate(t=Sum("total"))["t"] or ZERO
        ctx["today_count"] = todays.count()
        ctx["by_product"] = (todays.values("product__name", "product__unit")
                             .annotate(qty=Sum("quantity"), amount=Sum("total")).order_by("-amount"))
        ctx["by_method"] = {r["payment_method"]: r["amount"] for r in
                            todays.values("payment_method").annotate(amount=Sum("total"))}
        ctx["cash_in"] = sum(v for k, v in ctx["by_method"].items() if k != PaymentMethod.CREDIT)
        ctx["credit_given"] = ctx["by_method"].get(PaymentMethod.CREDIT, ZERO)
        ctx["expenses_today"] = Expense.objects.filter(date=today).aggregate(t=Sum("amount"))["t"] or ZERO
        ctx["receivable"] = Customer.objects.aggregate(t=Sum("balance"))["t"] or ZERO

        ctx["tanks"] = Tank.objects.select_related("product")
        ctx["lpg"] = Product.objects.filter(category=Product.Category.LPG, is_active=True)
        ctx["alerts"] = [t for t in ctx["tanks"] if t.is_low] + [p for p in ctx["lpg"] if p.is_low]

        first = today - timedelta(days=6)
        daily = {r["day"]: r["amount"] for r in
                 valid_sales().filter(created_at__date__gte=first).annotate(day=TruncDate("created_at"))
                 .values("day").annotate(amount=Sum("total"))}
        week = [(first + timedelta(days=i), daily.get(first + timedelta(days=i), ZERO)) for i in range(7)]
        peak = max((a for _, a in week), default=ZERO) or 1
        ctx["week"] = [(d, a, int(a / peak * 100)) for d, a in week]
        ctx["recent"] = Sale.objects.select_related("product", "customer")[:8]

        if is_manager(self.request.user):
            from assets.services import attention_items
            from hr.models import Employee, LeaveRequest
            from hr.services import todays_status
            from supply.models import BankAccount, SupplyOrder

            employees = Employee.objects.filter(is_active=True)
            status = todays_status(employees, today)
            ctx["bank_total"] = BankAccount.objects.filter(is_active=True).aggregate(t=Sum("balance"))["t"] or ZERO
            ctx["open_orders"] = SupplyOrder.objects.filter(status__in=["placed", "paid"]).count()
            ctx["staff_total"] = len(status)
            ctx["staff_present"] = sum(1 for s in status.values() if s == "present")
            ctx["pending_leave"] = LeaveRequest.objects.filter(status="pending").count()
            ctx["attention"] = attention_items()[:5]
        return ctx


class About(RoleRequiredMixin, TemplateView):
    """Photos, address and map of the station."""
    template_name = "station/about.html"


# --------------------------------------------------------------------------- sales
class SaleCreate(RoleRequiredMixin, FormView):
    template_name = "station/sale_form.html"
    form_class = forms.SaleForm

    def get_initial(self):
        initial = {}
        if self.request.GET.get("customer"):
            initial["customer"] = self.request.GET["customer"]
        return initial

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["vat_rates"] = {p.pk: str(p.vat_rate) for p in Product.objects.filter(is_active=True)}
        ctx["prices_include_vat"] = settings.PRICES_INCLUDE_VAT
        ctx["open_shift"] = shifts.current_shift()
        ctx["require_shift"] = settings.REQUIRE_OPEN_SHIFT
        ctx["discount_limit"] = None if is_manager(self.request.user) else settings.CASHIER_MAX_DISCOUNT_PERCENT
        ctx["prices"] = {p.pk: str(p.price) for p in Product.objects.filter(is_active=True)}
        ctx["fuel_ids"] = [p.pk for p in Product.objects.filter(is_active=True) if p.is_fuel]
        ctx["pump_products"] = {p.pk: p.tank.product_id for p in Pump.objects.select_related("tank")}
        return ctx

    def form_valid(self, form):
        d = form.cleaned_data
        try:
            sale = services.create_sale(
                product=d["product"], quantity=d["quantity"], payment_method=d["payment_method"],
                cashier=self.request.user, pump=d["pump"], customer=d["customer"],
                vehicle_no=d["vehicle_no"], cylinder_exchange=d["cylinder_exchange"],
                discount=d.get("discount") or 0, discount_reason=d.get("discount_reason") or "",
                max_discount_percent=None if is_manager(self.request.user) else settings.CASHIER_MAX_DISCOUNT_PERCENT)
        except ValidationError as e:
            add_service_error(form, e)
            return self.form_invalid(form)
        messages.success(self.request, f"Sale {sale.invoice_no} recorded.")
        return redirect("sale_detail", pk=sale.pk)


class SaleList(RoleRequiredMixin, ListView):
    template_name = "station/sale_list.html"
    paginate_by = 25

    def get_queryset(self):
        qs = Sale.objects.select_related("product", "customer", "pump", "cashier")
        g = self.request.GET
        if g.get("q"):
            qs = qs.filter(Q(invoice_no__icontains=g["q"]) | Q(vehicle_no__icontains=g["q"]) | Q(customer__name__icontains=g["q"]))
        if g.get("product"):
            qs = qs.filter(product_id=g["product"])
        if g.get("method"):
            qs = qs.filter(payment_method=g["method"])
        if g.get("start"):
            qs = qs.filter(created_at__date__gte=g["start"])
        if g.get("end"):
            qs = qs.filter(created_at__date__lte=g["end"])
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["products"] = Product.objects.all()
        ctx["methods"] = PaymentMethod.choices
        ctx["filters"] = self.request.GET
        params = self.request.GET.copy()
        params.pop("page", None)
        ctx["query"] = params.urlencode()
        ctx["page_total"] = self.get_queryset().filter(is_void=False).aggregate(t=Sum("total"))["t"] or ZERO
        return ctx


class SaleDetail(RoleRequiredMixin, DetailView):
    template_name = "station/sale_detail.html"
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return Sale.objects.select_related("product", "customer", "pump", "tank", "cashier", "voided_by")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["prices_include_vat"] = settings.PRICES_INCLUDE_VAT
        return ctx


class SaleReceipt(RoleRequiredMixin, DetailView):
    """An 80 mm receipt page; add ?print=1 to open the browser's print dialog straight away."""
    template_name = "station/receipt.html"
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return Sale.objects.select_related("product", "customer", "pump", "cashier", "station")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["receipt_text"] = receipt.render_text(self.object)
        ctx["auto_print"] = self.request.GET.get("print") == "1"
        return ctx


class SaleReceiptEscpos(RoleRequiredMixin, View):
    """The receipt as ESC/POS bytes, for a USB or Bluetooth thermal printer (or to inspect)."""

    def get(self, request, pk):
        sale = get_object_or_404(Sale.objects.select_related("product", "customer", "pump", "cashier", "station"), pk=pk)
        response = HttpResponse(receipt.escpos_bytes(sale), content_type="application/octet-stream")
        response["Content-Disposition"] = f'attachment; filename="{sale.invoice_no}.escpos"'
        return response


class SalePrint(RoleRequiredMixin, View):
    http_method_names = ["post"]

    def post(self, request, pk):
        sale = get_object_or_404(Sale.objects.select_related("product", "customer", "pump", "cashier", "station"), pk=pk)
        try:
            receipt.send_to_printer(receipt.escpos_bytes(sale))
            messages.success(request, "Receipt sent to the printer.")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
        return redirect("sale_detail", pk=pk)


class SaleVoid(ManagerRequiredMixin, View):
    http_method_names = ["post"]

    def post(self, request, pk):
        sale = get_object_or_404(Sale, pk=pk)
        try:
            services.void_sale(sale, request.user)
            messages.success(request, f"{sale.invoice_no} voided and stock restored.")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
        return redirect("sale_detail", pk=pk)


# --------------------------------------------------------------------------- purchases & stock
class PurchaseList(ManagerRequiredMixin, ListView):
    template_name = "station/purchase_list.html"
    paginate_by = 25
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return Purchase.objects.select_related("supplier", "product", "tank")


class PurchaseCreate(ManagerRequiredMixin, FormView):
    template_name = "station/purchase_form.html"
    form_class = forms.PurchaseForm
    success_url = reverse_lazy("purchase_list")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["tank_products"] = {t.pk: t.product_id for t in Tank.objects.all()}
        return ctx

    def form_valid(self, form):
        d = form.cleaned_data
        try:
            services.receive_purchase(user=self.request.user, **d)
        except ValidationError as e:
            add_service_error(form, e)
            return self.form_invalid(form)
        messages.success(self.request, "Stock received and added to inventory.")
        return redirect(self.success_url)


class StockOverview(RoleRequiredMixin, TemplateView):
    template_name = "station/stock.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["tanks"] = Tank.objects.select_related("product").prefetch_related("pumps")
        ctx["pumps"] = Pump.objects.select_related("tank__product")
        ctx["lpg"] = Product.objects.filter(category=Product.Category.LPG)
        ctx["adjustments"] = StockAdjustment.objects.select_related("product", "tank")[:15]
        return ctx


class AdjustmentCreate(ManagerRequiredMixin, FormView):
    template_name = "station/form.html"
    form_class = forms.AdjustmentForm
    extra_context = {"title": "Stock adjustment", "cancel_url": reverse_lazy("stock"), "submit": "Apply adjustment"}

    def form_valid(self, form):
        d = form.cleaned_data
        try:
            services.adjust_stock(user=self.request.user, **d)
        except ValidationError as e:
            add_service_error(form, e)
            return self.form_invalid(form)
        messages.success(self.request, "Stock adjusted.")
        return redirect("stock")


# --------------------------------------------------------------------------- simple CRUD
class CrudMixin(ManagerRequiredMixin):
    template_name = "station/form.html"
    title = ""
    success_url = None

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["title"] = self.title
        ctx["cancel_url"] = self.success_url
        return ctx

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Saved.")
        return response


class ProductList(RoleRequiredMixin, ListView):
    template_name = "station/product_list.html"
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return Product.objects.all()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["changes"] = PriceChange.objects.select_related("product", "changed_by")[:10]
        return ctx


class ProductCreate(CrudMixin, CreateView):
    form_class = forms.ProductForm
    title = "Add product"
    success_url = reverse_lazy("product_list")


class ProductUpdate(CrudMixin, UpdateView):
    form_class = forms.ProductForm
    model = Product
    title = "Edit product"
    success_url = reverse_lazy("product_list")

    def form_valid(self, form):
        new_price = form.cleaned_data["price"]
        form.instance.price = Product.objects.get(pk=form.instance.pk).price  # let set_price log the change
        response = super().form_valid(form)
        services.set_price(self.object, new_price, self.request.user)
        return response


class TankCreate(CrudMixin, CreateView):
    form_class = forms.TankForm
    title = "Add tank"
    success_url = reverse_lazy("stock")


class TankUpdate(CrudMixin, UpdateView):
    form_class = forms.TankForm
    model = Tank
    title = "Edit tank"
    success_url = reverse_lazy("stock")


class PumpCreate(CrudMixin, CreateView):
    form_class = forms.PumpForm
    title = "Add dispenser"
    success_url = reverse_lazy("stock")


class PumpUpdate(CrudMixin, UpdateView):
    form_class = forms.PumpForm
    model = Pump
    title = "Edit dispenser"
    success_url = reverse_lazy("stock")


class CustomerList(RoleRequiredMixin, ListView):
    template_name = "station/customer_list.html"
    paginate_by = 25

    def get_queryset(self):
        qs = Customer.objects.all()
        q = self.request.GET.get("q")
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(phone__icontains=q))
        if self.request.GET.get("due"):
            qs = qs.filter(balance__gt=0)
        return qs.order_by("-balance", "name") if self.request.GET.get("due") else qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["total_due"] = Customer.objects.aggregate(t=Sum("balance"))["t"] or ZERO
        ctx["filters"] = self.request.GET
        return ctx


class CustomerCreate(CrudMixin, CreateView):
    form_class = forms.CustomerForm
    title = "Add customer"
    success_url = reverse_lazy("customer_list")


class CustomerUpdate(CrudMixin, UpdateView):
    form_class = forms.CustomerForm
    model = Customer
    title = "Edit customer"
    success_url = reverse_lazy("customer_list")


class CustomerDetail(RoleRequiredMixin, DetailView):
    template_name = "station/customer_detail.html"
    model = Customer

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["sales"] = self.object.sales.filter(is_void=False).select_related("product")[:30]
        ctx["payments"] = self.object.payments.all()[:30]
        return ctx


class CustomerPay(RoleRequiredMixin, FormView):
    template_name = "station/form.html"
    form_class = forms.PaymentForm

    def dispatch(self, request, *args, **kwargs):
        self.customer = get_object_or_404(Customer, pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["title"] = f"Receive payment - {self.customer.name} (owes {self.customer.balance:.2f})"
        ctx["cancel_url"] = reverse_lazy("customer_detail", args=[self.customer.pk])
        ctx["submit"] = "Record payment"
        return ctx

    def form_valid(self, form):
        try:
            services.record_payment(customer=self.customer, user=self.request.user, **form.cleaned_data)
        except ValidationError as e:
            add_service_error(form, e)
            return self.form_invalid(form)
        messages.success(self.request, "Payment recorded.")
        return redirect("customer_detail", pk=self.customer.pk)


class SupplierList(ManagerRequiredMixin, ListView):
    template_name = "station/supplier_list.html"
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return Supplier.objects.annotate(
            bought=Sum("purchases__total"), owed=Sum(F("purchases__total") - F("purchases__amount_paid")),
            orders=Count("purchases"))


class SupplierCreate(CrudMixin, CreateView):
    form_class = forms.SupplierForm
    title = "Add supplier"
    success_url = reverse_lazy("supplier_list")


class SupplierUpdate(CrudMixin, UpdateView):
    form_class = forms.SupplierForm
    model = Supplier
    title = "Edit supplier"
    success_url = reverse_lazy("supplier_list")


class ExpenseList(ManagerRequiredMixin, ListView):
    template_name = "station/expense_list.html"
    paginate_by = 25
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return Expense.objects.all()

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        month = timezone.localdate().replace(day=1)
        ctx["month_total"] = Expense.objects.filter(date__gte=month).aggregate(t=Sum("amount"))["t"] or ZERO
        return ctx


class ExpenseCreate(CrudMixin, CreateView):
    form_class = forms.ExpenseForm
    title = "Add expense"
    success_url = reverse_lazy("expense_list")

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        return super().form_valid(form)


class ExpenseUpdate(CrudMixin, UpdateView):
    form_class = forms.ExpenseForm
    model = Expense
    title = "Edit expense"
    success_url = reverse_lazy("expense_list")


# --------------------------------------------------------------------------- reports
class Report(ManagerRequiredMixin, TemplateView):
    template_name = "station/report.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        today = timezone.localdate()
        form = forms.DateRangeForm(self.request.GET or {"start": today.replace(day=1), "end": today})
        if not form.is_valid():
            ctx["form"] = form
            return ctx
        start, end = form.cleaned_data["start"], form.cleaned_data["end"]
        sales = valid_sales().filter(created_at__date__range=(start, end))
        revenue = sales.aggregate(t=Sum("total"))["t"] or ZERO
        purchases = Purchase.objects.filter(date__range=(start, end))
        purchase_total = purchases.aggregate(t=Sum("total"))["t"] or ZERO
        expenses = Expense.objects.filter(date__range=(start, end))
        expense_total = expenses.aggregate(t=Sum("amount"))["t"] or ZERO
        ctx.update(
            form=form, start=start, end=end, revenue=revenue, sale_count=sales.count(),
            purchase_total=purchase_total, expense_total=expense_total,
            net=revenue - purchase_total - expense_total,
            by_product=sales.values("product__name", "product__unit").annotate(qty=Sum("quantity"), amount=Sum("total"), n=Count("id")).order_by("-amount"),
            by_method=sales.values("payment_method").annotate(amount=Sum("total")).order_by("-amount"),
            by_day=sales.annotate(day=TruncDate("created_at")).values("day").annotate(amount=Sum("total"), n=Count("id")).order_by("day"),
            by_expense=expenses.values("category").annotate(amount=Sum("amount")).order_by("-amount"),
            collected=CustomerPayment.objects.filter(created_at__date__range=(start, end)).aggregate(t=Sum("amount"))["t"] or ZERO,
            receivable=Customer.objects.aggregate(t=Sum("balance"))["t"] or ZERO,
            supplier_due=purchases.aggregate(t=Sum(F("total") - F("amount_paid")))["t"] or ZERO,
            query=self.request.GET.urlencode() or f"start={start}&end={end}",
        )
        return ctx


class SalesReport(ManagerRequiredMixin, TemplateView):
    """Total sales for one day, month or year, with a chart and comparison to the previous period."""
    template_name = "station/sales_report.html"

    def get_context_data(self, kind, **kwargs):
        if kind not in ("day", "month", "year"):
            raise Http404("Unknown report period.")
        ctx = super().get_context_data(**kwargs)
        today = timezone.localdate()
        w = periods.window(kind, self.request.GET.get("date"), today)
        sales = valid_sales().filter(created_at__date__range=(w["start"], w["end"]))
        prev_sales = valid_sales().filter(created_at__date__range=(w["prev_start"], w["prev_end"]))
        revenue = sales.aggregate(t=Sum("total"))["t"] or ZERO
        prev_revenue = prev_sales.aggregate(t=Sum("total"))["t"] or ZERO

        trunc = {"hour": TruncHour, "day": TruncDay, "month": TruncMonth}[w["unit"]]
        got = {r["bucket"]: r for r in sales.annotate(bucket=trunc("created_at")).values("bucket")
               .annotate(amount=Sum("total"), n=Count("id"))}
        if w["unit"] == "hour":
            keys = [(h, f"{h:02d}:00") for h in range(24)]
            lookup = {b.hour: r for b, r in got.items()}
        elif w["unit"] == "day":
            days = (w["end"] - w["start"]).days + 1
            keys = [(d, f"{d}") for d in range(1, days + 1)]
            lookup = {b.day: r for b, r in got.items()}
        else:
            keys = [(m, calendar.month_abbr[m]) for m in range(1, 13)]
            lookup = {b.month: r for b, r in got.items()}
        series = [(label, lookup.get(k, {}).get("amount") or ZERO, lookup.get(k, {}).get("n", 0)) for k, label in keys]
        peak = max((a for _, a, _ in series), default=ZERO) or 1
        best = max(series, key=lambda s: s[1], default=None)

        change = None
        if prev_revenue:
            change = (revenue - prev_revenue) / prev_revenue * 100
        ctx.update(
            w=w, kind=kind, revenue=revenue, prev_revenue=prev_revenue, change=change, count=sales.count(),
            series=[(label, a, n, int(a / peak * 100)) for label, a, n in series],
            best=best if best and best[1] > 0 else None,
            by_product=sales.values("product__name", "product__unit").annotate(qty=Sum("quantity"), amount=Sum("total"), n=Count("id")).order_by("-amount"),
            by_method=sales.values("payment_method").annotate(amount=Sum("total")).order_by("-amount"),
            voided=Sale.objects.filter(is_void=True, created_at__date__range=(w["start"], w["end"])).count(),
            expenses=Expense.objects.filter(date__range=(w["start"], w["end"])).aggregate(t=Sum("amount"))["t"] or ZERO,
            purchases=Purchase.objects.filter(date__range=(w["start"], w["end"])).aggregate(t=Sum("total"))["t"] or ZERO,
            average=(revenue / sales.count()) if sales.count() else ZERO,
            vat=sales.aggregate(t=Sum("vat_amount"))["t"] or ZERO, discounts=sales.aggregate(t=Sum("discount"))["t"] or ZERO,
        )
        if kind == "day":
            ctx["input_type"], ctx["input_value"] = "date", w["value"]
        elif kind == "month":
            ctx["input_type"], ctx["input_value"] = "month", w["value"]
        else:
            ctx["input_type"], ctx["input_value"] = "number", w["value"]
        return ctx


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SalesExcel(ManagerRequiredMixin, View):
    """Sales workbook for a day, month or year (?date=...) or a custom range (kind "range", ?start=&end=)."""

    def get(self, request, kind):
        today = timezone.localdate()
        if kind == "range":
            form = forms.DateRangeForm(request.GET)
            if not form.is_valid():
                return HttpResponse("Provide valid start and end dates.", status=400)
            window = excel.range_window(form.cleaned_data["start"], form.cleaned_data["end"])
            name = f"sales_{window['start']}_{window['end']}"
        elif kind in ("day", "month", "year"):
            window = periods.window(kind, request.GET.get("date"), today)
            name = f"sales_{kind}_{window['value']}"
        else:
            raise Http404("Unknown report period.")
        sales = Sale.objects.filter(created_at__date__range=(window["start"], window["end"])).select_related(
            "product", "pump", "customer", "cashier").order_by("created_at", "id")
        response = HttpResponse(excel.build_workbook(sales, request.station or Station.default(), window, kind), content_type=XLSX)
        response["Content-Disposition"] = f'attachment; filename="{name}.xlsx"'
        return response


def csv_safe(value):
    """Stop a spreadsheet from running text like =HYPERLINK(...) when it opens a CSV (formula injection)."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", chr(9), chr(13)) else text


class SalesCsv(ManagerRequiredMixin, View):
    def get(self, request):
        form = forms.DateRangeForm(request.GET)
        if not form.is_valid():
            return HttpResponse("Provide valid start and end dates.", status=400)
        start, end = form.cleaned_data["start"], form.cleaned_data["end"]
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="sales_{start}_{end}.csv"'
        out = csv.writer(response)
        out.writerow(["Invoice", "Date", "Product", "Dispenser", "Quantity", "Unit price", "Subtotal", "Discount", "VAT",
                      "Total", "Payment", "Customer", "Vehicle", "Cashier", "Void"])
        qs = Sale.objects.filter(created_at__date__range=(start, end)).select_related("product", "pump", "customer", "cashier")
        for s in qs.order_by("created_at"):
            out.writerow([
                csv_safe(s.invoice_no), timezone.localtime(s.created_at).strftime("%Y-%m-%d %H:%M"), csv_safe(s.product.name),
                csv_safe(s.pump.name if s.pump else ""), s.quantity, s.unit_price, s.subtotal, s.discount, s.vat_amount, s.total,
                s.get_payment_method_display(),
                csv_safe(s.customer.name if s.customer else ""), csv_safe(s.vehicle_no),
                csv_safe(s.cashier.get_username() if s.cashier else ""), "yes" if s.is_void else ""])
        return response
