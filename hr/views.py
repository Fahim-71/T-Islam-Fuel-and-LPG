from datetime import date, datetime

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, TemplateView, UpdateView

from station.permissions import ManagerRequiredMixin

from . import forms, services
from .models import ZERO, Attendance, Employee, LeaveRequest, Payslip


def parse_date(text, default):
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return default


def parse_time(text):
    try:
        return datetime.strptime(text, "%H:%M").time() if text else None
    except ValueError:
        return None


class EmployeeList(ManagerRequiredMixin, ListView):
    template_name = "hr/employee_list.html"

    def get_queryset(self):
        qs = Employee.objects.all()
        return qs if self.request.GET.get("all") else qs.filter(is_active=True)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        today = timezone.localdate()
        status = services.todays_status(ctx["object_list"], today)
        ctx["rows"] = [(e, status[e.pk]) for e in ctx["object_list"]]
        ctx["payroll_total"] = sum((e.monthly_salary for e in ctx["object_list"] if e.pay_type == "monthly"), ZERO)
        ctx["present_count"] = sum(1 for s in status.values() if s == "present")
        ctx["leave_count"] = sum(1 for s in status.values() if s == "leave")
        ctx["show_all"] = bool(self.request.GET.get("all"))
        return ctx


class EmployeeCreate(ManagerRequiredMixin, CreateView):
    template_name = "station/form.html"
    form_class = forms.EmployeeForm
    success_url = reverse_lazy("employee_list")
    extra_context = {"title": "Add employee", "cancel_url": reverse_lazy("employee_list"), "multipart": True}


class EmployeeUpdate(ManagerRequiredMixin, UpdateView):
    template_name = "station/form.html"
    form_class = forms.EmployeeForm
    model = Employee
    success_url = reverse_lazy("employee_list")
    extra_context = {"title": "Edit employee", "cancel_url": reverse_lazy("employee_list"), "multipart": True}


class EmployeeDetail(ManagerRequiredMixin, DetailView):
    template_name = "hr/employee_detail.html"
    model = Employee

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        today = timezone.localdate()
        first = today.replace(day=1)
        recent = self.object.attendance.filter(date__gte=first)
        ctx["attendance"] = recent
        ctx["month_hours"] = sum((a.hours for a in recent), ZERO)
        ctx["month_days"] = recent.filter(check_in__isnull=False).count()
        ctx["balance"] = [(dict(LeaveRequest.Type.choices)[t], *v) for t, v in services.leave_balance(self.object, today.year).items()]
        ctx["leaves"] = self.object.leaves.all()[:10]
        ctx["payslips"] = self.object.payslips.all()[:12]
        ctx["year"] = today.year
        return ctx


class AttendanceDay(ManagerRequiredMixin, TemplateView):
    template_name = "hr/attendance.html"

    def get_day(self):
        return parse_date(self.request.GET.get("date") or self.request.POST.get("date"), timezone.localdate())

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        day = self.get_day()
        marks = {a.employee_id: a for a in Attendance.objects.filter(date=day)}
        employees = Employee.objects.filter(is_active=True, join_date__lte=day)
        status = services.todays_status(employees, day)
        ctx.update(day=day, rows=[(e, marks.get(e.pk), status[e.pk]) for e in employees],
                   prev=day.fromordinal(day.toordinal() - 1), next=day.fromordinal(day.toordinal() + 1))
        return ctx

    def post(self, request):
        day = self.get_day()
        saved = 0
        for e in Employee.objects.filter(is_active=True):
            cin, cout = parse_time(request.POST.get(f"in_{e.pk}")), parse_time(request.POST.get(f"out_{e.pk}"))
            note = request.POST.get(f"note_{e.pk}", "")[:100]
            if cin is None and cout is None and not note:
                Attendance.objects.filter(employee=e, date=day).delete()
                continue
            Attendance.objects.update_or_create(employee=e, date=day, defaults={"check_in": cin, "check_out": cout, "note": note})
            saved += 1
        messages.success(request, f"Attendance saved for {day:%d %b %Y} ({saved} marked).")
        return redirect(f"{reverse('attendance')}?date={day:%Y-%m-%d}")


class LeaveList(ManagerRequiredMixin, ListView):
    template_name = "hr/leave_list.html"
    paginate_by = 25

    def get_queryset(self):
        qs = LeaveRequest.objects.select_related("employee")
        status = self.request.GET.get("status")
        return qs.filter(status=status) if status else qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["current"] = self.request.GET.get("status", "")
        ctx["statuses"] = LeaveRequest.Status.choices
        ctx["query"] = f"status={ctx['current']}" if ctx["current"] else ""
        return ctx


class LeaveCreate(ManagerRequiredMixin, CreateView):
    template_name = "station/form.html"
    form_class = forms.LeaveForm
    success_url = reverse_lazy("leave_list")
    extra_context = {"title": "Request leave", "cancel_url": reverse_lazy("leave_list"), "submit": "Submit request"}


class LeaveDecision(ManagerRequiredMixin, View):
    http_method_names = ["post"]
    approve = True

    def post(self, request, pk):
        leave = get_object_or_404(LeaveRequest, pk=pk)
        try:
            services.decide_leave(leave, self.approve, request.user)
            messages.success(request, f"Leave {'approved' if self.approve else 'rejected'}.")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
        return redirect("leave_list")


class Payroll(ManagerRequiredMixin, TemplateView):
    template_name = "hr/payroll.html"

    def period(self):
        today = timezone.localdate()
        src = self.request.POST or self.request.GET
        try:
            year, month = int(src.get("year", today.year)), int(src.get("month", today.month))
            date(year, month, 1)
        except (TypeError, ValueError):
            year, month = today.year, today.month
        return year, month

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        year, month = self.period()
        slips = {p.employee_id: p for p in Payslip.objects.filter(year=year, month=month)}
        rows = []
        for e in Employee.objects.filter(is_active=True):
            slip = slips.get(e.pk)
            rows.append((e, slip, None if slip else services.calculate_pay(e, year, month)))
        ctx.update(year=year, month=month, period=date(year, month, 1), rows=rows,
                   total=sum((s.net_pay for s in slips.values()), ZERO),
                   unpaid=sum((s.net_pay for s in slips.values() if not s.is_paid), ZERO),
                   years=range(timezone.localdate().year - 3, timezone.localdate().year + 1), months=range(1, 13))
        return ctx

    def post(self, request):
        year, month = self.period()
        count = 0
        for e in Employee.objects.filter(is_active=True):
            services.generate_payslip(e, year, month)
            count += 1
        messages.success(request, f"Payslips calculated for {count} employees.")
        return redirect(f"{reverse('payroll')}?year={year}&month={month}")


class PayslipDetail(ManagerRequiredMixin, DetailView):
    template_name = "hr/payslip.html"
    # Built per request (not at import) so it is limited to the active station.
    def get_queryset(self):
        return Payslip.objects.select_related("employee")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["form"] = kwargs.get("form") or forms.PayslipAdjustForm(initial={"bonus": self.object.bonus, "deductions": self.object.deductions})
        return ctx

    def post(self, request, pk):
        self.object = self.get_object()
        form = forms.PayslipAdjustForm(request.POST)
        if form.is_valid():
            try:
                services.adjust_payslip(self.object, **form.cleaned_data)
                messages.success(request, "Payslip updated.")
                return redirect("payslip", pk=pk)
            except ValidationError as e:
                form.add_error(None, e)
        return self.render_to_response(self.get_context_data(form=form))


class PayslipPay(ManagerRequiredMixin, View):
    http_method_names = ["post"]

    def post(self, request, pk):
        slip = get_object_or_404(Payslip, pk=pk)
        try:
            services.pay_payslip(slip, request.user)
            messages.success(request, "Salary marked as paid and added to expenses.")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages))
        return redirect("payslip", pk=pk)
