import io
import re
from datetime import date, datetime, timedelta, timezone as tz
from decimal import Decimal

from django.db.models import Sum
from django.urls import reverse
from openpyxl import load_workbook

from . import services
from .models import Customer, PaymentMethod, Sale
from .tests import Base
from .tests_tenancy import TwoStations

D = Decimal


class MiniSheet:
    """Evaluates just the formula shapes station.excel writes (SUM, SUMIFS, COUNTIFS, IFERROR, EOMONTH), so the tests can
    check the numbers a spreadsheet would show. This checks our formulas' references and criteria, not Excel itself."""

    def __init__(self, wb):
        self.wb = wb

    def value(self, sheet, ref):
        v = self.wb[sheet][ref].value
        if isinstance(v, str) and v.startswith("=") and self.wb[sheet][ref].data_type == "f":
            return self.formula(sheet, v[1:])
        return v

    def column(self, sheet, letter):
        ws = self.wb[sheet]
        return [self.value(sheet, f"{letter}{r}") for r in range(2, ws.max_row + 1)]

    def rng(self, here, text):
        text = text.replace("$", "")
        m = re.fullmatch(r"(?:(\w+)!)?([A-Z]+):([A-Z]+)", text)  # whole column, e.g. Sales!M:M
        if m:
            return self.column(m.group(1) or here, m.group(2))
        m = re.fullmatch(r"(?:(\w+)!)?([A-Z]+)(\d+):([A-Z]+)(\d+)", text)  # block, e.g. B7:B10
        if m:
            sheet, col, r1, _, r2 = m.groups()
            return [self.value(sheet or here, f"{col}{r}") for r in range(int(r1), int(r2) + 1)]
        raise ValueError(text)

    def criterion(self, here, text):
        text = text.strip()
        m = re.fullmatch(r'"(>=|<=)"&(.+)', text)
        if m:
            op, rhs = m.groups()
            bound = self.scalar(here, rhs)
            return (lambda x: x is not None and x >= bound) if op == ">=" else (lambda x: x is not None and x <= bound)
        target = self.scalar(here, text)
        return lambda x: x == target

    def scalar(self, here, text):
        text = text.strip()
        if text.startswith('"') and text.endswith('"'):
            return text[1:-1]
        m = re.fullmatch(r"EOMONTH\(([A-Z]+\d+),0\)", text)
        if m:
            d = self.value(here, m.group(1))
            d = d.date() if isinstance(d, datetime) else d
            last = (date(d.year + (d.month == 12), d.month % 12 + 1, 1) - timedelta(days=1))
            return last
        v = self.value(here, text)
        return v.date() if isinstance(v, datetime) else v

    @staticmethod
    def split(args):
        out, depth, cur = [], 0, ""
        for ch in args:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch == "," and depth == 0:
                out.append(cur)
                cur = ""
            else:
                cur += ch
        return out + [cur]

    def formula(self, here, f):
        m = re.fullmatch(r"(SUMIFS|COUNTIFS|SUM|IFERROR)\((.*)\)", f)
        name, args = m.group(1), self.split(m.group(2))
        if name == "SUM":
            return sum(x or 0 for x in self.rng(here, args[0]))
        if name == "IFERROR":
            a, b = args[0].split("/")
            denominator = self.value(here, b)
            return self.value(here, a) / denominator if denominator else 0
        pairs = args if name == "COUNTIFS" else args[1:]
        masks = []
        for i in range(0, len(pairs), 2):
            values = self.rng(here, pairs[i])
            test = self.criterion(here, pairs[i + 1])
            masks.append([test(v.date() if isinstance(v, datetime) else v) for v in values])
        keep = [all(col) for col in zip(*masks)]
        if name == "COUNTIFS":
            return sum(keep)
        sums = self.rng(here, args[0])
        return sum((s or 0) for s, k in zip(sums, keep) if k)


class ExcelBase(Base):
    def make(self, when, qty="10", method=PaymentMethod.CASH, **kw):
        sale = services.create_sale(product=self.petrol, quantity=D(qty), pump=self.pump, payment_method=method, cashier=self.cashier, **kw)
        Sale.objects.filter(pk=sale.pk).update(created_at=when)
        return sale

    def at(self, y, m, d, h=10):
        return datetime(y, m, d, h, 0, tzinfo=tz.utc)  # 16:00 in Dhaka, same calendar day

    def workbook(self, kind, **params):
        self.client.force_login(self.manager)
        if kind == "range":
            r = self.client.get(reverse("sales_excel", args=["range"]), params)
        else:
            r = self.client.get(reverse("sales_excel", args=[kind]), params)
        self.assertEqual(r.status_code, 200, r.content[:200])
        return r, load_workbook(io.BytesIO(r.content))


class ExcelTests(ExcelBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.credit_customer.credit_limit = D("100000")
        cls.credit_customer.save()

    def setUp(self):
        self.tank.level, self.tank.capacity = D("5000"), D("5000")
        self.tank.save()
        self.s1 = self.make(self.at(2026, 3, 10, 4), "10")                 # 1000, 10:00 Dhaka (UTC+6)
        self.s2 = self.make(self.at(2026, 3, 10, 8), "5", PaymentMethod.CARD)   # 500, 14:00 Dhaka
        self.s3 = self.make(self.at(2026, 3, 20, 5), "20", PaymentMethod.CREDIT, customer=self.credit_customer)  # 2000
        self.s4 = self.make(self.at(2026, 4, 2, 5), "30")                  # 3000, April
        self.voided = self.make(self.at(2026, 3, 10, 6), "50")
        services.void_sale(self.voided, self.manager)

    def test_download_headers(self):
        r, _ = self.workbook("month", date="2026-03")
        self.assertEqual(r["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertEqual(r["Content-Disposition"], 'attachment; filename="sales_month_2026-03.xlsx"')

    def test_sheets_per_period_kind(self):
        names = lambda kind, **p: self.workbook(kind, **p)[1].sheetnames  # noqa: E731
        self.assertEqual(names("day", date="2026-03-10"), ["Summary", "By hour", "Sales"])
        self.assertEqual(names("month", date="2026-03"), ["Summary", "By day", "Sales"])
        self.assertEqual(names("year", date="2026"), ["Summary", "By month", "By day", "Sales"])
        self.assertEqual(names("range", start="2026-03-01", end="2026-03-31"), ["Summary", "By day", "Sales"])

    def test_sales_sheet_has_the_rows_with_real_dates_and_numbers(self):
        _, wb = self.workbook("month", date="2026-03")
        ws = wb["Sales"]
        rows = list(ws.iter_rows(min_row=2, values_only=True))
        self.assertEqual(len(rows), 4)  # three sales + the voided one, all in March
        self.assertEqual([c.value for c in ws[1]][:5], ["Invoice", "Date", "Time", "Hour", "Product"])
        first = rows[0]
        self.assertEqual((first[0], first[1].date() if isinstance(first[1], datetime) else first[1], first[2], first[3]), (self.s1.invoice_no, date(2026, 3, 10), "10:00", 10))  # 04:00 UTC is 10:00 in Dhaka
        self.assertEqual((first[4], first[6], first[12], first[13], first[17]), ("Petrol", 10.0, 1000.0, "Cash", "OK"))
        self.assertEqual([r[17] for r in rows].count("VOID"), 1)
        self.assertEqual(ws.freeze_panes, "A2")

    def test_month_summary_formulas_add_up_to_the_database(self):
        _, wb = self.workbook("month", date="2026-03")
        sheet = MiniSheet(wb)
        db_total = Sale.objects.filter(is_void=False, created_at__month=3).aggregate(t=Sum("total"))["t"]
        self.assertEqual(db_total, D("3500.00"))
        self.assertEqual(sheet.value("Summary", "B5"), 3500.0)          # total sales
        self.assertEqual(sheet.value("Summary", "B6"), 3)               # number of sales (void excluded)
        self.assertAlmostEqual(sheet.value("Summary", "B7"), 3500 / 3)  # average
        self.assertEqual(sheet.value("Summary", "B10"), 1)              # voided count
        ws = wb["Summary"]
        by_method = {ws.cell(row=r, column=1).value: sheet.value("Summary", f"C{r}") for r in range(13, 17)}
        self.assertEqual(by_method, {"Cash": 1000.0, "Card": 500.0, "Mobile banking": 0, "Credit (pay later)": 2000.0})

    def test_daily_breakdown_for_a_month(self):
        _, wb = self.workbook("month", date="2026-03")
        sheet = MiniSheet(wb)
        ws = wb["By day"]
        self.assertEqual(ws.max_row, 31 + 2)  # header + 31 days + total
        day = {ws.cell(row=r, column=1).value.date().day: (sheet.value("By day", f"B{r}"), sheet.value("By day", f"C{r}")) for r in range(2, 33)}
        self.assertEqual(day[10], (2, 1500.0))   # the voided sale on the 10th is not counted
        self.assertEqual(day[20], (1, 2000.0))
        self.assertEqual(day[11], (0, 0))
        self.assertEqual(sheet.value("By day", "C33"), 3500.0)
        self.assertEqual(sheet.value("By day", "B33"), 3)

    def test_hourly_breakdown_for_a_day(self):
        _, wb = self.workbook("day", date="2026-03-10")
        sheet = MiniSheet(wb)
        self.assertEqual(sheet.value("By hour", "C26"), 1500.0)  # total row (24 hours + header + 1)
        self.assertEqual(sheet.value("By hour", "C12"), 1000.0)  # hour 10 is row 2 + 10
        self.assertEqual(sheet.value("By hour", "C16"), 500.0)   # hour 14
        self.assertEqual(sheet.value("By hour", "C13"), 0)
        self.assertEqual(len(wb["By hour"]._charts), 1)

    def test_monthly_and_daily_breakdowns_for_a_year(self):
        _, wb = self.workbook("year", date="2026")
        sheet = MiniSheet(wb)
        ws = wb["By month"]
        self.assertEqual(ws.max_row, 14)
        months = {ws.cell(row=r, column=1).value.month: sheet.value("By month", f"C{r}") for r in range(2, 14)}
        self.assertEqual((months[3], months[4], months[5]), (3500.0, 3000.0, 0))
        self.assertEqual(sheet.value("By month", "C14"), 6500.0)
        self.assertEqual(sheet.value("Summary", "B5"), 6500.0)
        self.assertEqual(wb["By day"].max_row, 365 + 2)

    def test_custom_range_and_validation(self):
        _, wb = self.workbook("range", start="2026-03-15", end="2026-04-05")
        self.assertEqual(MiniSheet(wb).value("Summary", "B5"), 5000.0)  # 2000 + 3000
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("sales_excel", args=["range"]), {"start": "2026-05-01", "end": "2026-04-01"}).status_code, 400)
        self.assertEqual(self.client.get(reverse("sales_excel", args=["week"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("sales_excel", args=["day"]), {"date": "garbage"}).status_code, 200)

    def test_product_table_lists_what_was_sold(self):
        _, wb = self.workbook("month", date="2026-03")
        ws, sheet = wb["Summary"], MiniSheet(wb)
        row = next(r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "Petrol")
        self.assertEqual((sheet.value("Summary", f"B{row}"), sheet.value("Summary", f"C{row}"), sheet.value("Summary", f"D{row}")), (3, 35.0, 3500.0))

    def test_manager_only(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse("sales_excel", args=["month"])).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("sales_excel", args=["month"])).status_code, 302)

    def test_buttons_on_the_report_pages(self):
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse("sales_report", args=["month"]), {"date": "2026-03"}),
                            f'href="{reverse("sales_excel", args=["month"])}?date=2026-03"')
        self.assertContains(self.client.get(reverse("report")), "sales/range/excel/")


class ExcelSafetyTests(ExcelBase):
    def test_text_that_looks_like_a_formula_stays_text(self):
        evil = Customer.objects.create(name='=HYPERLINK("http://evil.example","click")', credit_limit=0)
        self.make(self.at(2026, 3, 10), "1", customer=evil, vehicle_no="+CMD|calc")
        _, wb = self.workbook("month", date="2026-03")
        ws = wb["Sales"]
        name_cell, vehicle_cell = ws["O2"], ws["P2"]
        for cell in (name_cell, vehicle_cell):
            self.assertEqual(cell.data_type, "s", cell.value)
        self.assertTrue(name_cell.value.startswith("=HYPERLINK"))
        # and in the raw file there is no <f> formula element for that cell
        import zipfile
        r, _ = self.workbook("month", date="2026-03")
        xml = zipfile.ZipFile(io.BytesIO(r.content)).read("xl/worksheets/sheet3.xml").decode()
        self.assertNotIn("<f>HYPERLINK", xml)

    def test_csv_export_guards_against_formula_injection_too(self):
        evil = Customer.objects.create(name="=1+1", credit_limit=0)
        self.make(self.at(2026, 3, 10), "1", customer=evil, vehicle_no="@SUM(1)")
        self.client.force_login(self.manager)
        r = self.client.get(reverse("sales_csv"), {"start": "2026-03-01", "end": "2026-03-31"})
        body = r.content.decode()
        self.assertIn("'=1+1", body)
        self.assertIn("'@SUM(1)", body)

    def test_control_characters_do_not_break_the_file(self):
        evil = Customer.objects.create(name="Bad\x00Name\x07", credit_limit=0)
        self.make(self.at(2026, 3, 10), "1", customer=evil)
        _, wb = self.workbook("month", date="2026-03")
        self.assertEqual(wb["Sales"]["O2"].value, "BadName")

    def test_only_the_active_station_is_exported(self):
        pass  # covered below with two stations


class ExcelStationTests(TwoStations):
    def test_workbook_contains_only_the_active_stations_sales(self):
        self.client.force_login(self.manager)
        r = self.client.get(reverse("sales_excel", args=["year"]), {"date": str(self.b_sale.created_at.year)})
        wb = load_workbook(io.BytesIO(r.content))
        everything = " ".join(str(c.value) for row in wb["Sales"].iter_rows() for c in row if c.value is not None)
        self.assertNotIn("ZZB", everything)
        self.assertNotIn(self.b_sale.invoice_no, everything)
        self.assertIn(self.main.name, str(wb["Summary"]["A1"].value))
        self.client.force_login(self.b_user)
        r = self.client.get(reverse("sales_excel", args=["year"]), {"date": str(self.b_sale.created_at.year)})
        wb = load_workbook(io.BytesIO(r.content))
        self.assertEqual(wb["Summary"]["A1"].value, "ZZB Station")
        self.assertIn(self.b_sale.invoice_no, [c.value for c in wb["Sales"]["A"]])
