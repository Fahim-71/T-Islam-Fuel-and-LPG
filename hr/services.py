"""Attendance, leave balances and payroll rules."""
import calendar
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from station.models import Expense

from .models import LEAVE_QUOTA, ZERO, Attendance, Employee, LeaveRequest, Payslip

CENT = Decimal("0.01")


def q2(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def month_bounds(year, month):
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def leave_balance(employee, year):
    """{type: (quota, used, remaining)} for the paid leave types, counting approved leave in `year`."""
    used = {t: 0 for t in LEAVE_QUOTA}
    for leave in employee.leaves.filter(status=LeaveRequest.Status.APPROVED, leave_type__in=LEAVE_QUOTA):
        used[leave.leave_type] += sum(1 for d in leave.dates() if d.year == year)
    return {t: (q, used[t], q - used[t]) for t, q in LEAVE_QUOTA.items()}


@transaction.atomic
def decide_leave(leave, approve, user):
    leave = LeaveRequest.objects.select_for_update(of=("self",)).select_related("employee").get(pk=leave.pk)
    if leave.status != LeaveRequest.Status.PENDING:
        raise ValidationError("This request has already been decided.")
    if approve:
        overlap = LeaveRequest.objects.filter(employee=leave.employee, status=LeaveRequest.Status.APPROVED,
                                              start_date__lte=leave.end_date, end_date__gte=leave.start_date)
        if overlap.exists():
            raise ValidationError("The employee already has approved leave on some of these dates.")
        if leave.leave_type in LEAVE_QUOTA:
            for year in {d.year for d in leave.dates()}:
                quota, used, remaining = leave_balance(leave.employee, year)[leave.leave_type]
                need = sum(1 for d in leave.dates() if d.year == year)
                if need > remaining:
                    raise ValidationError(
                        f"Only {remaining} {leave.get_leave_type_display().lower()} day(s) left in {year}; "
                        f"{need} requested. Change the type to unpaid leave or shorten the request.")
    leave.status = LeaveRequest.Status.APPROVED if approve else LeaveRequest.Status.REJECTED
    leave.decided_by = user
    leave.decided_at = timezone.now()
    leave.save(update_fields=["status", "decided_by", "decided_at"])
    return leave


def calculate_pay(employee, year, month):
    """Work out one month's pay from attendance and approved leave. Returns a dict of payslip fields."""
    first, last = month_bounds(year, month)
    records = list(Attendance.objects.filter(employee=employee, date__range=(first, last), check_in__isnull=False,
                                             check_out__isnull=False))
    worked_days = {r.date for r in records}
    hours = sum((r.hours for r in records), ZERO)
    shift = Decimal(str(employee.shift_hours))
    overtime = sum((max(ZERO, r.hours - shift) for r in records), ZERO)
    regular = hours - overtime

    paid_leave = unpaid_leave = 0
    for leave in employee.leaves.filter(status=LeaveRequest.Status.APPROVED, start_date__lte=last, end_date__gte=first):
        for d in leave.dates():
            if first <= d <= last and d not in worked_days:
                if leave.is_paid:
                    paid_leave += 1
                else:
                    unpaid_leave += 1

    days_in_pay = settings.WORKING_DAYS_PER_MONTH
    mult = Decimal(settings.OVERTIME_MULTIPLIER)
    if employee.pay_type == Employee.PayType.MONTHLY:
        daily = Decimal(str(employee.monthly_salary)) / days_in_pay
        paid_days = min(days_in_pay, len(worked_days) + paid_leave)
        base = daily * paid_days
        hourly = daily / shift
    else:
        hourly = Decimal(str(employee.hourly_rate))
        base = regular * hourly
    return {
        "days_present": len(worked_days), "paid_leave_days": paid_leave, "unpaid_leave_days": unpaid_leave,
        "hours_worked": q2(hours), "overtime_hours": q2(overtime), "base_pay": q2(base),
        "overtime_pay": q2(overtime * hourly * mult),
    }


@transaction.atomic
def generate_payslip(employee, year, month):
    slip = Payslip.objects.select_for_update().filter(employee=employee, year=year, month=month).first()
    if slip and slip.is_paid:
        return slip  # a paid payslip is final
    fields = calculate_pay(employee, year, month)
    if slip is None:
        slip = Payslip(employee=employee, year=year, month=month)
    for key, value in fields.items():
        setattr(slip, key, value)
    slip.recalc_net()
    slip.save()
    return slip


@transaction.atomic
def adjust_payslip(slip, bonus, deductions):
    slip = Payslip.objects.select_for_update().get(pk=slip.pk)
    if slip.is_paid:
        raise ValidationError("A paid payslip cannot be changed.")
    slip.bonus, slip.deductions = bonus, deductions
    slip.recalc_net()
    slip.save(update_fields=["bonus", "deductions", "net_pay"])
    return slip


@transaction.atomic
def pay_payslip(slip, user):
    """Mark paid and post it to Expenses so reports and the dashboard include the salary."""
    slip = Payslip.objects.select_for_update(of=("self",)).select_related("employee").get(pk=slip.pk)
    if slip.is_paid:
        raise ValidationError("Already paid.")
    if slip.net_pay <= 0:
        raise ValidationError("There is nothing to pay on this payslip.")
    expense = Expense.objects.create(
        category=Expense.Category.SALARY, amount=slip.net_pay, created_by=user,
        note=f"Salary {slip.period:%B %Y} - {slip.employee.name}")
    slip.is_paid, slip.paid_on, slip.expense = True, timezone.localdate(), expense
    slip.save(update_fields=["is_paid", "paid_on", "expense"])
    return slip


def todays_status(employees, day):
    """{employee_id: label} for the dashboard / list: present, on leave, or not marked."""
    marks = {a.employee_id: a for a in Attendance.objects.filter(date=day)}
    on_leave = set(LeaveRequest.objects.filter(status=LeaveRequest.Status.APPROVED, start_date__lte=day, end_date__gte=day)
                   .values_list("employee_id", flat=True))
    out = {}
    for e in employees:
        a = marks.get(e.pk)
        if a and a.check_in:
            out[e.pk] = "present"
        elif e.pk in on_leave:
            out[e.pk] = "leave"
        else:
            out[e.pk] = "none"
    return out
