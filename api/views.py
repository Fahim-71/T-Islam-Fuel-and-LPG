"""REST API (JSON). Same rules as the web app: the same roles, the same station scoping, and every stock or money change
goes through the same service functions, so the API cannot do anything the screens cannot.

Choose the station with the `X-Station: <code>` header (or `?station=<code>`); without it the first station you may use is
taken. Sign in with `Authorization: Token <key>` (get a key from POST /api/v1/auth/token/).
"""
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Sum
from django.utils import timezone
from django.views.generic import TemplateView
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from hr.models import Employee
from station import periods, services, shifts
from station.access import SESSION_KEY, accessible_stations, pick_station
from station.models import (ZERO, Customer, MeterReading, Product, Pump, Sale, Shift, Station, Tank)
from station.permissions import MANAGER, has_role, is_manager
from station.tenancy import reset_current, set_current
from supply import services as supply_services
from supply.models import SupplyOrder

from . import serializers as s
from .permissions import IsManagerRole, IsStaffRole


def q2(value):
    return Decimal(value).quantize(Decimal("0.01"))


def as_api_error(error):
    """Turn a Django ValidationError from a service into a 400 response body."""
    return serializers.ValidationError(error.messages)


class StationScope:
    """Limit the whole request to one station, chosen after authentication (token logins happen inside DRF)."""

    def dispatch(self, request, *args, **kwargs):
        self._station_token = None
        try:
            return super().dispatch(request, *args, **kwargs)
        finally:
            if self._station_token is not None:
                reset_current(self._station_token)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)  # authenticates, checks permissions and throttles
        stations = list(accessible_stations(request.user))
        wanted = request.headers.get("X-Station") or request.query_params.get("station")
        if wanted:
            chosen = next((st for st in stations if st.code == wanted), None)
            if chosen is None:
                raise PermissionDenied("You do not have access to that station.")
        else:
            chosen = pick_station(stations, wanted_id=request.session.get(SESSION_KEY) if hasattr(request, "session") else None)
        if chosen is None:
            raise PermissionDenied("No station is assigned to this account.")
        request.station = chosen
        self._station_token = set_current(chosen)


class StaffView(StationScope):
    permission_classes = [IsStaffRole]


class ReadOnly(StaffView, viewsets.ReadOnlyModelViewSet):
    """List + retrieve for one model. Subclasses set `model`, `serializer_class` and optionally `select`."""
    model = None
    select = ()

    def get_queryset(self):
        return self.model.objects.select_related(*self.select)


# ---------------------------------------------------------------- reference data
class StationViewSet(StationScope, viewsets.ReadOnlyModelViewSet):
    """Stations you may work on. Use a station's `code` in the X-Station header."""
    serializer_class = s.StationSerializer
    pagination_class = None

    def get_queryset(self):
        return accessible_stations(self.request.user)


class ProductViewSet(ReadOnly):
    model, serializer_class = Product, s.ProductSerializer

    @action(detail=True, methods=["post"], permission_classes=[IsManagerRole])
    def price(self, request, pk=None):
        """Change a product's price (logged in the price history)."""
        product = self.get_object()
        body = s.PriceSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        services.set_price(product, body.validated_data["price"], request.user)
        product.refresh_from_db()
        return Response(s.ProductSerializer(product).data)


class TankViewSet(ReadOnly):
    model, serializer_class, select = Tank, s.TankSerializer, ("product",)


class PumpViewSet(ReadOnly):
    model, serializer_class, select = Pump, s.PumpSerializer, ("tank",)


class CustomerViewSet(StaffView, viewsets.ModelViewSet):
    serializer_class = s.CustomerSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        qs = Customer.objects.all()
        if self.request.query_params.get("owing"):
            qs = qs.filter(balance__gt=0)
        return qs

    def get_permissions(self):
        if self.action in ("create", "partial_update"):
            return [IsManagerRole()]
        return super().get_permissions()

    @action(detail=True, methods=["post"])
    def payments(self, request, pk=None):
        """Record a payment received from the customer against what they owe."""
        customer = self.get_object()
        body = s.PaymentCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            payment = services.record_payment(customer=customer, user=request.user, **body.validated_data)
        except DjangoValidationError as e:
            raise as_api_error(e)
        customer.refresh_from_db()
        return Response({"payment_id": payment.pk, "balance": customer.balance}, status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------- sales
class SaleViewSet(StaffView, mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = s.SaleSerializer

    def get_queryset(self):
        qs = Sale.objects.select_related("product", "cashier")
        q = self.request.query_params
        if q.get("date"):
            qs = qs.filter(created_at__date=q["date"])
        if q.get("start"):
            qs = qs.filter(created_at__date__gte=q["start"])
        if q.get("end"):
            qs = qs.filter(created_at__date__lte=q["end"])
        for field in ("product", "customer", "shift"):
            if q.get(field):
                qs = qs.filter(**{f"{field}_id": q[field]})
        if q.get("payment_method"):
            qs = qs.filter(payment_method=q["payment_method"])
        return qs

    def create(self, request, *args, **kwargs):
        body = s.SaleCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            sale = services.create_sale(
                cashier=request.user, max_discount_percent=None if is_manager(request.user) else settings.CASHIER_MAX_DISCOUNT_PERCENT,
                **body.validated_data)
        except DjangoValidationError as e:
            raise as_api_error(e)
        return Response(s.SaleSerializer(sale).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], permission_classes=[IsManagerRole])
    def void(self, request, pk=None):
        sale = self.get_object()
        try:
            services.void_sale(sale, request.user)
        except DjangoValidationError as e:
            raise as_api_error(e)
        sale.refresh_from_db()
        return Response(s.SaleSerializer(sale).data)


# ---------------------------------------------------------------- shifts and meters
class ShiftViewSet(ReadOnly):
    model, serializer_class, select = Shift, s.ShiftSerializer, ("opened_by",)

    @action(detail=False, methods=["get"])
    def current(self, request):
        shift = shifts.current_shift()
        if shift is None:
            return Response({"detail": "No shift is open."}, status=status.HTTP_404_NOT_FOUND)
        data = s.ShiftSerializer(shift).data
        totals = shifts.summary(shift)
        data["totals"] = {k: totals[k] for k in ("count", "total", "discount", "vat", "cash_sales", "cash_payments", "expected_cash")}
        return Response(data)

    @action(detail=False, methods=["post"])
    def open(self, request):
        body = s.ShiftOpenSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            shift = shifts.open_shift(user=request.user, opening_cash=body.validated_data["opening_cash"], note=body.validated_data["note"])
        except DjangoValidationError as e:
            raise as_api_error(e)
        return Response(s.ShiftSerializer(shift).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"])
    def close(self, request):
        shift = shifts.current_shift()
        if shift is None:
            raise serializers.ValidationError("There is no open shift.")
        body = s.ShiftCloseSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            closed, _ = shifts.close_shift(shift, user=request.user, **body.validated_data)
        except DjangoValidationError as e:
            raise as_api_error(e)
        return Response(s.ShiftSerializer(closed).data)


class MeterReadingViewSet(StaffView, mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = s.MeterReadingSerializer

    def get_queryset(self):
        qs = MeterReading.objects.select_related("pump")
        if self.request.query_params.get("pump"):
            qs = qs.filter(pump_id=self.request.query_params["pump"])
        return qs

    def create(self, request, *args, **kwargs):
        """Send one reading `{pump, reading}` or a list of them. All are saved, or none."""
        many = isinstance(request.data, list)
        body = s.MeterReadingInputSerializer(data=request.data, many=many)
        body.is_valid(raise_exception=True)
        items = body.validated_data if many else [body.validated_data]
        try:
            created = shifts.record_readings(readings=list(items), user=request.user, shift=shifts.current_shift())
        except DjangoValidationError as e:
            raise as_api_error(e)
        return Response(s.MeterReadingSerializer(created, many=True).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get"])
    def reconciliation(self, request):
        """Meter litres vs recorded sales between consecutive readings, newest first."""
        pump = Pump.objects.filter(pk=request.query_params["pump"]).first() if request.query_params.get("pump") else None
        rows = shifts.reconcile(pump=pump, limit=int(request.query_params.get("limit", 60)))
        return Response([{
            "pump": r["pump"].pk, "pump_name": r["pump"].name, "from": r["start"].taken_at, "to": r["end"].taken_at,
            "meter_litres": q2(r["dispensed"]), "sold_litres": q2(r["sold"]), "difference": q2(r["variance"]),
            "percent": q2(r["percent"]), "tolerance": q2(r["tolerance"]), "flagged": r["flagged"]} for r in rows])


# ---------------------------------------------------------------- manager-only
class SupplyOrderViewSet(ReadOnly):
    permission_classes = [IsManagerRole]
    model, serializer_class, select = SupplyOrder, s.SupplyOrderSerializer, ("company", "product")


class EmployeeViewSet(ReadOnly):
    permission_classes = [IsManagerRole]
    model, serializer_class = Employee, s.EmployeeSerializer


class Availability(StationScope, APIView):
    """Which fuel companies can deliver `quantity` of `category` (petrol, octane, diesel, lpg), cheapest first."""
    permission_classes = [IsManagerRole]

    def get(self, request):
        category, quantity = request.query_params.get("category"), request.query_params.get("quantity")
        if category not in dict(Product.Category.choices) or not quantity:
            raise serializers.ValidationError("Give ?category=petrol|octane|diesel|lpg and ?quantity=<number>.")
        try:
            rows = supply_services.find_suppliers(category, quantity)
        except Exception:  # noqa: BLE001 - a malformed number
            raise serializers.ValidationError("quantity must be a number.")
        return Response([{
            "company": r["stock"].company.name, "depot": r["stock"].company.depot, "available": r["stock"].available_qty,
            "unit_price": r["stock"].unit_price, "total": r["total"], "sufficient": r["enough"], "shortfall": r["shortfall"],
            "updated_at": r["stock"].updated_at} for r in rows])


class SalesReport(StationScope, APIView):
    """Totals for a day, month or year: ?period=day|month|year&date=YYYY-MM-DD | YYYY-MM | YYYY"""
    permission_classes = [IsManagerRole]

    def get(self, request):
        kind = request.query_params.get("period", "day")
        if kind not in ("day", "month", "year"):
            raise serializers.ValidationError("period must be day, month or year.")
        w = periods.window(kind, request.query_params.get("date"), timezone.localdate())
        sales = Sale.objects.filter(is_void=False, created_at__date__range=(w["start"], w["end"]))
        totals = sales.aggregate(total=Sum("total"), vat=Sum("vat_amount"), discount=Sum("discount"), count=Count("id"))
        by_product = sales.values("product__name").annotate(quantity=Sum("quantity"), amount=Sum("total")).order_by("-amount")
        by_method = sales.values("payment_method").annotate(amount=Sum("total")).order_by("-amount")
        return Response({
            "period": kind, "start": w["start"], "end": w["end"], "label": w["label"],
            "total": q2(totals["total"] or ZERO), "vat": q2(totals["vat"] or ZERO), "discount": q2(totals["discount"] or ZERO),
            "sales": totals["count"],
            "by_product": [{"product__name": r["product__name"], "quantity": q2(r["quantity"]), "amount": q2(r["amount"])} for r in by_product],
            "by_payment_method": [{"payment_method": r["payment_method"], "amount": q2(r["amount"])} for r in by_method],
        })


# ---------------------------------------------------------------- account and docs
class Me(StationScope, APIView):
    def get(self, request):
        user = request.user
        return Response({
            "username": user.get_username(), "is_owner": user.is_superuser, "is_manager": has_role(user, MANAGER),
            "station": s.StationSerializer(request.station).data,
            "stations": s.StationSerializer(accessible_stations(user), many=True).data,
        })


class TokenView(ObtainAuthToken):
    """Exchange a username and password for an API key. Rate limited."""
    throttle_classes = [AnonRateThrottle]


class Docs(TemplateView):
    template_name = "api/docs.html"
