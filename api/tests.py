from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from station.models import Customer, Product, Pump, Sale, Station, Tank
from station.tenancy import use_station
from station.tests_tenancy import TwoStations

D = Decimal


class ApiBase(TwoStations):
    def setUp(self):
        self.api = APIClient()

    def as_user(self, user, station=None):
        """A fresh client signed in as `user` (so two users can be used side by side in one test)."""
        token, _ = Token.objects.get_or_create(user=user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}", **({"HTTP_X_STATION": station} if station else {}))
        return client


class AuthTests(ApiBase):
    def test_token_login(self):
        r = APIClient().post("/api/v1/auth/token/", {"username": "m", "password": "pw"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["token"])
        self.assertEqual(APIClient().post("/api/v1/auth/token/", {"username": "m", "password": "wrong"}).status_code, 400)

    def test_anonymous_and_bad_tokens_are_refused(self):
        for path in ("/api/v1/tanks/", "/api/v1/me/", "/api/v1/sales/"):
            self.assertIn(APIClient().get(path).status_code, (401, 403), path)
        bad = APIClient()
        bad.credentials(HTTP_AUTHORIZATION="Token nope")
        self.assertIn(bad.get("/api/v1/tanks/").status_code, (401, 403))

    def test_docs_page_is_public(self):
        self.assertContains(APIClient().get("/api/v1/"), "REST API")

    def test_me(self):
        r = self.as_user(self.manager).get("/api/v1/me/").json()
        self.assertEqual((r["username"], r["is_manager"], r["station"]["code"]), ("m", True, "main"))
        r = self.as_user(self.cashier).get("/api/v1/me/").json()
        self.assertFalse(r["is_manager"])


class ScopingTests(ApiBase):
    def names(self, path, user, **kw):
        data = self.as_user(user, **kw).get(path).json()
        return [row.get("name") or row.get("invoice_no") for row in data["results"]]

    def test_each_user_sees_only_their_station(self):
        self.assertIn("Petrol", self.names("/api/v1/products/", self.manager))
        self.assertNotIn("ZZB Petrol", self.names("/api/v1/products/", self.manager))
        self.assertEqual(self.names("/api/v1/products/", self.b_user), ["ZZB Petrol"])
        self.assertEqual(self.names("/api/v1/customers/", self.b_user), ["ZZB Customer"])

    def test_cannot_pick_a_station_you_do_not_have(self):
        r = self.as_user(self.manager, station="b").get("/api/v1/products/")
        self.assertEqual(r.status_code, 403)

    def test_owner_chooses_with_the_header(self):
        self.assertEqual(self.names("/api/v1/products/", self.owner, station="b"), ["ZZB Petrol"])
        self.assertIn("Petrol", self.names("/api/v1/products/", self.owner, station="main"))

    def test_station_query_param_works_too(self):
        r = self.as_user(self.owner).get("/api/v1/products/?station=b").json()
        self.assertEqual([p["name"] for p in r["results"]], ["ZZB Petrol"])

    def test_other_stations_records_are_404(self):
        api = self.as_user(self.manager)
        self.assertEqual(api.get(f"/api/v1/sales/{self.b_sale.pk}/").status_code, 404)
        self.assertEqual(api.get(f"/api/v1/customers/{self.b_customer.pk}/").status_code, 404)
        self.assertEqual(api.post(f"/api/v1/sales/{self.b_sale.pk}/void/").status_code, 404)
        self.assertEqual(api.post(f"/api/v1/customers/{self.b_customer.pk}/payments/", {"amount": "1"}).status_code, 404)

    def test_no_station_account_is_refused(self):
        from django.contrib.auth import get_user_model
        loner = get_user_model().objects.create_user("loner2", password="pw")
        loner.groups.add(*self.manager.groups.all())
        self.assertEqual(self.as_user(loner).get("/api/v1/products/").status_code, 403)

    def test_station_list_only_shows_yours(self):
        codes = [s["code"] for s in self.as_user(self.manager).get("/api/v1/stations/").json()]
        self.assertEqual(codes, ["main"])
        codes = sorted(s["code"] for s in self.as_user(self.owner).get("/api/v1/stations/").json())
        self.assertEqual(codes, ["b", "main"])

    def test_scope_is_cleared_after_each_request(self):
        from station.tenancy import current_station
        self.as_user(self.manager).get("/api/v1/products/")
        self.assertIsNone(current_station())


class SalesApiTests(ApiBase):
    def payload(self, **kw):
        return {"product": self.petrol.pk, "pump": self.pump.pk, "quantity": "20", "payment_method": "cash", **kw}

    def test_create_sale_updates_stock(self):
        r = self.as_user(self.cashier).post("/api/v1/sales/", self.payload(vehicle_no="dhaka-1"), format="json")
        self.assertEqual(r.status_code, 201, r.content)
        body = r.json()
        self.assertEqual((body["total"], body["quantity"], body["product_name"]), ("2000.00", "20.00", "Petrol"))
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("480"))
        self.assertEqual(Sale.objects.get(pk=body["id"]).vehicle_no, "DHAKA-1")

    def test_business_rules_apply_through_the_api(self):
        api = self.as_user(self.cashier)
        r = api.post("/api/v1/sales/", self.payload(quantity="9999"), format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("left in T1", str(r.json()))
        r = api.post("/api/v1/sales/", self.payload(discount="500", discount_reason="x"), format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("at most 3%", str(r.json()))
        self.assertEqual(api.post("/api/v1/sales/", self.payload(payment_method="credit"), format="json").status_code, 400)  # no customer
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("500"))

    def test_manager_can_discount_more(self):
        r = self.as_user(self.manager).post("/api/v1/sales/", self.payload(discount="500", discount_reason="Owner"), format="json")
        self.assertEqual((r.status_code, r.json()["total"]), (201, "1500.00"))

    def test_cannot_sell_another_stations_product(self):
        r = self.as_user(self.manager).post("/api/v1/sales/", {"product": self.b_petrol.pk, "pump": self.b_pump.pk, "quantity": "5",
                                                              "payment_method": "cash"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.b_tank.refresh_from_db()
        self.assertEqual(self.b_tank.level, D("490"))

    def test_bad_input_is_a_400_not_a_crash(self):
        api = self.as_user(self.cashier)
        for bad in ({}, {"product": "x"}, {**self.payload(), "quantity": "abc"}, {**self.payload(), "quantity": "-1"},
                    {**self.payload(), "payment_method": "bitcoin"}):
            self.assertEqual(api.post("/api/v1/sales/", bad, format="json").status_code, 400, bad)

    def test_void_is_manager_only(self):
        sale_id = self.as_user(self.cashier).post("/api/v1/sales/", self.payload(), format="json").json()["id"]
        self.assertEqual(self.as_user(self.cashier).post(f"/api/v1/sales/{sale_id}/void/").status_code, 403)
        r = self.as_user(self.manager).post(f"/api/v1/sales/{sale_id}/void/")
        self.assertEqual((r.status_code, r.json()["is_void"]), (200, True))
        self.tank.refresh_from_db()
        self.assertEqual(self.tank.level, D("500"))
        self.assertEqual(self.as_user(self.manager).post(f"/api/v1/sales/{sale_id}/void/").status_code, 400)

    def test_sales_filters_and_paging(self):
        api = self.as_user(self.manager)
        for _ in range(3):
            api.post("/api/v1/sales/", self.payload(quantity="1"), format="json")
        today = timezone.localdate().isoformat()
        data = api.get(f"/api/v1/sales/?date={today}&payment_method=cash").json()
        self.assertEqual(data["count"], 3)
        self.assertEqual(api.get("/api/v1/sales/?payment_method=card").json()["count"], 0)
        self.assertEqual(api.get("/api/v1/sales/?page=99").status_code, 404)


class ManagementApiTests(ApiBase):
    def test_roles_on_management_endpoints(self):
        cashier, manager = self.as_user(self.cashier), self.as_user(self.manager)
        for path in ("/api/v1/employees/", "/api/v1/supply-orders/", "/api/v1/availability/?category=petrol&quantity=1",
                     "/api/v1/reports/sales/"):
            self.assertEqual(cashier.get(path).status_code, 403, path)
        self.assertEqual(manager.get("/api/v1/employees/").status_code, 200)
        self.assertEqual(manager.get("/api/v1/supply-orders/").status_code, 200)
        self.assertEqual(cashier.post("/api/v1/customers/", {"name": "N"}, format="json").status_code, 403)
        self.assertEqual(cashier.post(f"/api/v1/products/{self.petrol.pk}/price/", {"price": "5"}, format="json").status_code, 403)

    def test_price_change_is_logged(self):
        r = self.as_user(self.manager).post(f"/api/v1/products/{self.petrol.pk}/price/", {"price": "111.50"}, format="json")
        self.assertEqual(r.json()["price"], "111.50")
        self.assertEqual(self.petrol.price_changes.count(), 1)
        self.assertEqual(self.as_user(self.manager).post(f"/api/v1/products/{self.petrol.pk}/price/", {"price": "0"}, format="json").status_code, 400)

    def test_customers_and_payments(self):
        api = self.as_user(self.manager)
        r = api.post("/api/v1/customers/", {"name": "API customer", "credit_limit": "1000", "balance": "999999"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["balance"], "0.00")  # the balance cannot be set from outside
        cid = r.json()["id"]
        api.post("/api/v1/sales/", {"product": self.petrol.pk, "pump": self.pump.pk, "quantity": "5", "payment_method": "credit", "customer": cid}, format="json")
        r = self.as_user(self.cashier).post(f"/api/v1/customers/{cid}/payments/", {"amount": "200"}, format="json")
        self.assertEqual((r.status_code, r.json()["balance"]), (201, "300.00"))
        self.assertEqual(api.post(f"/api/v1/customers/{cid}/payments/", {"amount": "9999"}, format="json").status_code, 400)
        self.assertEqual(len(api.get("/api/v1/customers/?owing=1").json()["results"]), 1)
        self.assertEqual(api.patch(f"/api/v1/customers/{cid}/", {"credit_limit": "5000"}, format="json").json()["credit_limit"], "5000.00")
        self.assertEqual(api.delete(f"/api/v1/customers/{cid}/").status_code, 405)

    def test_availability_and_report(self):
        from supply.models import CompanyStock, FuelCompany
        co = FuelCompany.objects.create(name="Padma", kind="fuel")
        CompanyStock.objects.create(company=co, category="petrol", available_qty=500, unit_price=D("85"))  # cheaper than the fixture's 90
        api = self.as_user(self.manager)
        rows = api.get("/api/v1/availability/?category=petrol&quantity=300").json()
        self.assertEqual((rows[0]["company"], rows[0]["sufficient"], rows[0]["total"]), ("Padma", True, "25500.00"))
        self.assertEqual(api.get("/api/v1/availability/?category=petrol&quantity=abc").status_code, 400)
        self.assertEqual(api.get("/api/v1/availability/?category=gold&quantity=1").status_code, 400)
        api.post("/api/v1/sales/", {"product": self.petrol.pk, "pump": self.pump.pk, "quantity": "10", "payment_method": "cash"}, format="json")
        rep = api.get("/api/v1/reports/sales/?period=month").json()
        self.assertEqual((rep["total"], rep["sales"]), ("1000.00", 1))
        self.assertEqual(api.get("/api/v1/reports/sales/?period=week").status_code, 400)
        self.assertEqual(api.get("/api/v1/reports/sales/?period=year&date=garbage").status_code, 200)


class ShiftAndMeterApiTests(ApiBase):
    def test_shift_cycle(self):
        api = self.as_user(self.cashier)
        self.assertEqual(api.get("/api/v1/shifts/current/").status_code, 404)
        r = api.post("/api/v1/shifts/open/", {"opening_cash": "500"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(api.post("/api/v1/shifts/open/", {"opening_cash": "0"}, format="json").status_code, 400)
        api.post("/api/v1/sales/", {"product": self.petrol.pk, "pump": self.pump.pk, "quantity": "10", "payment_method": "cash"}, format="json")
        cur = api.get("/api/v1/shifts/current/").json()
        self.assertEqual(cur["totals"]["expected_cash"], "1500.00")
        r = api.post("/api/v1/shifts/close/", {"counted_cash": "1490"}, format="json")
        self.assertEqual((r.status_code, r.json()["variance"], r.json()["is_open"]), (200, "-10.00", False))
        self.assertEqual(api.post("/api/v1/shifts/close/", {"counted_cash": "0"}, format="json").status_code, 400)
        self.assertEqual(api.get("/api/v1/shifts/").json()["count"], 1)

    def test_meter_readings_and_reconciliation(self):
        api = self.as_user(self.cashier)
        r = api.post("/api/v1/meter-readings/", {"pump": self.pump.pk, "reading": "1000"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(api.post("/api/v1/meter-readings/", {"pump": self.pump.pk, "reading": "500"}, format="json").status_code, 400)
        r = api.post("/api/v1/meter-readings/", [{"pump": self.pump.pk, "reading": "1100"}], format="json")
        self.assertEqual(r.status_code, 201)
        rows = api.get("/api/v1/meter-readings/reconciliation/").json()
        self.assertEqual((rows[0]["pump_name"], rows[0]["meter_litres"], rows[0]["sold_litres"]), ("P1", "100.00", "0.00"))
        self.assertTrue(rows[0]["flagged"])
        self.assertEqual(api.post("/api/v1/meter-readings/", {"pump": self.b_pump.pk, "reading": "5"}, format="json").status_code, 400)

    def test_tanks_and_pumps_read_only(self):
        api = self.as_user(self.cashier)
        tank = api.get("/api/v1/tanks/").json()["results"][0]
        self.assertIn("percent", tank)
        self.assertEqual(api.post("/api/v1/tanks/", {}, format="json").status_code, 405)
        self.assertEqual(api.delete(f"/api/v1/pumps/{self.pump.pk}/").status_code, 405)
