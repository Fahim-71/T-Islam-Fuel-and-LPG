from django.urls import path

from . import views

urlpatterns = [
    path("", views.SmsLogList.as_view(), name="sms_log"),
    path("test/", views.SendTest.as_view(), name="sms_test"),
    path("remind/<int:pk>/", views.RemindCustomer.as_view(), name="sms_remind"),
    path("remind-all/", views.RemindAll.as_view(), name="sms_remind_all"),
]
