from django import forms
from django.utils import timezone

from . import models
from .models import Customer, Expense, Product, Pump, PaymentMethod, Station, Supplier, Tank
from .tenancy import NO_ACCESS, current_station


class BootstrapMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                css = "form-check-input"
            elif isinstance(widget, forms.Select):
                css = "form-select"
            else:
                css = "form-control"
            widget.attrs["class"] = f"{widget.attrs.get('class', '')} {css}".strip()


class StationScopedForm:
    """For ModelForms of station-owned models with a per-station unique name.

    `station` is not a form field, so Django would skip the (station, name) uniqueness check and a duplicate name would
    crash on save. Put the station on the instance and keep it in validation so the user gets a normal form error.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.station_id is None:
            station = current_station()
            self.instance.station = Station.default() if station in (None, NO_ACCESS) else station

    def _get_validation_exclusions(self):
        exclude = super()._get_validation_exclusions()
        exclude.discard("station")
        return exclude


def date_input():
    return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class ProductForm(StationScopedForm, BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Product
        fields = ["name", "category", "price", "vat_rate", "stock", "empty_stock", "reorder_level", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            # After creation, stock changes go through purchases / adjustments so they are traceable.
            del self.fields["stock"]
            del self.fields["empty_stock"]
            self.fields["category"].disabled = True


class TankForm(StationScopedForm, BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Tank
        fields = ["name", "product", "capacity", "level", "reorder_level"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = Product.objects.exclude(category=Product.Category.LPG)
        if self.instance.pk:
            self.fields["level"].disabled = True
            self.fields["level"].help_text = "Change the level with a purchase or a stock adjustment."


class PumpForm(StationScopedForm, BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Pump
        fields = ["name", "tank", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tank"].queryset = Tank.objects.select_related("product")  # this station's tanks only


class CustomerForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Customer
        fields = ["name", "phone", "address", "credit_limit", "sms_opt_in", "is_active"]


class SupplierForm(StationScopedForm, BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Supplier
        fields = ["name", "phone", "address"]


class ExpenseForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Expense
        fields = ["date", "category", "amount", "note"]
        widgets = {"date": date_input()}


class SaleForm(BootstrapMixin, forms.Form):
    product = forms.ModelChoiceField(Product.objects.none())
    pump = forms.ModelChoiceField(Pump.objects.none(), required=False, label="Dispenser", help_text="Fuel sales only.")
    quantity = forms.DecimalField(min_value=models.CENT, max_digits=12, decimal_places=2, label="Quantity (litres / cylinders)")
    payment_method = forms.ChoiceField(choices=PaymentMethod.choices, initial=PaymentMethod.CASH)
    customer = forms.ModelChoiceField(Customer.objects.none(), required=False,
                                      help_text="Required for credit sales; optional otherwise.")
    vehicle_no = forms.CharField(max_length=30, required=False, label="Vehicle no.")
    cylinder_exchange = forms.BooleanField(required=False, initial=True, label="Customer returned an empty cylinder (LPG)")
    discount = forms.DecimalField(min_value=0, max_digits=14, decimal_places=2, required=False, initial=0,
                                  label="Discount (amount)", help_text="Leave 0 for none. A reason is required.")
    discount_reason = forms.CharField(max_length=120, required=False, label="Reason for discount")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = Product.objects.filter(is_active=True)
        self.fields["pump"].queryset = Pump.objects.filter(is_active=True, tank__product__is_active=True).select_related("tank__product")
        self.fields["customer"].queryset = Customer.objects.filter(is_active=True)

    def clean(self):
        data = super().clean()
        product, pump = data.get("product"), data.get("pump")
        if product and product.is_fuel:
            if not pump:
                self.add_error("pump", "Choose the dispenser for a fuel sale.")
            elif pump.tank.product_id != product.pk:
                self.add_error("pump", f"{pump.name} dispenses {pump.product}.")
        if data.get("payment_method") == PaymentMethod.CREDIT and not data.get("customer"):
            self.add_error("customer", "Pick a customer for a credit sale.")
        if (data.get("discount") or 0) > 0 and not (data.get("discount_reason") or "").strip():
            self.add_error("discount_reason", "Give a reason for the discount.")
        return data


class PurchaseForm(BootstrapMixin, forms.Form):
    date = forms.DateField(widget=date_input(), initial=timezone.localdate)
    supplier = forms.ModelChoiceField(Supplier.objects.none())
    product = forms.ModelChoiceField(Product.objects.none())
    tank = forms.ModelChoiceField(Tank.objects.none(), required=False, help_text="Fuel only.")
    quantity = forms.DecimalField(min_value=models.CENT, max_digits=12, decimal_places=2)
    unit_cost = forms.DecimalField(min_value=models.CENT, max_digits=10, decimal_places=2, label="Cost per litre / cylinder")
    amount_paid = forms.DecimalField(min_value=0, max_digits=14, decimal_places=2, initial=0)
    reference = forms.CharField(max_length=40, required=False, label="Supplier invoice / challan no.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["supplier"].queryset = Supplier.objects.all()
        self.fields["product"].queryset = Product.objects.filter(is_active=True)
        self.fields["tank"].queryset = Tank.objects.select_related("product")

    def clean(self):
        data = super().clean()
        product, tank = data.get("product"), data.get("tank")
        if product and product.is_fuel and not tank:
            self.add_error("tank", "Choose the tank that received the fuel.")
        return data


class AdjustmentForm(BootstrapMixin, forms.Form):
    product = forms.ModelChoiceField(Product.objects.none())
    tank = forms.ModelChoiceField(Tank.objects.none(), required=False, help_text="Fuel only.")
    quantity = forms.DecimalField(max_digits=12, decimal_places=2, label="Change (+ adds, - removes)")
    reason = forms.CharField(max_length=200)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = Product.objects.filter(is_active=True)
        self.fields["tank"].queryset = Tank.objects.select_related("product")

    def clean(self):
        data = super().clean()
        product, tank = data.get("product"), data.get("tank")
        if product and product.is_fuel and not tank:
            self.add_error("tank", "Choose the tank to adjust.")
        return data


class PaymentForm(BootstrapMixin, forms.Form):
    amount = forms.DecimalField(min_value=models.CENT, max_digits=12, decimal_places=2)
    method = forms.ChoiceField(choices=PaymentMethod.choices[:3])
    note = forms.CharField(max_length=200, required=False)


class DateRangeForm(BootstrapMixin, forms.Form):
    start = forms.DateField(widget=date_input())
    end = forms.DateField(widget=date_input())

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["start"] > data["end"]:
            raise forms.ValidationError("The start date is after the end date.")
        return data
