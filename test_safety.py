"""Problems found by the December 2026 audit: overselling, trusted prices, lost or stuck sales, sign-in limits."""
import json
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from uuid import uuid4

import zoho
from server import INDIA, Ledger, normalized_sale
from test_hosting import HostedCase
from test_zoho import MAIN, STALL


class SafetyCase(HostedCase):
    def setUp(self):
        super().setUp()
        self.first_setup()
        self.admin = self.sign_in()
        self.cashier = self.sign_in("cashier", "asha-pass")
        self.cookie = self.admin

    def link(self):
        self.assertEqual(self.step("sign-in", clientId="i", clientSecret="s", code="good-code")[0], 200)
        self.assertEqual(self.connect()[0], 200)
        self.sync = self.server.zoho
        self.sync.client.min_interval = 0
        self.wait(lambda: self.request("GET", "/api/catalog")[1]["products"] and self.sync.status["catalog"])

    def sale(self, quantity=1, price=35000, **changes):
        return {"id": str(uuid4()), "device": str(uuid4()), "time": datetime.now(timezone.utc).isoformat(), "payment": "Cash", "discount": 0,
                "items": [{"sku": "PEP10", "name": "Peppermint Oil 10ml", "price": price, "quantity": quantity, "zoho": "11"}], **changes}

    def sell(self, sale, cookie=None):
        return self.request("POST", "/api/sales", sale, cookie or self.cashier)[:2]

    def saved(self, sale):
        today = datetime.now(INDIA).date().isoformat()
        return next((s for s in self.request("GET", "/api/sales?day=" + today)[1] if s["id"] == sale["id"]), None)

    def stock(self):
        return next((p["stock"] for p in self.sync.catalog() if p["sku"] == "PEP10"), 0)


class SafetyTest(SafetyCase):
    # ---- stock -----------------------------------------------------------------------------

    def test_two_devices_cannot_both_sell_the_last_units(self):
        self.link()
        self.sync.set_paused(True)
        results = []
        sales = [self.sale(quantity=12, check=True) for _ in range(4)]
        threads = [threading.Thread(target=lambda s=s: results.append(self.sell(s))) for s in sales]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(status for status, _ in results), [200, 409, 409, 409])
        refused = next(data for status, data in results if status == 409)
        self.assertEqual(refused["code"], "review")
        self.assertIn("Only 0 of Peppermint Oil 10ml left", refused["error"])
        self.assertEqual(sum(self.saved(s) is not None for s in sales), 1)

    def test_offline_sale_beyond_stock_is_kept_and_noted(self):
        self.link()
        self.sync.set_paused(True)
        sale = self.sale(quantity=15)
        self.assertEqual(self.sell(sale)[0], 200)
        self.assertEqual(self.saved(sale)["flags"], ["Sold 15 of Peppermint Oil 10ml with 12 in stock"])

    def test_checked_sale_sent_again_is_accepted_once(self):
        self.link()
        self.sync.set_paused(True)
        sale = self.sale(quantity=12, check=True)
        self.assertEqual([self.sell(sale)[0], self.sell(sale)[0], self.sell({**sale, "check": False})[0]], [200, 200, 200])
        self.assertNotIn("flags", self.saved(sale))

    def test_units_promised_to_other_orders_are_not_sold(self):
        self.assertEqual(zoho.sellable({"location_stock_on_hand": 12, "location_available_for_sale_stock": 5}), 5)
        self.assertEqual(zoho.sellable({"location_stock_on_hand": 3, "location_available_for_sale_stock": 9}), 3)
        self.assertEqual(zoho.sellable({"location_stock_on_hand": 7}), 7)
        self.assertEqual(zoho.sellable({"location_stock_on_hand": 7, "location_available_for_sale_stock": ""}), 7)
        self.assertEqual(zoho.sellable({"location_stock_on_hand": 7, "location_available_for_sale_stock": 0}), 0)

    def test_reading_begun_before_a_sale_does_not_bring_stock_back(self):
        self.link()
        self.sync.finish()
        self.sync.stop.clear()
        early = next(iter(self.sync.client.items(["11"])))
        time.sleep(0.01)
        self.sell(self.sale())
        self.sync.post_pending()
        self.assertEqual(self.stock(), 11)
        self.sync.save_item(early)
        self.assertEqual(self.stock(), 11)
        self.sync.refresh_catalog(True)
        self.assertEqual(self.stock(), 11)
        self.sync.save_item(early)  # an old answer arriving after a newer one
        self.assertEqual(self.stock(), 11)

    # ---- what a device may claim -------------------------------------------------------------

    def test_wrong_price_is_refused_online_and_noted_offline(self):
        self.link()
        status, data = self.sell(self.sale(price=1, check=True))
        self.assertEqual((status, data["code"]), (409, "review"))
        self.assertIn("₹350.00", data["error"])
        sale = self.sale(price=1)
        self.assertEqual(self.sell(sale)[0], 200)
        self.assertEqual(self.saved(sale)["flags"], ["Peppermint Oil 10ml sold at ₹0.01; Zoho price ₹350.00"])

    def test_cashier_discount_limit(self):
        self.assertEqual(self.request("GET", "/api/catalog")[1]["maxDiscount"], 100)
        self.assertEqual(self.request("POST", "/api/settings", {"maxDiscount": 10}, self.cashier)[0], 403)
        for wrong in (-1, 101, "10", 5.5, True, None):
            self.assertEqual(self.request("POST", "/api/settings", {"maxDiscount": wrong})[0], 400)
        self.assertEqual(self.request("POST", "/api/settings", {"maxDiscount": 10})[0], 200)
        self.assertEqual(self.sell(self.sale(discount=3500, check=True))[0], 200)
        self.assertEqual(self.sell(self.sale(discount=3501, check=True))[0], 409)
        self.assertEqual(self.sell(self.sale(discount=35000, check=True), self.admin)[0], 200)
        offline = self.sale(discount=3501)
        self.assertEqual(self.sell(offline)[0], 200)
        self.assertEqual(self.saved(offline)["flags"], ["Discount above the 10% limit"])

    def test_discount_on_single_items(self):
        soap = {"sku": "SOAP", "name": "Soap", "price": 10000, "quantity": 2}

        def sale(mint, bar, total, **more):
            made = self.sale(quantity=2, discount=total, **more)
            made["items"][0]["discount"] = mint
            made["items"].append({**soap, "discount": bar})
            return made
        good = sale(0, 2500, 2500)
        self.assertEqual([self.sell(good)[0], self.sell(good)[0]], [200, 200])
        saved = self.saved(good)
        self.assertEqual([(line["net"], line.get("discount")) for line in saved["items"]], [(70000, None), (17500, 2500)])
        self.assertEqual(saved["total"], 87500)
        for wrong in (sale(0, 2500, 2400), sale(0, 20001, 20001), sale(-1, 1, 0), sale("5", 0, 5), sale(True, 0, 1)):
            self.assertEqual(self.sell(wrong)[0], 400)
        # the return gives back what was paid for that product
        self.assertEqual(self.request("POST", "/api/refunds", {"id": str(uuid4()), "saleId": good["id"], "quantities": {"SOAP": 1}, "restock": False})[0], 200)
        self.assertEqual(self.saved(good)["returns"][0]["total"], 8750)
        self.assertEqual(self.request("POST", "/api/settings", {"maxDiscount": 10})[0], 200)
        above = sale(0, 2001, 2001, check=True)  # little for the bill, too much for the soap
        self.assertEqual(self.sell(above)[1]["code"], "review")
        self.assertEqual(self.sell(above, self.admin)[0], 200)
        self.assertEqual(self.sell(sale(7000, 2000, 9000, check=True))[0], 200)
        late = sale(0, 2001, 2001)
        self.assertEqual(self.sell(late)[0], 200)
        self.assertEqual(self.saved(late)["flags"], ["Discount on Soap above the 10% limit"])

    def test_wrong_device_clock_is_corrected_and_noted(self):
        for made in ("2020-01-01T00:00:00+00:00", "2030-01-01T00:00:00+00:00"):
            sale = self.sale(time=made)
            self.assertEqual([self.sell(sale)[0], self.sell(sale)[0]], [200, 200])
            saved = self.saved(sale)
            self.assertLess(abs(datetime.fromisoformat(saved["time"]) - datetime.now(timezone.utc)), timedelta(minutes=1))
            self.assertIn("date or time was wrong", saved["flags"][0])
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        sale = self.sale(time=yesterday)
        self.assertEqual(self.sell(sale)[0], 200)
        self.assertIsNone(self.saved(sale))  # stays on the day it was made

    def test_uploading_someone_elses_sale_is_visible(self):
        sale = self.sale(cashierId="admin")
        self.assertEqual(self.sell(sale)[0], 200)
        saved = self.saved(sale)
        self.assertEqual((saved["cashier"]["name"], saved["uploadedBy"]), ("Admin", "Asha"))
        self.assertEqual(saved["flags"], ["Credited to Admin but uploaded by Asha"])

    # ---- sales always reach Zoho or a person ---------------------------------------------------

    def test_long_outage_never_gives_up_and_catches_up_by_itself(self):
        self.link()
        self.sync.finish()
        self.sync.stop.clear()
        working, calls = self.sync.client.call, []

        def down(*args, **kwargs):
            calls.append(args)
            raise zoho.ZohoError("Zoho unreachable", unreachable=True)
        self.sync.client.call = down
        sales = [self.sale(), self.sale()]
        for sale in sales:
            self.sell(sale)
        for _ in range(12):
            with self.ledger.connect() as db:
                db.execute("UPDATE zoho_sales SET next_try=0")
            self.sync.post_pending()
        self.assertEqual(len(calls), 12)  # stops at the first sale while nothing answers
        with self.ledger.connect() as db:
            state, wait = db.execute("SELECT state, next_try FROM zoho_sales").fetchone()
        self.assertEqual(state, "retrying")
        self.assertLessEqual(wait - time.time(), zoho.RETRY_LIMIT)
        self.assertEqual(self.request("GET", "/api/zoho")[1]["attention"], 1)
        self.assertEqual(self.request("GET", "/api/catalog")[1]["attention"], 1)
        self.assertNotIn("attention", self.request("GET", "/api/catalog", cookie=self.cashier)[1])
        self.sync.client.call = working
        self.sync.post_pending()  # the second sale goes out, which shows that Zoho is back
        self.sync.post_pending()
        self.assertEqual(len(self.fake.invoices), 2)
        self.assertEqual(self.request("GET", "/api/zoho")[1]["attention"], 0)

    def test_changing_location_keeps_unsent_sales(self):
        self.link()
        self.sync.set_paused(True)
        self.sell(self.sale())
        self.sync.set_paused(False)
        self.sync.finish()
        with self.ledger.connect() as db:  # as if Zoho had been down
            db.execute("DELETE FROM zoho_sales")
        self.fake.invoices.clear()
        self.assertEqual(self.step("reuse")[0], 200)
        status, data = self.connect(location=MAIN)
        self.assertEqual((status, data["code"]), (409, "waiting"))
        self.assertEqual(json.loads(self.config.read_text())["location_id"], STALL)
        self.assertEqual(self.step("finish", location=MAIN, customer="77", pricesIncludeGst=True, leaveWaiting=True)[0], 200)
        report = self.request("GET", "/api/zoho")[1]
        self.assertEqual((report["waiting"], report["attention"]), (0, 1))
        self.assertIn("by hand", report["problems"][0]["message"])
        self.assertEqual(self.request("POST", "/api/zoho", {"action": "checked", "saleId": report["problems"][0]["saleId"]})[0], 200)
        self.assertEqual(self.request("GET", "/api/zoho")[1]["attention"], 0)
        with self.ledger.connect() as db:
            self.assertIsNotNone(db.execute("SELECT posted FROM zoho_sales").fetchone()[0])  # no longer held back from stock

    def test_devices_get_every_product_and_the_zoho_state(self):
        self.link()
        data = self.request("GET", "/api/catalog", cookie=self.cashier)[1]
        stocked = {p["sku"]: p["stock"] for p in data["products"]}
        everything = {p["sku"]: p["stock"] for p in data["everything"]}
        self.assertGreater(len(everything), len(stocked))
        self.assertTrue(all(everything[sku] == stock for sku, stock in stocked.items()))
        self.assertTrue(any(stock == 0 for stock in everything.values()))
        self.assertEqual(set(data["everything"][0]), {"sku", "name", "price", "zoho", "barcode", "stock"})
        self.assertEqual((data["zoho"]["state"], data["zoho"]["ready"], data["zoho"]["waiting"]), ("connected", True, 0))
        self.sync.set_paused(True)
        self.sell(self.sale())
        health = self.request("GET", "/api/catalog", cookie=self.cashier)[1]["zoho"]
        self.assertEqual((health["state"], health["waiting"]), ("paused", 1))
        self.sync.finish()  # so that no reading starts between the checks below
        self.sync.set_paused(False)
        self.sync.outage = True
        self.assertEqual(self.sync.health()["state"], "unavailable")
        self.sync.forget_full_read()
        self.sync.outage = False
        self.assertEqual((self.sync.health()["state"], self.sync.health()["ready"]), ("reading", False))

    def test_items_sold_by_day_cashier_and_product(self):
        other = self.request("POST", "/api/cashiers", {"name": "Meena", "password": "meena-pass"})
        self.assertEqual(other[0], 200)
        meena = self.request("POST", "/api/login", {"role": "cashier", "name": "Meena", "password": "meena-pass"}, "")[2].split(";", 1)[0]
        today = datetime.now(INDIA).date()
        day = lambda ago: (today - timedelta(days=ago)).isoformat()
        noon = lambda ago: datetime.combine(today - timedelta(days=ago), datetime.min.time(), INDIA).isoformat()
        soap = {"sku": "SOAP", "name": "Soap", "price": 10000, "quantity": 1}
        first = self.sale(quantity=3, time=noon(2), discount=5001)
        first["items"].append(soap)
        for sale, cookie in ((first, self.cashier), (self.sale(quantity=2, time=noon(1)), self.cashier), (self.sale(quantity=4, time=noon(1)), meena), (self.sale(time=noon(9)), meena)):
            self.assertEqual(self.sell(sale, cookie)[0], 200)
        self.assertEqual(self.request("POST", "/api/refunds", {"id": str(uuid4()), "saleId": first["id"], "quantities": {"PEP10": 1}, "restock": True})[0], 200)
        get = lambda a, b, cookie=None: self.request("GET", f"/api/items-sold?from={a}&to={b}", cookie=cookie or self.admin)
        rows = get(day(6), day(0))[1]
        units = {(r["day"], r["cashierName"], r["sku"]): (r["sold"], r["returned"]) for r in rows}
        self.assertEqual(units, {(day(2), "Asha", "PEP10"): (3, 0), (day(2), "Asha", "SOAP"): (1, 0), (day(1), "Asha", "PEP10"): (2, 0),
                                 (day(1), "Meena", "PEP10"): (4, 0), (day(0), "Asha", "PEP10"): (0, 1)})
        for ago in range(3):  # each day adds up to what the dashboard shows for it
            history = self.request("GET", "/api/sales?day=" + day(ago))[1]
            net = sum(s["total"] for s in history if Ledger.day(s["time"]) == day(ago)) - sum(r["total"] for s in history for r in s["returns"] if Ledger.day(r["time"]) == day(ago))
            self.assertEqual(sum(r["amount"] for r in rows if r["day"] == day(ago)), net)
        self.assertEqual(sum(r["sold"] for r in get(day(9), day(0))[1]), 11)
        self.assertEqual(get(day(5), day(5))[1], [])
        self.assertEqual(get(day(6), day(0), self.cashier)[0], 403)
        for wrong in ((day(0), day(1)), ("", day(0)), ("2026-02-30", day(0)), ("2024-01-01", "2026-01-01"), ("1' OR 1=1", day(0))):
            self.assertEqual(get(*[w.replace(" ", "%20") for w in wrong])[0], 400)

    # ---- sign-in -------------------------------------------------------------------------------

    def login(self, password, ip, name=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port)
        try:
            conn.request("POST", "/api/login", json.dumps({"role": "cashier" if name else "admin", "name": name, "password": password}), {
                "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.server.server_port}", "X-Forwarded-For": ip})
            return conn.getresponse().status
        finally:
            conn.close()

    def test_stranger_cannot_lock_the_admin_out(self):
        self.server.trust_proxy = True
        self.assertEqual([self.login("bad", "6.6.6.6") for _ in range(11)], [401] * 10 + [429])
        self.assertEqual(self.login("bad", "1.2.3.4, 6.6.6.6"), 429)  # a made-up address in front changes nothing
        self.assertEqual(self.login("admin-pass-1", "9.9.9.9"), 200)
        self.server.trust_proxy = False
        self.assertEqual([self.login("bad", f"7.7.7.{n}") for n in range(11)][-1], 429)  # not believed without a proxy

    def test_failed_names_are_limited_and_forgotten(self):
        self.server.trust_proxy = True
        self.assertEqual([self.login("x", "5.5.5.5", f"user{n}") for n in range(41)][-1], 429)
        for times in self.server.attempts.values():
            times[:] = [time.monotonic() - 61]
        self.assertEqual(self.login("asha-pass", "5.5.5.5", "Asha"), 200)
        self.assertEqual(self.server.attempts, {})

    def test_unknown_names_take_as_long_as_wrong_passwords(self):
        def timed(name):
            start = time.perf_counter()
            self.assertEqual(self.login("wrong-one", "1.1.1.1", name), 401)
            return time.perf_counter() - start
        self.assertGreater(min(timed("Nobody") for _ in range(3)), 0.4 * min(timed("Asha") for _ in range(3)))

    def test_new_passwords_have_a_minimum_length(self):
        self.assertEqual(self.request("POST", "/api/passwords", {"currentPassword": "admin-pass-1", "newPassword": "1234567"})[0], 400)
        self.assertEqual(self.request("POST", "/api/cashiers", {"name": "Meena", "password": "12345"})[0], 400)
        cashier = self.request("GET", "/api/cashiers")[1][0]["id"]
        self.assertEqual(self.request("POST", "/api/cashiers", {"id": cashier, "password": "1"})[0], 400)

    # ---- backup and size -------------------------------------------------------------------------

    def test_backup_can_be_downloaded_and_restored(self):
        sale = self.sale()
        self.sell(sale)
        self.assertEqual(self.request("GET", "/api/backup", cookie=self.cashier)[0], 403)
        self.assertEqual(self.request("GET", "/api/backup", cookie="")[0], 401)
        conn = HTTPConnection("127.0.0.1", self.server.server_port)
        conn.request("GET", "/api/backup", headers={"Cookie": self.admin})
        response = conn.getresponse()
        restored = self.folder / "restored.sqlite3"
        restored.write_bytes(response.read())
        conn.close()
        with closing(sqlite3.connect(restored)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        ledger = Ledger(restored)
        ledger.keep_tslc()
        self.assertTrue(ledger.has_sale(sale["id"]))
        self.assertEqual([c["name"] for c in ledger.cashiers()], ["Asha"])
        self.assertIn("admin", ledger.credentials())

    def test_old_sales_do_not_slow_the_stock_list(self):
        self.link()
        self.sync.finish()
        old = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(timespec="milliseconds")
        with self.ledger.connect() as db:
            for _ in range(20_000):
                sale = normalized_sale(self.sale())
                db.execute("INSERT INTO sales VALUES (?, ?, ?, ?)", (sale["id"], sale["device"], Ledger.day(sale["time"]), json.dumps(sale)))
                db.execute("INSERT INTO zoho_sales (sale_id, state, posted) VALUES (?, 'paid', ?)", (sale["id"], old))
        self.assertEqual(self.sync.uncounted(), {})
        start = time.perf_counter()
        self.assertEqual(self.stock(), 12)
        self.assertLess(time.perf_counter() - start, 0.5)


class DayInvoiceSafetyTest(SafetyCase):
    """An outage and a change of location while sales wait for their day's invoice."""
    invoice_per = "day"
    test_changing_location_keeps_unsent_sales = SafetyTest.test_changing_location_keeps_unsent_sales

    def test_long_outage_ends_in_one_invoice(self):
        self.link()
        self.sync.finish()
        self.sync.stop.clear()
        working = self.sync.client.call

        def down(*args, **kwargs):
            raise zoho.ZohoError("Zoho unreachable", unreachable=True)
        self.sync.client.call = down
        for _ in range(3):
            self.sell(self.sale())
        self.sync.lists.end_day()
        for _ in range(8):
            with self.ledger.connect() as db:
                db.execute("UPDATE group_invoices SET next_try=0")
            self.sync.post_pending()
        self.assertEqual(self.request("GET", "/api/zoho")[1]["attention"], 1)
        self.assertEqual(self.request("GET", "/api/zoho")[1]["waiting"], 3)
        self.sync.client.call = working
        with self.ledger.connect() as db:
            self.assertLessEqual(db.execute("SELECT next_try FROM group_invoices").fetchone()[0] - time.time(), zoho.RETRY_LIMIT)
            db.execute("UPDATE group_invoices SET next_try=0")
        self.sync.post_pending()
        report = self.request("GET", "/api/zoho")[1]
        self.assertEqual((len(self.fake.invoices), report["attention"], report["waiting"], report["posted"]), (1, 0, 0, 3))


if __name__ == "__main__":
    unittest.main()
