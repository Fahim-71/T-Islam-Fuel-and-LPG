from datetime import date, time
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from station.models import Expense
from station.tests import Base

from . import services
from .models import Attendance, Employee, LeaveRequest, Payslip

D = Decimal
YEAR, MONTH = 2026, 3  # March 2026: 31 days


def work(emp, day, cin, cout):
    return Attendance.objects.create(employee=emp, date=date(YEAR, MONTH, day), check_in=cin, check_out=cout)


class PayrollTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.emp = Employee.objects.create(name="Rahim", role="attendant", join_date=date(2025, 1, 1),
                                          monthly_salary=D("26000"), shift_hours=D("8"))

    def test_hours_and_overnight_shift(self):
        a = work(self.emp, 1, time(9, 0), time(17, 30))
        self.assertEqual(a.hours, D("8.50"))
        night = work(self.emp, 2, time(22, 0), time(6, 0))
        self.assertEqual(night.hours, D("8.00"))
        self.assertEqual(Attendance(employee=self.emp, date=date(YEAR, MONTH, 3), check_in=time(9)).hours, 0)

    def test_monthly_pay_is_prorated_by_days_worked(self):
        for d in range(1, 14):
            work(self.emp, d, time(9), time(17))
        pay = services.calculate_pay(self.emp, YEAR, MONTH)
        self.assertEqual(pay["days_present"], 13)
        self.assertEqual(pay["base_pay"], D("13000.00"))  # 26000 / 26 * 13
        self.assertEqual(pay["overtime_hours"], D("0.00"))

    def test_full_attendance_is_capped_at_26_days(self):
        for d in range(1, 31):
            work(self.emp, d, time(9), time(17))
        self.assertEqual(services.calculate_pay(self.emp, YEAR, MONTH)["base_pay"], D("26000.00"))

    def test_overtime_paid_at_double_rate(self):
        work(self.emp, 1, time(9), time(19))  # 10h on an 8h shift -> 2h overtime
        pay = services.calculate_pay(self.emp, YEAR, MONTH)
        self.assertEqual(pay["overtime_hours"], D("2.00"))
        self.assertEqual(pay["overtime_pay"], D("500.00"))  # (26000/26/8)=125/h x 2 x 2h

    def test_hourly_worker(self):
        e = Employee.objects.create(name="Jewel", join_date=date(2025, 1, 1), pay_type="hourly", hourly_rate=D("100"), shift_hours=D("8"))
        work(e, 1, time(9), time(19))
        pay = services.calculate_pay(e, YEAR, MONTH)
        self.assertEqual(pay["base_pay"], D("800.00"))
        self.assertEqual(pay["overtime_pay"], D("400.00"))

    def test_paid_leave_counts_unpaid_does_not(self):
        for d in range(1, 11):
            work(self.emp, d, time(9), time(17))
        for kind, start in (("casual", 11), ("unpaid", 14)):
            leave = LeaveRequest.objects.create(employee=self.emp, leave_type=kind, start_date=date(YEAR, MONTH, start), end_date=date(YEAR, MONTH, start + 1))
            services.decide_leave(leave, True, self.manager)
        pay = services.calculate_pay(self.emp, YEAR, MONTH)
        self.assertEqual((pay["paid_leave_days"], pay["unpaid_leave_days"]), (2, 2))
        self.assertEqual(pay["base_pay"], D("12000.00"))  # 10 worked + 2 paid leave = 12 days

    def test_payslip_adjust_and_pay_posts_expense_once(self):
        work(self.emp, 1, time(9), time(17))
        slip = services.generate_payslip(self.emp, YEAR, MONTH)
        services.adjust_payslip(slip, bonus=D("500"), deductions=D("200"))
        slip.refresh_from_db()
        self.assertEqual(slip.net_pay, slip.base_pay + D("300"))
        services.pay_payslip(slip, self.manager)
        expense = Expense.objects.get(category="salary")
        self.assertEqual(expense.amount, slip.net_pay)
        with self.assertRaises(ValidationError):
            services.pay_payslip(slip, self.manager)
        with self.assertRaises(ValidationError):
            services.adjust_payslip(slip, D("1"), D("0"))

    def test_paid_payslip_is_not_recalculated(self):
        work(self.emp, 1, time(9), time(17))
        slip = services.generate_payslip(self.emp, YEAR, MONTH)
        services.pay_payslip(slip, self.manager)
        work(self.emp, 2, time(9), time(17))
        again = services.generate_payslip(self.emp, YEAR, MONTH)
        self.assertEqual(again.net_pay, slip.net_pay)
        self.assertEqual(Payslip.objects.count(), 1)


class LeaveTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.emp = Employee.objects.create(name="Salma", join_date=date(2025, 1, 1), monthly_salary=D("18000"))

    def leave(self, kind, start, end):
        return LeaveRequest.objects.create(employee=self.emp, leave_type=kind, start_date=start, end_date=end)

    def test_quota_is_enforced(self):
        ok = self.leave("casual", date(2026, 5, 1), date(2026, 5, 8))  # 8 of 10 days
        services.decide_leave(ok, True, self.manager)
        self.assertEqual(services.leave_balance(self.emp, 2026)["casual"], (10, 8, 2))
        over = self.leave("casual", date(2026, 6, 1), date(2026, 6, 3))
        with self.assertRaises(ValidationError):
            services.decide_leave(over, True, self.manager)
        over.refresh_from_db()
        self.assertEqual(over.status, "pending")

    def test_unpaid_leave_has_no_quota(self):
        services.decide_leave(self.leave("unpaid", date(2026, 5, 1), date(2026, 5, 30)), True, self.manager)

    def test_overlapping_leave_rejected(self):
        services.decide_leave(self.leave("sick", date(2026, 7, 1), date(2026, 7, 3)), True, self.manager)
        with self.assertRaises(ValidationError):
            services.decide_leave(self.leave("annual", date(2026, 7, 3), date(2026, 7, 4)), True, self.manager)

    def test_decision_is_final(self):
        l = self.leave("sick", date(2026, 7, 1), date(2026, 7, 1))
        services.decide_leave(l, False, self.manager)
        with self.assertRaises(ValidationError):
            services.decide_leave(l, True, self.manager)

    def test_leave_spanning_years_counts_each_year_separately(self):
        services.decide_leave(self.leave("annual", date(2026, 12, 30), date(2027, 1, 2)), True, self.manager)
        self.assertEqual(services.leave_balance(self.emp, 2026)["annual"][1], 2)
        self.assertEqual(services.leave_balance(self.emp, 2027)["annual"][1], 2)


class HrViewTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.emp = Employee.objects.create(name="Kamrul", join_date=date(2025, 1, 1), monthly_salary=D("14000"))

    def test_employee_gets_a_code(self):
        self.assertEqual(self.emp.code, f"EMP-{self.emp.pk:04d}")

    def test_cashier_cannot_see_staff_pages(self):
        self.client.force_login(self.cashier)
        for name in ("employee_list", "attendance", "leave_list", "payroll"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_attendance_sheet_saves_and_clears(self):
        self.client.force_login(self.manager)
        url = reverse("attendance")
        self.client.post(url, {"date": "2026-03-05", f"in_{self.emp.pk}": "08:00", f"out_{self.emp.pk}": "18:00", f"note_{self.emp.pk}": ""})
        a = Attendance.objects.get(employee=self.emp)
        self.assertEqual(a.hours, D("10.00"))
        self.client.post(url, {"date": "2026-03-05", f"in_{self.emp.pk}": "", f"out_{self.emp.pk}": "", f"note_{self.emp.pk}": ""})
        self.assertFalse(Attendance.objects.exists())

    def test_payroll_page_and_generation(self):
        self.client.force_login(self.manager)
        Attendance.objects.create(employee=self.emp, date=date(2026, 3, 2), check_in=time(9), check_out=time(17))
        self.assertEqual(self.client.get(reverse("payroll"), {"year": 2026, "month": 3}).status_code, 200)
        self.client.post(reverse("payroll"), {"year": 2026, "month": 3})
        slip = Payslip.objects.get()
        self.assertEqual(self.client.get(reverse("payslip", args=[slip.pk])).status_code, 200)
        self.client.post(reverse("payslip_pay", args=[slip.pk]))
        slip.refresh_from_db()
        self.assertTrue(slip.is_paid)

    def test_employee_form_validates_pay(self):
        self.client.force_login(self.manager)
        r = self.client.post(reverse("employee_create"), {"name": "X", "role": "cleaner", "join_date": "2026-01-01", "pay_type": "monthly",
                                                           "monthly_salary": "0", "hourly_rate": "0", "shift_hours": "8"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Enter the monthly salary")
