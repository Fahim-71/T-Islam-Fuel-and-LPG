from django.urls import path

from . import views

urlpatterns = [
    path("banks/", views.BankAccountList.as_view(), name="bank_list"),
    path("banks/new/", views.BankAccountCreate.as_view(), name="bank_create"),
    path("banks/<int:pk>/", views.BankAccountDetail.as_view(), name="bank_detail"),

    path("companies/", views.CompanyList.as_view(), name="company_list"),
    path("companies/new/", views.CompanyCreate.as_view(), name="company_create"),
    path("companies/stock/", views.CompanyStockEdit.as_view(), name="company_stock"),
    path("availability/", views.Availability.as_view(), name="availability"),

    path("orders/", views.OrderList.as_view(), name="order_list"),
    path("orders/new/", views.OrderCreate.as_view(), name="order_create"),
    path("orders/<int:pk>/", views.OrderDetail.as_view(), name="order_detail"),
    path("orders/<int:pk>/pay/", views.OrderAction.as_view(action="pay"), name="order_pay"),
    path("orders/<int:pk>/deliver/", views.OrderAction.as_view(action="deliver"), name="order_deliver"),
    path("orders/<int:pk>/cancel/", views.OrderAction.as_view(action="cancel"), name="order_cancel"),
]
