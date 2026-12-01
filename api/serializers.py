from decimal import Decimal

from rest_framework import serializers

from hr.models import Employee
from station.models import (Customer, MeterReading, PaymentMethod, Product, Pump, Sale, Shift, Station, Tank)
from supply.models import SupplyOrder

# Note: related fields below take a Manager (Product.objects), not a QuerySet, so DRF builds the query per request and
# it is limited to the active station.


class StationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Station
        fields = ["id", "code", "name", "address", "phone"]


class ProductSerializer(serializers.ModelSerializer):
    available = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        model = Product
        fields = ["id", "name", "category", "unit", "price", "vat_rate", "available", "reorder_level", "is_active"]


class TankSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    percent = serializers.IntegerField(read_only=True)
    is_low = serializers.BooleanField(read_only=True)

    class Meta:
        model = Tank
        fields = ["id", "name", "product", "product_name", "capacity", "level", "reorder_level", "percent", "is_low"]


class PumpSerializer(serializers.ModelSerializer):
    product = serializers.IntegerField(source="tank.product_id", read_only=True)

    class Meta:
        model = Pump
        fields = ["id", "name", "tank", "product", "is_active"]


class CustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = ["id", "name", "phone", "address", "credit_limit", "balance", "sms_opt_in", "is_active"]
        read_only_fields = ["balance"]


class SaleSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    cashier_name = serializers.CharField(source="cashier.username", read_only=True, default=None)

    class Meta:
        model = Sale
        fields = ["id", "invoice_no", "created_at", "product", "product_name", "pump", "quantity", "unit_price", "subtotal",
                  "discount", "discount_reason", "vat_rate", "vat_amount", "total", "payment_method", "customer",
                  "vehicle_no", "shift", "cashier_name", "is_void"]


class SaleCreateSerializer(serializers.Serializer):
    product = serializers.PrimaryKeyRelatedField(queryset=Product.objects)
    pump = serializers.PrimaryKeyRelatedField(queryset=Pump.objects, required=False, allow_null=True)
    quantity = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    payment_method = serializers.ChoiceField(choices=PaymentMethod.choices, default=PaymentMethod.CASH)
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects, required=False, allow_null=True)
    vehicle_no = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    cylinder_exchange = serializers.BooleanField(required=False, default=False)
    discount = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0, required=False, default=0)
    discount_reason = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")


class PaymentCreateSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=PaymentMethod.choices[:3], default=PaymentMethod.CASH)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class PriceSerializer(serializers.Serializer):
    price = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))


class ShiftSerializer(serializers.ModelSerializer):
    opened_by_name = serializers.CharField(source="opened_by.username", read_only=True, default=None)
    variance = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    is_open = serializers.BooleanField(read_only=True)

    class Meta:
        model = Shift
        fields = ["id", "opened_by_name", "opened_at", "opening_cash", "closed_at", "expected_cash", "counted_cash",
                  "cash_drop", "variance", "is_open", "note"]


class ShiftOpenSerializer(serializers.Serializer):
    opening_cash = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0, default=0)
    note = serializers.CharField(max_length=250, required=False, allow_blank=True, default="")


class ShiftCloseSerializer(serializers.Serializer):
    counted_cash = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0)
    cash_drop = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0, default=0)
    note = serializers.CharField(max_length=250, required=False, allow_blank=True, default="")


class MeterReadingSerializer(serializers.ModelSerializer):
    pump_name = serializers.CharField(source="pump.name", read_only=True)

    class Meta:
        model = MeterReading
        fields = ["id", "pump", "pump_name", "reading", "taken_at", "is_reset", "shift"]


class MeterReadingInputSerializer(serializers.Serializer):
    pump = serializers.PrimaryKeyRelatedField(queryset=Pump.objects)
    reading = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0)
    is_reset = serializers.BooleanField(required=False, default=False)


class SupplyOrderSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source="company.name", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = SupplyOrder
        fields = ["id", "number", "company", "company_name", "product", "product_name", "quantity", "unit_price", "total",
                  "status", "payment_method", "bank_reference", "expected_delivery", "created_at"]


class EmployeeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Employee
        fields = ["id", "code", "name", "role", "phone", "join_date", "pay_type", "monthly_salary", "hourly_rate",
                  "shift_hours", "is_active"]
