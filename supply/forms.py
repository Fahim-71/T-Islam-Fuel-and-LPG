from django import forms
from django.utils import timezone

from station.forms import BootstrapMixin, date_input
from station.models import CENT, Product, Tank

from .models import BankAccount, BankTransaction, CompanyStock, FuelCompany, SupplyOrder


class BankAccountForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = BankAccount
        fields = ["bank", "account_name", "account_number", "branch", "is_active"]


class BankTransactionForm(BootstrapMixin, forms.Form):
    kind = forms.ChoiceField(choices=[(BankTransaction.Kind.DEPOSIT, "Deposit"), (BankTransaction.Kind.WITHDRAWAL, "Withdrawal")])
    amount = forms.DecimalField(min_value=CENT, max_digits=16, decimal_places=2)
    reference = forms.CharField(max_length=60, required=False)
    note = forms.CharField(max_length=200, required=False)


class CompanyForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = FuelCompany
        fields = ["name", "kind", "depot", "phone", "is_active"]


class CompanyStockForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = CompanyStock
        fields = ["company", "category", "available_qty", "unit_price", "note"]

    def clean(self):
        data = super().clean()
        company, category = data.get("company"), data.get("category")
        if company and category:
            is_lpg = category == Product.Category.LPG
            if is_lpg != (company.kind == FuelCompany.Kind.LPG):
                raise forms.ValidationError(f"{company} is a {company.get_kind_display()} company.")
        return data

    # The view updates an existing (company, product) row instead of failing on duplicates,
    # so skip both the unique-field check and the UniqueConstraint check.
    def validate_unique(self):
        pass

    def validate_constraints(self):
        pass


class AvailabilityForm(BootstrapMixin, forms.Form):
    category = forms.ChoiceField(choices=Product.Category.choices, label="Product")
    quantity = forms.DecimalField(min_value=CENT, max_digits=14, decimal_places=2, label="Quantity needed (litres / cylinders)")


class OrderForm(BootstrapMixin, forms.Form):
    company = forms.ModelChoiceField(FuelCompany.objects.none())
    product = forms.ModelChoiceField(Product.objects.none())
    tank = forms.ModelChoiceField(Tank.objects.none(), required=False, help_text="Fuel only: the tank to unload into.")
    quantity = forms.DecimalField(min_value=CENT, max_digits=14, decimal_places=2)
    bank_account = forms.ModelChoiceField(BankAccount.objects.none(), label="Pay from bank account")
    payment_method = forms.ChoiceField(choices=SupplyOrder.Method.choices)
    expected_delivery = forms.DateField(required=False, widget=date_input(), initial=lambda: timezone.localdate())
    note = forms.CharField(max_length=200, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["company"].queryset = FuelCompany.objects.filter(is_active=True)
        self.fields["product"].queryset = Product.objects.filter(is_active=True)
        self.fields["tank"].queryset = Tank.objects.select_related("product")
        self.fields["bank_account"].queryset = BankAccount.objects.filter(is_active=True).select_related("bank")

    def clean(self):
        data = super().clean()
        product, tank = data.get("product"), data.get("tank")
        if product and product.is_fuel and not tank:
            self.add_error("tank", "Choose the tank to unload into.")
        return data


class PayOrderForm(BootstrapMixin, forms.Form):
    reference = forms.CharField(max_length=60, required=False, label="Bank transaction / cheque / pay-order no.",
                                help_text="Leave empty to generate one.")
