"""Sales workbooks (.xlsx) for a day, a month, a year or any date range.

Layout
- "Sales"      one row per sale (voided sales are kept but marked VOID).
- "Summary"    totals, payment methods and products, written as Excel formulas over the Sales sheet.
- "By hour" / "By day" / "By month"   the breakdown that fits the period, also formulas, with a chart.

Because the figures are formulas, the workbook can be used for calculation: filter or edit the Sales rows, add rows, and
Summary and the breakdowns recalculate. Voided sales are left out of every total.

Text from the database (customer names, vehicle numbers...) is written as plain text so that a value such as
=HYPERLINK(...) can never run as a formula when the file is opened.
"""
import io
import re
from datetime import date, timedelta

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .models import PaymentMethod

NAVY, AMBER, LIGHT = "0B1F3A", "F59E0B", "F1F5F9"
HEADER_FILL = PatternFill("solid", fgColor=NAVY)
HEADER_FONT = Font(bold=True, color="FFFFFF")
KEY_FILL = PatternFill("solid", fgColor=LIGHT)
THIN = Side(style="thin", color="CBD5E1")
MONEY, QTY, DATE_FMT = "#,##0.00", "#,##0.00", "dd-mmm-yyyy"

SALES_COLUMNS = [  # (header, width)
    ("Invoice", 16), ("Date", 13), ("Time", 8), ("Hour", 6), ("Product", 18), ("Dispenser", 11), ("Quantity", 11), ("Unit", 6),
    ("Unit price", 12), ("Subtotal", 13), ("Discount", 11), ("VAT", 11), ("Total", 14), ("Payment", 18), ("Customer", 22),
    ("Vehicle", 13), ("Cashier", 12), ("Status", 9)]
COL = {name: get_column_letter(i) for i, (name, _) in enumerate(SALES_COLUMNS, start=1)}
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _col(name):
    """Whole-column reference into the Sales sheet, e.g. Sales!$M:$M."""
    letter = COL[name]
    return f"Sales!${letter}:${letter}"


def put_text(ws, row, column, value, **style):
    """Write text as a string no matter what it starts with (so '=...' is never a formula)."""
    cell = ws.cell(row=row, column=column, value=_CONTROL.sub("", str(value or "")))
    cell.data_type = "s"
    for key, val in style.items():
        setattr(cell, key, val)
    return cell


def _header(ws, row, labels, widths=None):
    for i, label in enumerate(labels, start=1):
        cell = ws.cell(row=row, column=i, value=label)
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        if widths:
            ws.column_dimensions[get_column_letter(i)].width = widths[i - 1]


def _sales_sheet(wb, sales):
    ws = wb.active
    ws.title = "Sales"
    _header(ws, 1, [h for h, _ in SALES_COLUMNS], [w for _, w in SALES_COLUMNS])
    ws.freeze_panes = "A2"
    row = 1
    for s in sales:
        row += 1
        local = timezone.localtime(s.created_at)
        put_text(ws, row, 1, s.invoice_no)
        ws.cell(row=row, column=2, value=local.date()).number_format = DATE_FMT
        put_text(ws, row, 3, f"{local:%H:%M}")
        ws.cell(row=row, column=4, value=local.hour)
        put_text(ws, row, 5, s.product.name)
        put_text(ws, row, 6, s.pump.name if s.pump else "")
        ws.cell(row=row, column=7, value=float(s.quantity)).number_format = QTY
        put_text(ws, row, 8, s.product.unit)
        for column, value in ((9, s.unit_price), (10, s.subtotal), (11, s.discount), (12, s.vat_amount), (13, s.total)):
            ws.cell(row=row, column=column, value=float(value)).number_format = MONEY
        put_text(ws, row, 14, s.get_payment_method_display())
        put_text(ws, row, 15, s.customer.name if s.customer else "")
        put_text(ws, row, 16, s.vehicle_no)
        put_text(ws, row, 17, s.cashier.get_username() if s.cashier else "")
        put_text(ws, row, 18, "VOID" if s.is_void else "OK")
    ws.auto_filter.ref = f"A1:{get_column_letter(len(SALES_COLUMNS))}{max(row, 2)}"
    return row


def _label(ws, row, text, bold=False):
    cell = put_text(ws, row, 1, text)
    cell.font = Font(bold=bold)
    return cell


def _summary_sheet(wb, station, window, products):
    ws = wb.create_sheet("Summary", 0)
    ws.column_dimensions["A"].width = 30
    for letter in "BCD":
        ws.column_dimensions[letter].width = 18
    title = put_text(ws, 1, 1, station.name)
    title.font = Font(bold=True, size=15, color=NAVY)
    put_text(ws, 2, 1, f"Sales report: {window['label']}").font = Font(bold=True, size=12)
    put_text(ws, 3, 1, f"Created {timezone.localtime():%d %b %Y %H:%M}. Voided sales are excluded from every total.").font = Font(italic=True, color="64748B")

    ok = f'{_col("Status")},"OK"'
    key = [
        ("Total sales", f"=SUMIFS({_col('Total')},{ok})", MONEY),
        ("Number of sales", f"=COUNTIFS({ok})", "0"),
        ("Average sale", "=IFERROR(B5/B6,0)", MONEY),
        ("VAT in these sales", f"=SUMIFS({_col('VAT')},{ok})", MONEY),
        ("Discounts given", f"=SUMIFS({_col('Discount')},{ok})", MONEY),
        ("Voided sales (count)", f'=COUNTIFS({_col("Status")},"VOID")', "0"),
    ]
    for i, (label, formula, fmt) in enumerate(key, start=5):
        _label(ws, i, label, bold=True).fill = KEY_FILL
        cell = ws.cell(row=i, column=2, value=formula)
        cell.number_format, cell.font, cell.fill = fmt, Font(bold=True, size=12), KEY_FILL

    r = 5 + len(key) + 1
    _header(ws, r, ["By payment method", "Sales", "Amount"])
    first = r + 1
    for method in PaymentMethod.choices:
        r += 1
        put_text(ws, r, 1, method[1])
        ws.cell(row=r, column=2, value=f'=COUNTIFS({_col("Payment")},A{r},{ok})')
        ws.cell(row=r, column=3, value=f'=SUMIFS({_col("Total")},{_col("Payment")},A{r},{ok})').number_format = MONEY
    r += 1
    _label(ws, r, "Total", bold=True)
    ws.cell(row=r, column=2, value=f"=SUM(B{first}:B{r - 1})").font = Font(bold=True)
    c = ws.cell(row=r, column=3, value=f"=SUM(C{first}:C{r - 1})")
    c.number_format, c.font = MONEY, Font(bold=True)

    r += 2
    _header(ws, r, ["By product", "Sales", "Quantity", "Amount"])
    first = r + 1
    for name in products:
        r += 1
        put_text(ws, r, 1, name)
        ws.cell(row=r, column=2, value=f'=COUNTIFS({_col("Product")},A{r},{ok})')
        ws.cell(row=r, column=3, value=f'=SUMIFS({_col("Quantity")},{_col("Product")},A{r},{ok})').number_format = QTY
        ws.cell(row=r, column=4, value=f'=SUMIFS({_col("Total")},{_col("Product")},A{r},{ok})').number_format = MONEY
    if products:
        r += 1
        _label(ws, r, "Total", bold=True)
        ws.cell(row=r, column=2, value=f"=SUM(B{first}:B{r - 1})").font = Font(bold=True)
        for column, fmt in ((3, QTY), (4, MONEY)):
            letter = get_column_letter(column)
            cell = ws.cell(row=r, column=column, value=f"=SUM({letter}{first}:{letter}{r - 1})")
            cell.number_format, cell.font = fmt, Font(bold=True)

    r += 2
    note = put_text(ws, r, 1, "Every figure here is a formula over the Sales sheet. Filter, edit or add rows there and these "
                              "totals recalculate. Product names and payment labels must match the Sales sheet exactly.")
    note.font, note.alignment = Font(italic=True, color="64748B"), Alignment(wrap_text=True, vertical="top")
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=4)
    ws.row_dimensions[r].height = 48
    return ws


def _breakdown_sheet(wb, title, labels, match, label_format=None):
    """One row per hour / day / month with count and total as formulas. `match(row)` builds the criteria for Sales."""
    ws = wb.create_sheet(title)
    _header(ws, 1, [title.replace("By ", "").capitalize(), "Sales", "Amount", "Quantity"], [16, 10, 16, 14])
    ok = f'{_col("Status")},"OK"'
    for i, label in enumerate(labels, start=2):
        cell = ws.cell(row=i, column=1, value=label)
        if label_format:
            cell.number_format = label_format
        criteria = match(i)
        ws.cell(row=i, column=2, value=f"=COUNTIFS({criteria},{ok})")
        ws.cell(row=i, column=3, value=f'=SUMIFS({_col("Total")},{criteria},{ok})').number_format = MONEY
        ws.cell(row=i, column=4, value=f'=SUMIFS({_col("Quantity")},{criteria},{ok})').number_format = QTY
    last = len(labels) + 1
    total = last + 1
    _label(ws, total, "Total", bold=True)
    for column, fmt in ((2, "0"), (3, MONEY), (4, QTY)):
        letter = get_column_letter(column)
        cell = ws.cell(row=total, column=column, value=f"=SUM({letter}2:{letter}{last})")
        cell.number_format, cell.font = fmt, Font(bold=True)
    ws.freeze_panes = "A2"
    chart = BarChart()
    chart.type, chart.style, chart.height, chart.width = "col", 10, 8, 22
    chart.title, chart.legend = f"Sales amount {title.lower()}", None
    chart.add_data(Reference(ws, min_col=3, min_row=1, max_row=last), titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=1, min_row=2, max_row=last))
    ws.add_chart(chart, "F2")
    return ws


def build_workbook(sales, station, window, kind):
    """`sales`: a queryset or list of Sale rows (voided included). `window`: dict with start, end, label.
    `kind`: day | month | year | range. Returns the .xlsx file as bytes."""
    sales = list(sales)
    wb = Workbook()
    _sales_sheet(wb, sales)
    products = sorted({s.product.name for s in sales})
    _summary_sheet(wb, station, window, products)

    start, end = window["start"], window["end"]
    date_match = lambda row: f'{_col("Date")},A{row}'  # noqa: E731
    if kind == "day":
        _breakdown_sheet(wb, "By hour", list(range(24)), lambda row: f'{_col("Hour")},A{row}')
    if kind in ("month", "range", "year"):
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        if kind == "year":
            months = [date(start.year, m, 1) for m in range(1, 13)]
            _breakdown_sheet(wb, "By month", months,
                             lambda row: f'{_col("Date")},">="&A{row},{_col("Date")},"<="&EOMONTH(A{row},0)', label_format="mmm yyyy")
        _breakdown_sheet(wb, "By day", days, date_match, label_format="ddd dd-mmm-yyyy")
    wb.move_sheet("Sales", offset=len(wb.sheetnames))  # raw rows last
    wb.active = 0
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def range_window(start, end):
    return {"start": start, "end": end, "label": f"{start:%d %b %Y} to {end:%d %b %Y}"}
