"""Stall lists: stock taken to a stall as a Zoho Sales Order, sold in the POS and invoiced when the stall closes."""
import time
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import zoho

from test_transfers import LAVENDER, PEPPERMINT, ZohoServerTest
from test_zoho import MAIN, STALL

PEP, LAV = (PEPPERMINT, "PEP10", "Peppermint Oil 10ml", 35000), (LAVENDER, "LAV10", "Lavender Oil 10ml", 40000)
CHENNAI = MAIN  # a second place with its own stock


class StallListTest(ZohoServerTest):
    app = "books"

    def act(self, action, cookie=None, **body):
        status, data, _ = self.request("POST", "/api/stalls", cookie or self.admin, {"action": action, **body})
        return status, data

    def make(self, lines, location=STALL, name="Phoenix Mall"):
        list_id = str(uuid4())
        self.assertEqual(self.act("create", id=list_id, name=name, location=location, lines=lines), (200, {}))
        return list_id

    def report(self, list_id):
        status, data, _ = self.request("GET", "/api/stalls", self.admin)
        self.assertEqual(status, 200)
        return next(entry for entry in data["lists"] if entry["id"] == list_id)

    def left(self, list_id):
        _, data, _ = self.request("GET", "/api/catalog", self.cashier)
        return next(({p["zoho"]: p["stock"] for p in entry["products"]} for entry in data["lists"] if entry["id"] == list_id), None)

    def sell(self, list_id, lines, check=True, sale_id=None, payment="Cash", discount=0, device=None, **more):
        time.sleep(0.002)
        sale_id = sale_id or str(uuid4())
        body = {"id": sale_id, "device": device or str(uuid4()), "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "payment": payment,
                "discount": discount, "check": check, "list": list_id, **more,
                "items": [{"zoho": item, "sku": sku, "name": name, "price": price, "quantity": quantity} for (item, sku, name, price), quantity in lines]}
        status, data, _ = self.request("POST", "/api/sales", self.cashier, body)
        return status, data, sale_id

    def give_back(self, sale_id, quantities, restock=True):
        status, _, _ = self.request("POST", "/api/refunds", self.admin, {"id": str(uuid4()), "saleId": sale_id, "quantities": quantities, "restock": restock})
        self.assertEqual(status, 200)

    def close(self, list_id, counted=None):
        self.assertEqual(self.act("close", id=list_id, counted=counted or {}), (200, {}))
        self.sync.post_pending()

    def order(self):
        return next(iter(self.fake.orders.values()))

    def stall_stock(self, item=PEPPERMINT, location=STALL):
        return next(p for p in self.sync.catalog(everything=True) if p["zoho"] == item)["locations"][location]

    def test_only_what_was_sold_is_invoiced_and_the_rest_is_free_again(self):
        stall = self.make({PEPPERMINT: 10, LAVENDER: 2})
        order = self.order()
        self.assertEqual((order["status"], order["customer_id"], [line["quantity"] for line in order["line_items"]]), ("open" if self.app == "books" else "confirmed", "77", [10, 2]))
        # Reserved, not gone: nobody else can sell them, and the count in Zoho has not moved.
        self.assertEqual((self.stock(PEPPERMINT, STALL), self.stall_stock()), (12, 2))
        self.assertEqual(self.sell(stall, [(PEP, 3)], payment="UPI")[0], 200)
        self.assertEqual(self.sell(stall, [(PEP, 1)])[0], 200)
        self.sync.post_pending()
        self.assertEqual((self.fake.invoices, self.left(stall)), ({}, {PEPPERMINT: 6, LAVENDER: 2}))
        self.assertEqual(self.stall_stock(), 2)  # the sale is not taken off a second time
        self.close(stall, {PEPPERMINT: 5, LAVENDER: 2})
        self.assertEqual([(line["item_id"], line["quantity"], line["quantity_invoiced"]) for line in order["line_items"]], [(PEPPERMINT, 4, 4)])
        self.assertEqual({i["reference_number"][:5]: i["status"] for i in self.fake.invoices.values()}, {"TSLC-": "paid"})
        self.assertEqual(sorted((p["payment_mode"], p["amount"]) for p in self.fake.payments), [("Bank Transfer", 1050.0), ("Cash", 350.0)])
        self.assertEqual((self.stock(PEPPERMINT, STALL), self.stock(LAVENDER, STALL)), (8, 5))
        self.assertEqual((self.stall_stock(), self.stall_stock(LAVENDER)), (8, 5))
        done = self.report(stall)
        self.assertEqual((done["state"], done["bills"], done["invoices"], done["counted"][PEPPERMINT]), ("closed", 2, 2, 5))
        self.assertIsNone(self.left(stall))
        self.sync.post_pending()
        self.assertEqual(len(self.fake.invoices), 2)

    def test_chennai_stock_is_used_for_a_stall_there_and_never_the_inventory(self):
        stall = self.make({PEPPERMINT: 20}, location=CHENNAI)
        self.sell(stall, [(PEP, 5)])
        self.close(stall)
        self.assertEqual((self.stock(PEPPERMINT, CHENNAI), self.stock(PEPPERMINT, STALL)), (95, 12))
        self.assertEqual((self.stall_stock(location=CHENNAI), self.stall_stock()), (95, 12))

    def test_two_stalls_from_the_same_place_are_kept_apart(self):
        first, second = self.make({PEPPERMINT: 5}, CHENNAI, "T Nagar"), self.make({PEPPERMINT: 7}, CHENNAI, "Adyar")
        self.sell(first, [(PEP, 4)])
        self.assertEqual((self.left(first), self.left(second)), ({PEPPERMINT: 1}, {PEPPERMINT: 7}))
        self.assertEqual(self.sell(first, [(PEP, 2)])[:2], (409, {"error": "Only 1 of Peppermint Oil 10ml left. Another device may have sold it. Change the bill.", "code": "review"}))
        self.close(first)
        self.assertEqual((self.stock(PEPPERMINT, CHENNAI), self.stall_stock(location=CHENNAI), self.left(second)), (96, 89, {PEPPERMINT: 7}))

    def test_a_list_cannot_take_more_than_is_free(self):
        self.make({PEPPERMINT: 10})
        status, data = self.act("create", id=str(uuid4()), name="Second", location=STALL, lines={PEPPERMINT: 3})
        self.assertEqual((status, data["error"]), (400, "Only 2 of Peppermint Oil 10ml free there; you asked for 3."))
        self.assertEqual(len(self.fake.orders), 1)

    def test_nothing_sold_cancels_the_order(self):
        stall = self.make({PEPPERMINT: 10})
        self.close(stall)
        self.assertEqual((self.order()["status"], self.fake.invoices, self.stall_stock(), self.report(stall)["state"]), ("void", {}, 12, "closed"))

    def test_bills_under_200_share_one_invoice(self):
        for item in (PEPPERMINT, LAVENDER):
            self.fake.items[item]["rate"] = 150
        self.sync.refresh_catalog(full=True)
        pep, lav = (*PEP[:3], 15000), (*LAV[:3], 15000)
        stall = self.make({PEPPERMINT: 10, LAVENDER: 4})
        self.sell(stall, [(pep, 1)], payment="Cash")
        self.sell(stall, [(pep, 1)], payment="UPI", discount=1000)
        self.sell(stall, [(lav, 1)], payment="UPI")
        self.sell(stall, [(pep, 2)])                                      # ₹300: its own invoice
        self.sell(stall, [(lav, 1)], customer={"name": "Priya"})          # named: its own invoice
        self.fake.fail_next_payment = True
        self.close(stall)
        self.assertEqual(self.report(stall)["state"], "closing")
        self.act("retry", id=stall)
        self.sync.post_pending()
        self.assertEqual(self.report(stall)["state"], "closed")
        shared = [i for i in self.fake.invoices.values() if i["reference_number"].startswith("STALL-")]
        self.assertEqual((len(self.fake.invoices), len(shared), shared[0]["total"], shared[0]["status"]), (3, 1, 440.0, "paid"))
        self.assertEqual({(l["item_id"], l["quantity"], l.get("discount")) for l in shared[0]["line_items"]}, {(PEPPERMINT, 2, "10.0"), (LAVENDER, 1, None)})
        paid = [(p["payment_mode"], p["amount"]) for p in self.fake.payments if p["reference_number"].startswith("STALL-")]
        self.assertEqual(sorted(paid), [("Bank Transfer", 290.0), ("Cash", 150.0)])

    def test_returns_before_closing_are_not_invoiced(self):
        stall = self.make({PEPPERMINT: 5, LAVENDER: 2})
        _, _, kept = self.sell(stall, [(PEP, 5)])
        _, _, undone = self.sell(stall, [(LAV, 1)])
        self.give_back(kept, {"PEP10": 2})
        self.give_back(undone, {"LAV10": 1}, restock=False)  # damaged: refunded, but not back on the table
        self.assertEqual(self.left(stall), {PEPPERMINT: 2, LAVENDER: 1})
        self.assertEqual(self.sell(stall, [(PEP, 2)])[0], 200)  # brought back and sold again
        self.assertEqual(self.request("GET", "/api/zoho", self.admin)[1]["refunds"], [])
        self.close(stall)
        self.assertEqual(sorted(i["total"] for i in self.fake.invoices.values()), [700.0, 1050.0])
        self.assertEqual((self.report(stall)["state"], self.stock(PEPPERMINT, STALL), self.stock(LAVENDER, STALL)), ("closed", 7, 5))
        self.assertEqual(next(r for r in self.report(stall)["lines"] if r["zoho"] == LAVENDER)["damaged"], 1)
        self.give_back(kept, {"PEP10": 1})  # after closing it is invoiced, so this one does need entering
        self.assertEqual(len(self.request("GET", "/api/zoho", self.admin)[1]["refunds"]), 1)

    def test_more_stock_can_be_added_and_sent_back(self):
        stall = self.make({PEPPERMINT: 5})
        self.sell(stall, [(PEP, 4)])
        self.assertEqual(self.act("change", id=stall, lines={PEPPERMINT: 8, LAVENDER: 3})[0], 200)
        self.assertEqual((self.left(stall), self.stall_stock(), self.stall_stock(LAVENDER)), ({PEPPERMINT: 4, LAVENDER: 3}, 4, 2))
        self.assertEqual(self.act("change", id=stall, lines={PEPPERMINT: 3})[1]["error"], "4 of Peppermint Oil 10ml are already sold, so the list cannot hold fewer.")
        self.assertEqual(self.act("change", id=stall, lines={PEPPERMINT: 13})[0], 400)
        self.assertEqual(self.act("change", id=stall, lines={PEPPERMINT: 4, LAVENDER: 0})[0], 200)
        self.assertEqual((self.left(stall), self.stall_stock(), self.stall_stock(LAVENDER)), ({PEPPERMINT: 0}, 8, 5))
        self.assertEqual([(l["item_id"], l["quantity"]) for l in self.order()["line_items"]], [(PEPPERMINT, 4)])

    def test_an_offline_sale_that_arrives_after_closing_is_invoiced_by_itself(self):
        stall = self.make({PEPPERMINT: 5}, CHENNAI)
        self.close(stall)
        self.assertEqual(self.sell(stall, [(PEP, 1)])[1]["code"], "review")
        status, _, sale = self.sell(stall, [(PEP, 1)], check=False)
        self.assertEqual(status, 200)
        self.assertEqual(self.stall_stock(location=CHENNAI), 99)
        self.sync.post_pending()
        self.assertEqual((len(self.fake.invoices), self.stock(PEPPERMINT, CHENNAI), self.stock(PEPPERMINT, STALL)), (1, 99, 12))
        day = datetime.now(timezone.utc).astimezone(zoho.INDIA).date().isoformat()
        self.assertIn("after its stall list was closed", self.request("GET", f"/api/sales?day={day}", self.admin)[1][0]["flags"][0])

    def test_an_offline_sale_beyond_the_list_is_still_kept_and_invoiced(self):
        stall = self.make({PEPPERMINT: 2})
        self.assertEqual(self.sell(stall, [(PEP, 3), (LAV, 1)], check=False)[0], 200)
        self.close(stall)
        self.assertEqual((self.report(stall)["state"], self.stock(PEPPERMINT, STALL), self.stock(LAVENDER, STALL)), ("closed", 9, 4))

    def test_closing_survives_a_zoho_outage_without_doing_anything_twice(self):
        stall = self.make({PEPPERMINT: 8})
        for _ in range(3):
            self.sell(stall, [(PEP, 1)])
        self.fake.down = True
        self.close(stall)
        self.assertEqual(self.report(stall)["state"], "closing")
        self.fake.down = False
        self.fake.fail_next_payment = True
        self.act("retry", id=stall)
        self.sync.post_pending()
        self.act("retry", id=stall)
        self.sync.post_pending()
        self.assertEqual((self.report(stall)["state"], len(self.fake.invoices), len(self.fake.payments), self.stock(PEPPERMINT, STALL)), ("closed", 3, 3, 9))

    def test_a_lost_reply_does_not_make_a_second_order(self):
        self.fake.lose_order_reply = True
        stall = str(uuid4())
        status, _ = self.act("create", id=stall, name="Mall", location=STALL, lines={PEPPERMINT: 5})
        self.assertEqual((status, self.report(stall)["state"], self.stall_stock(), self.left(stall)), (502, "making", 7, None))
        self.assertEqual(self.act("make", id=stall)[0], 200)
        self.assertEqual((len(self.fake.orders), self.left(stall), self.stall_stock()), (1, {PEPPERMINT: 5}, 7))

    def test_an_unfinished_list_can_be_removed(self):
        self.fake.lose_order_reply = True
        stall = str(uuid4())
        self.act("create", id=stall, name="Mall", location=STALL, lines={PEPPERMINT: 5})
        self.assertEqual(self.act("remove", id=stall)[0], 200)
        self.assertEqual((self.order()["status"], self.stall_stock()), ("void", 12))

    def test_an_order_made_in_zoho_becomes_a_list(self):
        line = lambda item, quantity: {"item_id": item, "quantity": quantity, "rate": 300, "location_id": CHENNAI, "quantity_invoiced": 0, "line_item_id": f"z{item}"}
        order = {"salesorder_id": "6500", "salesorder_number": "SO-9", "customer_id": "77", "status": "open", "total": 900, "line_items": [line(PEPPERMINT, 3)]}
        self.fake.orders["6500"] = order
        self.fake.orders["6501"] = {**order, "salesorder_id": "6501", "line_items": [line("21", 1)]}
        self.assertEqual({o["id"] for o in self.act("orders")[1]["orders"]}, {"6500", "6501"})
        self.assertIn("not a TSLC product", self.act("adopt", id=str(uuid4()), order="6501", name="Wrong")[1]["error"])
        stall = str(uuid4())
        self.assertEqual(self.act("adopt", id=stall, order="6500", name="Adyar"), (200, {}))
        self.assertEqual({o["id"] for o in self.act("orders")[1]["orders"]}, {"6501"})
        self.sell(stall, [(PEP, 2)])
        self.close(stall)
        self.assertEqual((self.report(stall)["state"], self.stock(PEPPERMINT, CHENNAI), self.stall_stock(location=CHENNAI)), ("closed", 98, 98))

    def test_phones_with_unsent_sales_are_shown(self):
        stall, device = self.make({PEPPERMINT: 5}), str(uuid4())
        self.request("GET", f"/api/catalog?device={device}&waiting=3&list={stall}", self.cashier)
        self.assertEqual(self.report(stall)["devices"], [{"name": "Asha", "waiting": 3, "minutes": 0, "selling": True}])

    def test_cashiers_can_make_and_close_lists_but_not_change_them(self):
        stall = str(uuid4())
        self.assertEqual(self.act("create", cookie=self.cashier, id=stall, name="Mall", location=STALL, lines={PEPPERMINT: 5}), (200, {}))
        self.assertEqual(self.act("orders", cookie=self.cashier)[0], 200)
        seen = self.request("GET", "/api/stalls", self.cashier)[1]
        self.assertEqual((seen["lists"][0]["lines"][0]["left"], "amount" in seen["lists"][0], "held" in seen), (5, False, False))
        self.assertEqual(self.act("change", cookie=self.cashier, id=stall, lines={PEPPERMINT: 4})[1]["error"],
                         "You can only add stock. The list has 5 of Peppermint Oil 10ml; the admin can lower that.")
        self.assertEqual(self.act("change", cookie=self.cashier, id=stall, lines={PEPPERMINT: 6})[0], 200)
        for action in ("remove", "end-day"):
            self.assertEqual(self.act(action, cookie=self.cashier, id=stall, lines={}, counted={})[0], 403, action)
        self.sell(stall, [(PEP, 1)])
        self.assertEqual(self.act("close", cookie=self.cashier, id=stall, counted={PEPPERMINT: 5}), (200, {}))
        self.sync.post_pending()
        self.assertEqual((self.report(stall)["state"], len(self.fake.invoices)), ("closed", 1))

    def go_on(self, stall, counted, name="Mall, day 2"):
        following = str(uuid4())
        self.assertEqual(self.act("close", id=stall, counted=counted, tomorrow=following, name=name), (200, {}))
        return following

    def test_closing_for_today_goes_on_with_what_is_left(self):
        for location, full in ((CHENNAI, 100), (STALL, 12)):
            with self.subTest(location):
                first = self.make({PEPPERMINT: 10, LAVENDER: 2} if location == STALL else {PEPPERMINT: 10}, location)
                self.sell(first, [(PEP, 4)])
                second = self.go_on(first, {PEPPERMINT: 5, LAVENDER: 2})  # one is missing
                # It can be sold from at once, and the stock is never shown as free in between.
                self.assertEqual((self.left(first), self.left(second)[PEPPERMINT]), (None, 5))
                self.assertLessEqual(self.stall_stock(location=location), full - 10)
                self.assertEqual(self.sell(second, [(PEP, 1)])[0], 200)
                self.sync.post_pending()
                self.assertEqual((self.report(first)["state"], self.report(second)["state"]), ("closed", "open"))
                self.assertEqual((self.stock(PEPPERMINT, location), self.stall_stock(location=location)), (full - 4, full - 4 - 5))
                # Day 2: more stock from the same place, by the cashier.
                self.assertEqual(self.act("change", cookie=self.cashier, id=second, lines={PEPPERMINT: 7})[0], 200)
                self.assertEqual(self.left(second)[PEPPERMINT], 6)
                self.sell(second, [(PEP, 2)])
                third = self.go_on(second, {PEPPERMINT: 4}, "Mall, day 3")
                self.sync.post_pending()
                self.close(third)
                self.assertEqual((self.stock(PEPPERMINT, location), self.stall_stock(location=location)), (full - 7, full - 7))
                self.assertEqual([self.report(entry)["invoices"] for entry in (first, second, third)][2], 0)
        self.assertEqual(len([o for o in self.fake.orders.values() if o["status"] != "void"]), 4)

    def test_going_on_while_zoho_is_down_keeps_selling(self):
        first = self.make({PEPPERMINT: 10})
        self.sell(first, [(PEP, 4)])
        self.fake.down = True
        second = self.go_on(first, {PEPPERMINT: 6})
        self.sync.post_pending()
        self.assertEqual((self.report(first)["state"], self.report(second)["state"], self.stall_stock()), ("closing", "making", 0))
        self.assertEqual(self.sell(second, [(PEP, 2)])[0], 200)
        self.assertEqual(self.act("close", id=second, counted={})[0], 400)
        self.assertEqual(self.act("remove", id=second)[0], 400)
        self.assertEqual(self.act("make", id=second)[0], 502)
        self.fake.down = False
        for _ in range(3):
            with self.ledger.connect() as db:
                db.execute("UPDATE stall_lists SET next_try=0")
                db.execute("UPDATE zoho_sales SET next_try=0")
            self.sync.post_pending()
        self.assertEqual((self.report(first)["state"], self.report(second)["state"], self.left(second)), ("closed", "open", {PEPPERMINT: 4}))
        self.close(second)
        self.assertEqual((self.stock(PEPPERMINT, STALL), self.stall_stock(), len(self.fake.orders)), (6, 6, 2))

    def test_nothing_left_cannot_go_on(self):
        stall = self.make({PEPPERMINT: 2})
        self.sell(stall, [(PEP, 2)])
        self.assertEqual(self.act("close", id=stall, counted={PEPPERMINT: 0}, tomorrow=str(uuid4()), name="x")[0], 400)
        self.assertEqual(self.report(stall)["state"], "open")

    def test_an_office_sale_is_invoiced_at_once_from_the_main_stock(self):
        stall = self.make({PEPPERMINT: 10})
        sale = str(uuid4())
        made = {"id": sale, "device": str(uuid4()), "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "payment": "UPI", "discount": 0,
                "check": True, "office": True, "customer": {"name": "Ravi", "phone": "9876543210"},
                "items": [{"zoho": PEPPERMINT, "sku": "PEP10", "name": "Peppermint Oil 10ml", "price": 35000, "quantity": 3}]}
        # Only 2 are not on the stall list.
        self.assertEqual(self.request("POST", "/api/sales", self.cashier, made)[1]["error"].split(" of ")[0], "Only 2")
        made["items"][0]["quantity"] = 2
        self.assertEqual(self.request("POST", "/api/sales", self.cashier, made)[0], 200)
        self.sync.post_pending()
        invoice, = self.fake.invoices.values()
        self.assertEqual((invoice["total"], invoice["status"], invoice["reference_number"]), (700.0, "paid", "TSLC-" + sale.upper()))
        self.assertIn("Office sale", invoice["notes"])
        self.assertIn("Ravi", invoice["notes"])
        self.assertEqual(self.request("GET", f"/api/invoice?sale={sale}", self.cashier)[1], {"state": "paid", "invoice": invoice["invoice_number"], "paused": False})
        self.assertEqual((self.left(stall), self.stock(PEPPERMINT, STALL), self.stall_stock()), ({PEPPERMINT: 10}, 10, 0))

    def test_a_paused_sync_closes_later(self):
        stall = self.make({PEPPERMINT: 5})
        self.sell(stall, [(PEP, 1)])
        self.sync.set_paused(True)
        self.assertEqual(self.act("create", id=str(uuid4()), name="x", location=STALL, lines={PEPPERMINT: 1})[0], 502)
        self.close(stall)
        self.assertEqual(self.report(stall)["state"], "closing")
        self.sync.set_paused(False)
        self.sync.post_pending()
        self.assertEqual(self.report(stall)["state"], "closed")


class DayInvoiceTest(StallListTest):
    """The same rules with one invoice for the day, which is how the POS starts out."""
    invoice_per = "day"

    test_bills_under_200_share_one_invoice = test_an_offline_sale_that_arrives_after_closing_is_invoiced_by_itself = None
    test_only_what_was_sold_is_invoiced_and_the_rest_is_free_again = test_returns_before_closing_are_not_invoiced = None
    test_closing_survives_a_zoho_outage_without_doing_anything_twice = None

    def plain(self, lines, payment="Cash", **more):
        time.sleep(0.002)
        sale_id = str(uuid4())
        made = more.pop("time", None) or datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        status, _, _ = self.request("POST", "/api/sales", self.cashier, {
            "id": sale_id, "device": str(uuid4()), "time": made, "payment": payment, "discount": 0, **more,
            "items": [{"zoho": item, "sku": sku, "name": name, "price": price, "quantity": quantity} for (item, sku, name, price), quantity in lines]})
        self.assertEqual(status, 200)
        return sale_id

    def test_a_new_install_makes_one_invoice_for_the_day(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from server import Ledger
        with TemporaryDirectory() as folder:
            self.assertEqual(Ledger(Path(folder) / "new.sqlite3").invoice_per(), "day")

    def test_closing_makes_one_invoice_for_all_customers(self):
        stall = self.make({PEPPERMINT: 10, LAVENDER: 4})
        self.sell(stall, [(PEP, 2)], payment="UPI", customer={"name": "Priya", "phone": "9876543210"})
        self.sell(stall, [(PEP, 1), (LAV, 1)], payment="Cash", discount=5000)
        self.sell(stall, [(PEP, 1)], payment="UPI")
        self.sync.post_pending()
        self.assertEqual((self.fake.invoices, self.left(stall)), ({}, {PEPPERMINT: 6, LAVENDER: 3}))
        self.close(stall)
        invoice, = self.fake.invoices.values()
        self.assertEqual((invoice["total"], invoice["status"], len(invoice["line_items"])), (1750.0, "paid", 2))
        self.assertEqual(sorted((p["payment_mode"], p["amount"]) for p in self.fake.payments), [("Bank Transfer", 1050.0), ("Cash", 700.0)])
        self.assertNotIn("Priya", invoice["notes"])  # one customer's details never show on everybody's invoice
        done = self.report(stall)
        self.assertEqual((done["state"], done["bills"], done["invoices"], done["waiting"]), ("closed", 3, 1, 0))
        self.assertEqual((self.stock(PEPPERMINT, STALL), self.stock(LAVENDER, STALL), self.stall_stock()), (8, 4, 8))
        self.assertEqual([(l["quantity"], l["quantity_invoiced"]) for l in self.order()["line_items"]], [(4, 4), (1, 1)])
        self.sync.post_pending()
        self.assertEqual(len(self.fake.invoices), 1)

    def test_an_outage_while_closing_still_makes_one_invoice(self):
        stall = self.make({PEPPERMINT: 8})
        for payment in ("Cash", "UPI", "Card"):
            self.sell(stall, [(PEP, 1)], payment=payment)
        self.fake.down = True
        self.close(stall)
        self.assertEqual(self.report(stall)["state"], "closing")
        self.fake.down, self.fake.fail_next_payment = False, True
        for _ in range(2):
            self.act("retry", id=stall)
            self.sync.post_pending()
        self.assertEqual((self.report(stall)["state"], len(self.fake.invoices), len(self.fake.payments), self.stock(PEPPERMINT, STALL)), ("closed", 1, 3, 9))
        self.assertEqual(sum(p["amount"] for p in self.fake.payments), 1050.0)

    def test_returns_are_left_out_of_the_day_invoice(self):
        stall = self.make({PEPPERMINT: 5, LAVENDER: 2})
        kept = self.sell(stall, [(PEP, 5)])[2]
        self.give_back(kept, {"PEP10": 2})
        undone = self.sell(stall, [(LAV, 1)])[2]
        self.give_back(undone, {"LAV10": 1})
        self.close(stall)
        self.assertEqual(([i["total"] for i in self.fake.invoices.values()], self.report(stall)["state"]), ([1050.0], "closed"))
        self.assertEqual(self.request("GET", "/api/zoho", self.admin)[1]["refunds"], [])

    def test_sales_without_a_list_wait_for_the_end_of_the_day(self):
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="milliseconds")
        with self.ledger.connect() as db:
            db.execute("UPDATE meta SET value='2020-01-01T00:00:00.000+00:00' WHERE key='zoho_since'")
        self.plain([(PEP, 1)], time=yesterday)
        self.plain([(PEP, 2)], time=yesterday, payment="UPI")
        back = self.plain([(PEP, 2)])
        self.plain([(LAV, 1)])
        self.give_back(back, {"PEP10": 1})
        self.assertEqual(self.stall_stock(), 8)  # the returned one can be sold again
        self.assertEqual(self.request("GET", "/api/zoho", self.admin)[1]["refunds"], [])
        self.sync.post_pending()
        self.assertEqual([i["total"] for i in self.fake.invoices.values()], [1050.0])  # yesterday, both bills
        report = self.request("GET", "/api/zoho", self.admin)[1]
        self.assertEqual((report["waiting"], report["held"]), (0, 2))
        self.assertEqual(self.request("GET", "/api/stalls", self.admin)[1]["held"], {"bills": 2, "amount": 110000})
        today = datetime.now(timezone.utc).astimezone(zoho.INDIA).date().isoformat()
        self.assertEqual({sale["zoho"]["state"] for sale in self.request("GET", f"/api/sales?day={today}", self.admin)[1]}, {"day"})
        self.assertEqual(self.act("end-day")[0], 200)
        self.sync.post_pending()
        self.assertEqual(sorted(i["total"] for i in self.fake.invoices.values()), [750.0, 1050.0])
        self.plain([(PEP, 1)])  # sold after that: the next invoice
        self.sync.post_pending()
        self.assertEqual(len(self.fake.invoices), 2)
        self.act("end-day")
        self.sync.post_pending()
        self.assertEqual((len(self.fake.invoices), len({i["reference_number"] for i in self.fake.invoices.values()})), (3, 3))
        self.sync.refresh_catalog(full=True)
        self.assertEqual((self.stock(PEPPERMINT, STALL), self.stall_stock(), self.stall_stock(LAVENDER)), (7, 7, 4))

    def test_a_refused_day_invoice_is_shown_once_and_can_be_retried(self):
        self.plain([(PEP, 1)])
        self.plain([(PEP, 1)], payment="UPI")
        self.fake.reject_invoices = True
        self.act("end-day")
        self.sync.post_pending()
        problem, = self.request("GET", "/api/zoho", self.admin)[1]["problems"]
        self.assertIn("Invoice for 2 bills", problem["message"])
        self.fake.reject_invoices = False
        self.sync.retry(problem["saleId"])
        self.sync.post_pending()
        self.assertEqual((len(self.fake.invoices), self.request("GET", "/api/zoho", self.admin)[1]["problems"]), (1, []))

    def test_a_late_sale_waits_for_the_day_invoice_of_its_own_place(self):
        stall = self.make({PEPPERMINT: 5}, CHENNAI)
        self.close(stall)
        self.assertEqual(self.sell(stall, [(PEP, 1)], check=False)[0], 200)
        self.assertEqual(self.stall_stock(location=CHENNAI), 99)
        self.act("end-day")
        self.sync.post_pending()
        self.assertEqual((len(self.fake.invoices), self.stock(PEPPERMINT, CHENNAI), self.stock(PEPPERMINT, STALL)), (1, 99, 12))

    def test_a_split_payment_is_paid_both_ways_in_zoho(self):
        stall = self.make({PEPPERMINT: 10})
        bad = {"Cash": 10000, "UPI": 10000}
        self.assertEqual(self.sell(stall, [(PEP, 2)], payment="Split", split=bad)[1]["error"], "The two amounts must add up to the total.")
        self.assertEqual(self.sell(stall, [(PEP, 2)], payment="Split", split={"Cash": 70000})[0], 400)
        self.assertEqual(self.sell(stall, [(PEP, 2)], payment="Split", split={"Cash": 20000, "UPI": 50000})[0], 200)
        self.sell(stall, [(PEP, 1)], payment="Card")
        self.close(stall)
        invoice, = self.fake.invoices.values()
        self.assertEqual((invoice["total"], invoice["status"]), (1050.0, "paid"))
        self.assertEqual(sorted((p["payment_mode"], p["amount"]) for p in self.fake.payments), [("Bank Transfer", 500.0), ("Cash", 200.0), ("Credit Card", 350.0)])
        self.assertEqual(self.report(stall)["takings"], {"Cash": 20000, "UPI": 50000, "Card": 35000})

    def test_an_office_sale_paid_two_ways_gets_two_payments_once(self):
        sale = self.plain([(PEP, 2)], payment="Split", split={"UPI": 30000, "Card": 40000}, office=True)
        self.fake.fail_next_payment = True
        self.sync.post_pending()
        self.sync.retry(sale)
        self.sync.post_pending()
        invoice, = self.fake.invoices.values()
        self.assertEqual(invoice["status"], "paid")
        self.assertIn("UPI ₹300.00 and Card ₹400.00", invoice["notes"])
        self.assertEqual(sorted((p["payment_mode"], p["amount"]) for p in self.fake.payments), [("Bank Transfer", 300.0), ("Credit Card", 400.0)])

    def test_the_cash_count_shows_the_admin_any_gap(self):
        stall = self.make({PEPPERMINT: 10})
        self.sell(stall, [(PEP, 2)])                                        # ₹700 cash
        self.sell(stall, [(PEP, 1)], payment="Split", split={"Cash": 5000, "UPI": 30000})
        kept = self.sell(stall, [(PEP, 1)])[2]
        self.give_back(kept, {"PEP10": 1})                                  # ₹350 handed back
        self.assertEqual(self.act("close", cookie=self.cashier, id=stall, counted={}, cash={"counted": "lots"})[0], 400)
        self.assertEqual(self.act("close", cookie=self.cashier, id=stall, counted={}, cash={"start": 100000, "counted": 170000}), (200, {}))
        cash = self.report(stall)["cash"]
        self.assertEqual(cash, {"start": 100000, "counted": 170000, "expected": 175000})  # ₹50 short
        seen = next(entry for entry in self.request("GET", "/api/stalls", self.cashier)[1]["lists"] if entry["id"] == stall)
        self.assertEqual((seen["cash"], "takings" in seen), ({"start": 100000, "counted": 170000}, False))

    def test_the_stall_report_covers_every_day(self):
        first = self.make({PEPPERMINT: 10, LAVENDER: 4})
        self.sell(first, [(PEP, 3)])
        self.sell(first, [(PEP, 1), (LAV, 1)])
        second = self.go_on(first, {PEPPERMINT: 6, LAVENDER: 3})
        self.sync.post_pending()
        with self.ledger.connect() as db:  # as if the first day's sales were yesterday
            for sale_id, payload in db.execute("SELECT id, payload FROM sales").fetchall():
                db.execute("UPDATE sales SET payload=?, day=? WHERE id=?", (payload.replace(datetime.now(timezone.utc).date().isoformat(), "2026-12-31"), "2026-12-31", sale_id))
        self.sell(second, [(LAV, 2)])
        report = self.report(second)
        self.assertEqual([(d["bills"], d["units"]) for d in report["days"]], [(2, 5), (1, 2)])
        self.assertEqual(report["best"][0], {"name": "Peppermint Oil 10ml", "sold": 4})
        self.assertEqual((len(report["best"]), report["slow"]), (2, []))
        self.assertEqual(self.report(first)["days"], report["days"])
        seen = next(entry for entry in self.request("GET", "/api/stalls", self.cashier)[1]["lists"] if entry["id"] == second)
        self.assertNotIn("amount", seen["days"][0])

    def test_the_admin_chooses_how_sales_are_invoiced(self):
        self.assertEqual(self.request("POST", "/api/settings", self.cashier, {"invoicePer": "bill"})[0], 403)
        self.assertEqual(self.request("POST", "/api/settings", self.admin, {"invoicePer": "bill"})[0], 200)
        self.plain([(PEP, 1)])
        self.sync.post_pending()
        self.assertEqual(len(self.fake.invoices), 1)


class StallListInventoryTest(StallListTest):
    app = "inventory"


if __name__ == "__main__":
    unittest.main()
