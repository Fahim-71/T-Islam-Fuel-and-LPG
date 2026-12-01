from django import forms
from django.utils import timezone

from station.forms import BootstrapMixin, date_input

from hr.models import Employee

from .models import Asset, Document, MaintenanceLog


class AssetForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Asset
        fields = ["name", "category", "make", "model_no", "serial_no", "location", "rating", "specs", "installed_on",
                  "warranty_until", "status", "last_service", "service_interval_days", "is_active"]
        widgets = {"installed_on": date_input(), "warranty_until": date_input(), "last_service": date_input(),
                   "specs": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and (self.instance.pump_id or self.instance.tank_id):
            self.fields["category"].disabled = True


class MaintenanceForm(BootstrapMixin, forms.ModelForm):
    record_expense = forms.BooleanField(required=False, initial=True, label="Also record the cost as a maintenance expense")

    class Meta:
        model = MaintenanceLog
        fields = ["date", "kind", "description", "cost", "performed_by"]
        widgets = {"date": date_input()}


class DocumentForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Document
        fields = ["title", "category", "reference_no", "issued_by", "issue_date", "expiry_date", "file", "asset", "employee", "notes"]
        widgets = {"issue_date": date_input(), "expiry_date": date_input()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["asset"].queryset = Asset.objects.all()  # this station's records only
        self.fields["employee"].queryset = Employee.objects.all()

    def clean(self):
        data = super().clean()
        if data.get("issue_date") and data.get("expiry_date") and data["expiry_date"] < data["issue_date"]:
            raise forms.ValidationError("The expiry date is before the issue date.")
        return data
