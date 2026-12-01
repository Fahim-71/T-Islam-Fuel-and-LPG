from django.contrib import admin

from . import models

for model in (models.Employee, models.Attendance, models.LeaveRequest, models.Payslip):
    admin.site.register(model)
