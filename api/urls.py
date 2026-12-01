from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.include_root_view = False
router.register("stations", views.StationViewSet, basename="api-station")
router.register("products", views.ProductViewSet, basename="api-product")
router.register("tanks", views.TankViewSet, basename="api-tank")
router.register("dispensers", views.PumpViewSet, basename="api-dispenser")
router.register("pumps", views.PumpViewSet, basename="api-pump")  # older name, still works
router.register("customers", views.CustomerViewSet, basename="api-customer")
router.register("sales", views.SaleViewSet, basename="api-sale")
router.register("shifts", views.ShiftViewSet, basename="api-shift")
router.register("meter-readings", views.MeterReadingViewSet, basename="api-meter-reading")
router.register("supply-orders", views.SupplyOrderViewSet, basename="api-supply-order")
router.register("employees", views.EmployeeViewSet, basename="api-employee")

urlpatterns = [
    path("", views.Docs.as_view(), name="api_docs"),
    path("me/", views.Me.as_view(), name="api-me"),
    path("auth/token/", views.TokenView.as_view(), name="api-token"),
    path("availability/", views.Availability.as_view(), name="api-availability"),
    path("reports/sales/", views.SalesReport.as_view(), name="api-sales-report"),
    path("", include(router.urls)),
]
