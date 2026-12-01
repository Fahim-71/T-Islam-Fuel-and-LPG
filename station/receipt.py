"""Receipts for thermal printers.

One layout, three outputs: plain text (shown on the print page), ESC/POS bytes (download or sent straight to a network
printer on port 9100), all built from the same lines so they always agree.

Thermal printers use a limited character set, so text is converted to plain ASCII ("Tk" instead of the taka sign).
"""
import socket
import textwrap
import unicodedata

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone

ESC, GS = b"\x1b", b"\x1d"


def ascii_text(value):
    value = str(value).replace("৳", "Tk ")
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")


def _money(value):
    return f"{value:,.2f}"


def _qty(value):
    text = f"{value:,.2f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _row(left, right, width):
    left, right = ascii_text(left), ascii_text(right)
    room = width - len(right) - 1
    if len(left) > room:
        left = left[:max(room, 1)]
    return left + " " * (width - len(left) - len(right)) + right


def receipt_lines(sale, width=None):
    """List of (text, style) where style is "" | "center" | "bold" | "title" | "rule"."""
    width = width or settings.RECEIPT_WIDTH
    st = sale.station
    out = []

    def centered(text, style="center"):
        for part in textwrap.wrap(ascii_text(text), width) or [""]:
            out.append((part, style))

    centered(st.name, "title")
    if st.address:
        centered(st.address)
    if st.phone:
        centered(f"Tel: {st.phone}")
    if st.bin_number:
        centered(f"BIN: {st.bin_number}")
    out.append(("-" * width, "rule"))
    out.append((_row(f"Invoice {sale.invoice_no}", "", width), ""))
    out.append((_row(timezone.localtime(sale.created_at).strftime("%d-%m-%Y %H:%M"), f"By {sale.cashier.get_username() if sale.cashier else '-'}", width), ""))
    if sale.customer:
        out.append((_row("Customer", sale.customer.name, width), ""))
    if sale.vehicle_no:
        out.append((_row("Vehicle", sale.vehicle_no, width), ""))
    out.append(("-" * width, "rule"))
    out.append((ascii_text(sale.product.name), "bold"))
    out.append((_row(f"  {_qty(sale.quantity)} {sale.product.unit} x {_money(sale.unit_price)}", _money(sale.subtotal), width), ""))
    if sale.pump:
        out.append((f"  Dispenser: {ascii_text(sale.pump.name)}", ""))
    if sale.discount:
        out.append((_row("Discount", f"-{_money(sale.discount)}", width), ""))
        if sale.discount_reason:
            out.append((f"  ({ascii_text(sale.discount_reason)})", ""))
    if sale.vat_rate:
        label = f"VAT {_qty(sale.vat_rate)}%" + (" (incl.)" if settings.PRICES_INCLUDE_VAT else "")
        out.append((_row(label, _money(sale.vat_amount), width), ""))
    out.append(("-" * width, "rule"))
    out.append((_row("TOTAL", f"Tk {_money(sale.total)}", width), "bold"))
    out.append((_row("Paid by", sale.get_payment_method_display(), width), ""))
    if sale.is_void:
        centered("*** VOID ***", "bold")
    out.append(("", ""))
    if st.receipt_footer:
        centered(st.receipt_footer)
    return out


def render_text(sale, width=None):
    return "\n".join(text for text, _ in receipt_lines(sale, width))


def escpos_bytes(sale, width=None):
    width = width or settings.RECEIPT_WIDTH
    data = bytearray(ESC + b"@")  # initialise
    for text, style in receipt_lines(sale, width):
        if style in ("center", "title"):
            data += ESC + b"a\x01"
        else:
            data += ESC + b"a\x00"
        if style == "title":
            data += ESC + b"E\x01" + GS + b"!\x11"  # bold, double width and height
        elif style == "bold":
            data += ESC + b"E\x01"
        data += text.encode("ascii", "replace") + b"\n"
        if style in ("title", "bold"):
            data += ESC + b"E\x00" + GS + b"!\x00"
    data += ESC + b"a\x00" + ESC + b"d\x04"  # feed 4 lines
    data += GS + b"V\x42\x00"  # feed to cutting position and cut
    return bytes(data)


def send_to_printer(data, host=None, port=None, timeout=5):
    host = host or settings.RECEIPT_PRINTER_HOST
    port = port or settings.RECEIPT_PRINTER_PORT
    if not host:
        raise ValidationError("No receipt printer is set up. Set RECEIPT_PRINTER_HOST to the printer's IP address.")
    try:
        with socket.create_connection((host, port), timeout=timeout) as conn:
            conn.sendall(data)
    except OSError as e:
        raise ValidationError(f"Could not reach the printer at {host}:{port} ({e.__class__.__name__}).")
