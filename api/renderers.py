import decimal

from rest_framework import renderers
from rest_framework.utils import encoders


class _DecimalSafeEncoder(encoders.JSONEncoder):
    """DRF turns a bare Decimal into a float, which loses exactness for money. Send it as a string, as serializers do."""

    def default(self, obj):
        if isinstance(obj, decimal.Decimal):
            return str(obj)
        return super().default(obj)


class JSONRenderer(renderers.JSONRenderer):
    encoder_class = _DecimalSafeEncoder
