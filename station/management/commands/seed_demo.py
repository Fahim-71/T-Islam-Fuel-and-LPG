"""Create the two roles, two demo logins and a week of sample data.

    python manage.py seed_demo            # roles + users + sample data
    python manage.py seed_demo --roles-only   # just the Manager / Cashier groups
"""
import random
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from station import services
from station.models import Customer, Expense, PaymentMethod, Product, Pump, Sale, Supplier, Tank
from station.permissions import CASHIER, MANAGER


class Command(BaseCommand):
    help = "Create roles, demo users and sample data."

    def seed_supply(self, manager, products, tanks):
        from supply import services as supply
        from supply.models import Bank, BankAccount, CompanyStock, FuelCompany

        companies = {
            "Padma Oil Company Ltd": ("fuel", "Dhaka (Godenail depot)"),
            "Meghna Petroleum Ltd": ("fuel", "Chattogram (Patenga depot)"),
            "Jamuna Oil Company Ltd": ("fuel", "Dhaka (Fatullah depot)"),
            "Bashundhara LP Gas Ltd": ("lpg", "Dhaka"),
            "Omera LPG Ltd": ("lpg", "Chattogram"),
            "Laugfs Gas Bangladesh": ("lpg", "Dhaka"),
        }
        made = {}
        for name, (kind, depot) in companies.items():
            made[name] = FuelCompany.objects.create(name=name, kind=kind, depot=depot)
        # Illustrative stock and prices only. Replace with the figures each depot confirms.
        demo = [("Padma Oil Company Ltd", "petrol", 60000, "122.00"), ("Padma Oil Company Ltd", "octane", 20000, "126.00"),
                ("Padma Oil Company Ltd", "diesel", 90000, "105.00"), ("Meghna Petroleum Ltd", "petrol", 8000, "121.50"),
                ("Meghna Petroleum Ltd", "diesel", 45000, "104.50"), ("Meghna Petroleum Ltd", "octane", 0, "125.50"),
                ("Jamuna Oil Company Ltd", "petrol", 30000, "122.50"), ("Jamuna Oil Company Ltd", "diesel", 12000, "105.20"),
                ("Bashundhara LP Gas Ltd", "lpg", 400, "1380.00"), ("Omera LPG Ltd", "lpg", 90, "1395.00"),
                ("Laugfs Gas Bangladesh", "lpg", 250, "1372.00")]
        for company, category, qty, price in demo:
            CompanyStock.objects.create(company=made[company], category=category, available_qty=qty, unit_price=price,
                                        note="Demo figure - replace with the depot's confirmed stock", updated_by=manager)

        banks = {b.short_name: b for b in Bank.objects.all()}
        name = settings.STATION_NAME
        ibbl = BankAccount.objects.create(bank=banks["IBBL"], account_name=name, account_number="20501234567800001", branch="Motijheel")
        aibl = BankAccount.objects.create(bank=banks["AIBL"], account_name=name, account_number="0021020012345", branch="Gulshan")
        BankAccount.objects.create(bank=banks["BRAC"], account_name=name, account_number="1501203456780001", branch="Banani")
        for acct, amount in ((ibbl, 2500000), (aibl, 1200000)):
            supply.post_transaction(account=acct, kind="deposit", amount=amount, user=manager, note="Opening balance")
        order = supply.place_order(company=made["Padma Oil Company Ltd"], product=products["petrol"], tank=tanks[products["petrol"]],
                                   quantity=Decimal("5000"), bank_account=ibbl, payment_method="transfer", user=manager)
        supply.pay_order(order, manager, reference="BEFTN-2026-004711")
        supply.place_order(company=made["Bashundhara LP Gas Ltd"], product=products["lpg12"], quantity=Decimal("100"),
                           bank_account=aibl, payment_method="online", user=manager)

    def seed_hr(self, manager):
        from datetime import time, timedelta

        from django.utils import timezone

        from hr import services as hr
        from hr.models import Attendance, Employee, LeaveRequest

        today = timezone.localdate()
        staff = [
            ("Abdul Karim", "manager", "monthly", 42000, 0, 8), ("Rahim Uddin", "attendant", "monthly", 16500, 0, 8),
            ("Salma Begum", "cashier", "monthly", 18000, 0, 8), ("Jewel Hossain", "attendant", "hourly", 0, 95, 8),
            ("Nasir Ahmed", "lpg", "monthly", 15000, 0, 8), ("Kamrul Islam", "security", "monthly", 14000, 0, 12),
            ("Shafiq Mia", "electrician", "monthly", 22000, 0, 8),
        ]
        emps = []
        for i, (name, role, pay, salary, rate, shift) in enumerate(staff):
            emps.append(Employee.objects.create(name=name, role=role, pay_type=pay, monthly_salary=salary, hourly_rate=rate,
                                                shift_hours=shift, join_date=today - timedelta(days=400), phone=f"0171000000{i}"))
        rng = random.Random(11)
        for e in emps:
            for back in range(35):
                day = today - timedelta(days=back)
                if day.weekday() == 4 or rng.random() < 0.08:  # Friday off, a few absences
                    continue
                start = rng.choice([6, 7, 8])
                extra = rng.choice([0, 0, 0, 1, 2]) if back else 0
                end_hour = min(23, start + int(e.shift_hours) + extra)
                Attendance.objects.create(employee=e, date=day, check_in=time(start, rng.choice([0, 10, 25])), check_out=time(end_hour, 0))
        l1 = LeaveRequest.objects.create(employee=emps[1], leave_type="casual", start_date=today + timedelta(days=5), end_date=today + timedelta(days=6), reason="Family event")
        LeaveRequest.objects.create(employee=emps[2], leave_type="sick", start_date=today - timedelta(days=20), end_date=today - timedelta(days=19), reason="Fever")
        hr.decide_leave(LeaveRequest.objects.get(employee=emps[2]), True, manager)
        last_month = (today.replace(day=1) - timedelta(days=1))
        for e in emps:
            hr.generate_payslip(e, last_month.year, last_month.month)

    def seed_assets(self, manager):
        from datetime import timedelta

        from django.utils import timezone

        from assets.models import Asset, Document
        from assets import services as asset_services

        today = timezone.localdate()
        gen = Asset.objects.create(name="Main generator", category="generator", make="Cummins", model_no="C110D5", rating="110 kVA, 3-phase",
                                   location="Generator room", specs="Diesel. Auto-changeover panel.", installed_on=today - timedelta(days=900),
                                   last_service=today - timedelta(days=100), service_interval_days=90, serial_no="CMS-884201")
        Asset.objects.create(name="Main distribution board", category="electric_board", make="Schneider", rating="400 V, 250 A",
                             location="Office wall", specs="Circuits: pumps x4, lights, compressor, CCTV, office.", last_service=today - timedelta(days=40), service_interval_days=180)
        Asset.objects.create(name="Utility meter", category="meter", rating="3-phase, 80 A", specs="Meter no. 4400-2291-07. Provider: local PBS.")
        Asset.objects.create(name="Air compressor", category="compressor", make="Ingersoll Rand", rating="2 HP", last_service=today - timedelta(days=20), service_interval_days=120)
        Asset.objects.create(name="Fire extinguishers (12)", category="fire", rating="9 kg DCP x8, CO2 x4", last_service=today - timedelta(days=350), service_interval_days=365)
        Asset.objects.create(name="CCTV system", category="cctv", rating="16 channels", status="needs_repair", location="Office")
        for pump_asset in Asset.objects.filter(category="dispenser"):
            pump_asset.make, pump_asset.model_no = "Tatsuno", "Aspro"
            pump_asset.last_service = today - timedelta(days=50)
            pump_asset.service_interval_days = 180
            pump_asset.save()
        asset_services.log_maintenance(gen, manager, record_expense=True, date=today - timedelta(days=100), kind="service",
                                       description="Oil, filters and belt change", cost=Decimal("18500"), performed_by="Cummins service")
        docs = [("Trade licence", "trade", 200, 165), ("Explosives (petroleum) licence", "explosives", 700, 25),
                ("Fire service licence", "fire", 300, -10), ("Environmental clearance", "environment", 500, 400),
                ("Padma Oil dealership agreement", "dealer", 1500, 900), ("Dispenser calibration certificate", "bsti", 330, 35),
                ("Station insurance policy", "insurance", 120, 245)]
        for title, cat, issued_ago, left in docs:
            Document.objects.create(title=title, category=cat, issue_date=today - timedelta(days=issued_ago),
                                    expiry_date=today + timedelta(days=left), issued_by="Issuing authority (demo)", reference_no="DEMO-" + cat.upper())

    def add_arguments(self, parser):
        parser.add_argument("--roles-only", action="store_true")

    def handle(self, *args, **opts):
        for name in (MANAGER, CASHIER):
            Group.objects.get_or_create(name=name)
        if opts["roles_only"]:
            self.stdout.write("Roles created.")
            return
        if Product.objects.exists():
            raise CommandError("Data already exists; refusing to seed on top of it.")

        User = get_user_model()
        manager = User.objects.create_user("manager", password="manager123", first_name="Station", last_name="Manager")
        manager.groups.add(Group.objects.get(name=MANAGER))
        cashier = User.objects.create_user("cashier", password="cashier123", first_name="Front", last_name="Desk")
        cashier.groups.add(Group.objects.get(name=CASHIER))

        petrol = Product.objects.create(name="Petrol", category="petrol", price=Decimal("122.00"))
        octane = Product.objects.create(name="Octane", category="octane", price=Decimal("126.00"))
        diesel = Product.objects.create(name="Diesel", category="diesel", price=Decimal("105.00"))
        lpg12 = Product.objects.create(name="LPG 12 kg", category="lpg", price=Decimal("1450.00"),
                                       stock=Decimal("60"), empty_stock=Decimal("10"), reorder_level=Decimal("15"))
        lpg35 = Product.objects.create(name="LPG 35 kg", category="lpg", price=Decimal("4200.00"),
                                       stock=Decimal("12"), empty_stock=Decimal("2"), reorder_level=Decimal("4"))

        tanks = {
            petrol: Tank.objects.create(name="Tank 1", product=petrol, capacity=20000, level=14000, reorder_level=3000),
            octane: Tank.objects.create(name="Tank 2", product=octane, capacity=15000, level=9000, reorder_level=2500),
            diesel: Tank.objects.create(name="Tank 3", product=diesel, capacity=25000, level=20000, reorder_level=4000),
        }
        pumps = [Pump.objects.create(name=f"Pump {i}", tank=t) for i, t in enumerate(tanks.values(), 1)]
        pumps.append(Pump.objects.create(name="Pump 4", tank=tanks[diesel]))

        supplier = Supplier.objects.create(name="Padma Oil Company", phone="01700000000")
        Supplier.objects.create(name="Bashundhara LP Gas", phone="01800000000")

        customers = [
            Customer.objects.create(name="Dhaka Transport Ltd", phone="01711111111", credit_limit=200000),
            Customer.objects.create(name="Rahim Traders", phone="01722222222", credit_limit=50000),
            Customer.objects.create(name="Walk-in regular", phone="01733333333", credit_limit=0),
        ]

        rng = random.Random(7)
        today = timezone.now()
        for days_ago in range(6, -1, -1):
            for _ in range(rng.randint(8, 14)):
                product = rng.choice([petrol, octane, diesel, diesel, lpg12, lpg12, lpg35])
                if product.is_fuel:
                    pump = rng.choice([p for p in pumps if p.tank.product_id == product.pk])
                    qty = Decimal(rng.choice([5, 10, 15, 20, 30, 50]))
                else:
                    pump, qty = None, Decimal(rng.choice([1, 1, 2]))
                credit = rng.random() < 0.2
                try:
                    sale = services.create_sale(
                        product=product, quantity=qty, pump=pump, cashier=cashier,
                        payment_method=PaymentMethod.CREDIT if credit else rng.choice([PaymentMethod.CASH, PaymentMethod.CASH, PaymentMethod.MOBILE, PaymentMethod.CARD]),
                        customer=customers[rng.randint(0, 1)] if credit else None,
                        cylinder_exchange=not product.is_fuel)
                except Exception:
                    continue
                when = (today - timedelta(days=days_ago)).replace(hour=rng.randint(7, 21), minute=rng.randint(0, 59))
                Sale.objects.filter(pk=sale.pk).update(created_at=when)

        services.receive_purchase(supplier=supplier, product=diesel, tank=tanks[diesel], quantity=Decimal("3000"),
                                  unit_cost=Decimal("98.00"), amount_paid=Decimal("200000"), date=timezone.localdate(), user=manager,
                                  reference="CH-1024")
        Expense.objects.create(category="utility", amount=6200, note="Electricity bill", created_by=manager)
        self.seed_supply(manager, {"petrol": petrol, "diesel": diesel, "octane": octane, "lpg12": lpg12}, tanks)
        self.seed_hr(manager)
        self.seed_assets(manager)
        self.stdout.write(self.style.SUCCESS(
            "Seeded. Logins: manager / manager123 (full access), cashier / cashier123 (sales only). "
            "Demo passwords - change them before real use."))
