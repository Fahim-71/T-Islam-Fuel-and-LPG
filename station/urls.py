from django.contrib.auth import views as auth_views
from django.urls import path

from . import views, views_shifts, views_stations

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(template_name="station/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password/", auth_views.PasswordChangeView.as_view(
        template_name="station/form.html", success_url="/",
        extra_context={"title": "Change password", "cancel_url": "/", "submit": "Change password"}),
        name="password_change"),

    path("", views.Dashboard.as_view(), name="dashboard"),
    path("about/", views.About.as_view(), name="about"),

    path("sales/", views.SaleList.as_view(), name="sale_list"),
    path("sales/new/", views.SaleCreate.as_view(), name="sale_create"),
    path("sales/<int:pk>/", views.SaleDetail.as_view(), name="sale_detail"),
    path("sales/<int:pk>/void/", views.SaleVoid.as_view(), name="sale_void"),
    path("sales/<int:pk>/receipt/", views.SaleReceipt.as_view(), name="sale_receipt"),
    path("sales/<int:pk>/receipt.escpos", views.SaleReceiptEscpos.as_view(), name="sale_receipt_escpos"),
    path("sales/<int:pk>/print/", views.SalePrint.as_view(), name="sale_print"),

    path("shifts/", views_shifts.ShiftList.as_view(), name="shift_list"),
    path("shifts/open/", views_shifts.ShiftOpen.as_view(), name="shift_open"),
    path("shifts/current/", views_shifts.ShiftCurrent.as_view(), name="shift_current"),
    path("shifts/<int:pk>/", views_shifts.ShiftDetail.as_view(), name="shift_detail"),
    path("meters/", views_shifts.Meters.as_view(), name="meters"),

    path("stations/", views_stations.StationList.as_view(), name="station_list"),
    path("stations/new/", views_stations.StationCreate.as_view(), name="station_create"),
    path("stations/<int:pk>/edit/", views_stations.StationUpdate.as_view(), name="station_update"),
    path("stations/switch/", views_stations.SwitchStation.as_view(), name="station_switch"),
    path("stations/overview/", views_stations.Overview.as_view(), name="station_overview"),

    path("purchases/", views.PurchaseList.as_view(), name="purchase_list"),
    path("purchases/new/", views.PurchaseCreate.as_view(), name="purchase_create"),

    path("stock/", views.StockOverview.as_view(), name="stock"),
    path("stock/adjust/", views.AdjustmentCreate.as_view(), name="adjustment_create"),
    path("tanks/new/", views.TankCreate.as_view(), name="tank_create"),
    path("tanks/<int:pk>/edit/", views.TankUpdate.as_view(), name="tank_update"),
    path("pumps/new/", views.PumpCreate.as_view(), name="pump_create"),
    path("pumps/<int:pk>/edit/", views.PumpUpdate.as_view(), name="pump_update"),

    path("products/", views.ProductList.as_view(), name="product_list"),
    path("products/new/", views.ProductCreate.as_view(), name="product_create"),
    path("products/<int:pk>/edit/", views.ProductUpdate.as_view(), name="product_update"),

    path("customers/", views.CustomerList.as_view(), name="customer_list"),
    path("customers/new/", views.CustomerCreate.as_view(), name="customer_create"),
    path("customers/<int:pk>/", views.CustomerDetail.as_view(), name="customer_detail"),
    path("customers/<int:pk>/edit/", views.CustomerUpdate.as_view(), name="customer_update"),
    path("customers/<int:pk>/pay/", views.CustomerPay.as_view(), name="customer_pay"),

    path("suppliers/", views.SupplierList.as_view(), name="supplier_list"),
    path("suppliers/new/", views.SupplierCreate.as_view(), name="supplier_create"),
    path("suppliers/<int:pk>/edit/", views.SupplierUpdate.as_view(), name="supplier_update"),

    path("expenses/", views.ExpenseList.as_view(), name="expense_list"),
    path("expenses/new/", views.ExpenseCreate.as_view(), name="expense_create"),
    path("expenses/<int:pk>/edit/", views.ExpenseUpdate.as_view(), name="expense_update"),

    path("reports/", views.Report.as_view(), name="report"),
    path("reports/sales/<str:kind>/", views.SalesReport.as_view(), name="sales_report"),
    path("reports/sales/<str:kind>/excel/", views.SalesExcel.as_view(), name="sales_excel"),
    path("reports/sales.csv", views.SalesCsv.as_view(), name="sales_csv"),
]
