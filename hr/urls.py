from django.urls import path

from . import views

urlpatterns = [
    path("employees/", views.EmployeeList.as_view(), name="employee_list"),
    path("employees/new/", views.EmployeeCreate.as_view(), name="employee_create"),
    path("employees/<int:pk>/", views.EmployeeDetail.as_view(), name="employee_detail"),
    path("employees/<int:pk>/edit/", views.EmployeeUpdate.as_view(), name="employee_update"),

    path("attendance/", views.AttendanceDay.as_view(), name="attendance"),

    path("leave/", views.LeaveList.as_view(), name="leave_list"),
    path("leave/new/", views.LeaveCreate.as_view(), name="leave_create"),
    path("leave/<int:pk>/approve/", views.LeaveDecision.as_view(approve=True), name="leave_approve"),
    path("leave/<int:pk>/reject/", views.LeaveDecision.as_view(approve=False), name="leave_reject"),

    path("payroll/", views.Payroll.as_view(), name="payroll"),
    path("payroll/<int:pk>/", views.PayslipDetail.as_view(), name="payslip"),
    path("payroll/<int:pk>/pay/", views.PayslipPay.as_view(), name="payslip_pay"),
]
