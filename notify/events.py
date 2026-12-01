"""Messages the system sends by itself. Called after a sale or payment has been saved."""
from django.conf import settings

from station.models import CustomerPayment, PaymentMethod, Product, Sale, Tank
from station.tenancy import use_station

from .models import SmsLog
from .services import normalize_bd, send_sms


def _tk(value):
    return f"Tk {value:,.2f}"


def sale_created(sale_id, low_alert=None):
    sale = Sale.all_stations.select_related("product", "customer", "station").get(pk=sale_id)
    with use_station(sale.station):
        customer = sale.customer
        if (settings.SMS_ON_CREDIT_SALE and sale.payment_method == PaymentMethod.CREDIT and customer
                and customer.sms_opt_in and normalize_bd(customer.phone)):
            send_sms(customer.phone, (
                f"{sale.station.name}: {sale.quantity:f} {sale.product.unit} {sale.product.name} on credit, {_tk(sale.total)}. "
                f"Balance due {_tk(customer.balance)}. Inv {sale.invoice_no}."), kind=SmsLog.Kind.CREDIT_SALE, customer=customer)
        if low_alert and settings.SMS_ON_LOW_STOCK:
            kind, pk = low_alert
            item = Tank.all_stations.get(pk=pk) if kind == "tank" else Product.all_stations.get(pk=pk)
            level = item.level if kind == "tank" else item.stock
            unit = "L" if kind == "tank" else "cylinders"
            name = item.name if kind == "product" else f"{item.name} ({item.product.name})"
            for number in settings.SMS_ALERT_NUMBERS:
                send_sms(number, f"LOW STOCK at {sale.station.name}: {name} has {level:,.0f} {unit} left "
                                 f"(alert level {item.reorder_level:,.0f}).", kind=SmsLog.Kind.LOW_STOCK)


def payment_received(payment_id):
    payment = CustomerPayment.all_stations.select_related("customer", "station").get(pk=payment_id)
    customer = payment.customer
    if not (settings.SMS_ON_PAYMENT and customer.sms_opt_in and normalize_bd(customer.phone)):
        return
    with use_station(payment.station):
        send_sms(customer.phone, f"{payment.station.name}: received {_tk(payment.amount)} from you. "
                                 f"Remaining due {_tk(customer.balance)}. Thank you.", kind=SmsLog.Kind.PAYMENT, customer=customer)


def due_reminder(customer, user=None):
    """Manual reminder to one customer. Returns the SmsLog."""
    return send_sms(customer.phone, f"{customer.station.name}: your balance due is {_tk(customer.balance)}. "
                                    "Please pay at your earliest convenience. Thank you.",
                    kind=SmsLog.Kind.REMINDER, customer=customer, user=user)
