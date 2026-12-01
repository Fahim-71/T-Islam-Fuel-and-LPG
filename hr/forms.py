from django import forms

from station.forms import BootstrapMixin, date_input
from station.models import ZERO

from .models import Employee, LeaveRequest


class EmployeeForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Employee
        fields = ["name", "role", "phone", "nid", "address", "emergency_contact", "photo", "join_date", "pay_type",
                  "monthly_salary", "hourly_rate", "shift_hours", "user", "is_active"]
        widgets = {"join_date": date_input()}


class LeaveForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = LeaveRequest
        fields = ["employee", "leave_type", "start_date", "end_date", "reason"]
        widgets = {"start_date": date_input(), "end_date": date_input()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = Employee.objects.filter(is_active=True)


class PayslipAdjustForm(BootstrapMixin, forms.Form):
    bonus = forms.DecimalField(min_value=ZERO, max_digits=12, decimal_places=2, initial=0)
    deductions = forms.DecimalField(min_value=ZERO, max_digits=12, decimal_places=2, initial=0,
                                    help_text="Advance recovered, fines, etc.")
