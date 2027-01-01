"""A shop without Zoho: one product list and stock on its own server, shared by every device."""
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from pathlib import Path
from uuid import uuid4

from server import Ledger, POSServer
from test_browser import ADMIN, CASHIER, sync_playwright

SOAP = {"name": "Neem soap", "sku": "NEEM-100", "barcode": "8901234567890", "price": 12000, "stock": 5}


class ShopCase(unittest.TestCase):
    def setUp(self):
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        self.folder = Path(files.name)
        self.ledger = Ledger(self.folder / "ledger.sqlite3")
        self.ledger.save_passwords({"admin": ADMIN})
        self.ledger.add_cashier("Asha", CASHIER)
        self.server = POSServer(0, self.ledger, zoho_config=self.folder / "zoho.json")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"


class SharedProductsTest(ShopCase):
    def setUp(self):
        super().setUp()
        self.admin, self.asha = self.sign_in("admin", ADMIN), self.sign_in("cashier", CASHIER)

    def request(self, method, path, body=None, cookie=""):
        conn = HTTPConnection("127.0.0.1", self.server.server_port)
        try:
            headers = {"Cookie": cookie}
            if body is not None:
                headers.update({"Content-Type": "application/json", "Origin": self.url.rstrip("/")})
            conn.request(method, path, None if body is None else json.dumps(body), headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read()), response.getheader("Set-Cookie")
        finally:
            conn.close()

    def sign_in(self, role, password):
        return self.request("POST", "/api/login", {"role": role, "name": "Asha", "password": password})[2].split(";", 1)[0]

    def change(self, action, cookie=None, **body):
        return self.request("POST", "/api/products", {"action": action, **body}, cookie or self.admin)[:2]

    def catalog(self):
        return self.request("GET", "/api/catalog", cookie=self.asha)[1]

    def stock(self, sku="NEEM-100"):
        return {product["sku"]: product["stock"] for product in self.ledger.products()}.get(sku)

    def sell(self, quantity=1, *, price=12000, check=True, when=None, sale_id=None, sku="NEEM-100"):
        sale = {"id": sale_id or str(uuid4()), "device": str(uuid4()), "time": (when or datetime.now(timezone.utc)).isoformat(), "payment": "Cash",
                "discount": 0, "items": [{"sku": sku, "name": "Neem soap", "price": price, "quantity": quantity}], "check": check}
        return (*self.request("POST", "/api/sales", sale, self.asha)[:2], sale)

    def test_every_device_sees_the_list_once_the_admin_adds_a_product(self):
        self.assertEqual(self.catalog()["source"], "manual")
        self.assertEqual(self.change("add", products=[SOAP])[0], 200)
        answer = self.catalog()
        self.assertEqual(answer["source"], "shared")
        self.assertEqual([(p["sku"], p["price"], p["stock"]) for p in answer["products"]], [("NEEM-100", 12000, 5)])
        self.assertEqual(self.change("remove", sku="neem-100")[0], 200)
        self.assertEqual((self.catalog()["source"], self.catalog()["products"]), ("shared", []))

    def test_only_the_admin_changes_products(self):
        for action, body in (("add", {"products": [SOAP]}), ("move", {"id": str(uuid4()), "sku": "NEEM-100", "delta": 1}), ("remove", {"sku": "NEEM-100"})):
            self.assertEqual(self.change(action, self.asha, **body)[0], 403)
        self.assertEqual(self.request("POST", "/api/settings", {"business": "Mine"}, self.asha)[0], 403)

    def test_a_sale_takes_stock_once_and_two_devices_cannot_sell_the_last_one(self):
        self.change("add", products=[SOAP])
        status, _, sale = self.sell(4)
        self.assertEqual((status, self.stock()), (200, 1))
        self.assertEqual(self.request("POST", "/api/sales", sale, self.asha)[0], 200)  # the answer was lost and it is sent again
        self.assertEqual(self.stock(), 1)
        status, answer, _ = self.sell(2)
        self.assertEqual((status, answer["code"]), (409, "review"))
        self.assertIn("Only 1 of Neem soap left", answer["error"])
        self.assertEqual(self.stock(), 1)

    def test_an_offline_sale_is_kept_with_a_note(self):
        self.change("add", products=[SOAP])
        status, _, sale = self.sell(7, price=11000, check=False)
        self.assertEqual((status, self.stock()), (200, -2))
        saved = self.ledger.history(self.ledger.day(sale["time"]))[0]
        self.assertEqual(saved["flags"], ["Sold 7 of Neem soap with 5 in stock", "Neem soap sold at ₹110.00; list price ₹120.00"])
        self.assertIn("Only 0 of Neem soap left", self.sell(1)[1]["error"])

    def test_a_sale_from_before_the_list_does_not_lower_it(self):
        self.change("add", products=[SOAP])
        self.sell(2, check=False, when=datetime.now(timezone.utc) - timedelta(hours=1))
        self.assertEqual(self.stock(), 5)

    def test_a_restocked_return_goes_back_on_the_list_once(self):
        self.change("add", products=[SOAP])
        _, _, sale = self.sell(3)
        refund = {"id": str(uuid4()), "saleId": sale["id"], "quantities": {"NEEM-100": 2}, "restock": True}
        for _ in range(2):
            self.assertEqual(self.request("POST", "/api/refunds", refund, self.admin)[0], 200)
        self.assertEqual(self.stock(), 4)
        self.request("POST", "/api/refunds", {**refund, "id": str(uuid4()), "quantities": {"NEEM-100": 1}, "restock": False}, self.admin)
        self.assertEqual(self.stock(), 4)

    def test_moving_and_uploading_stock(self):
        self.change("add", products=[SOAP])
        move = {"id": str(uuid4()), "sku": "NEEM-100", "delta": 10}
        for _ in range(2):
            self.assertEqual(self.change("move", **move)[0], 200)
        self.assertEqual(self.stock(), 15)
        self.assertEqual(self.change("move", id=str(uuid4()), sku="NEEM-100", delta=-16)[0], 400)
        rows = [{**SOAP, "price": 13000, "stock": None}, {"name": "Tulsi oil", "sku": "TULSI", "barcode": "", "price": 25000, "stock": 3}]
        self.assertEqual(self.change("import", products=rows)[0], 200)
        self.assertEqual({p["sku"]: (p["price"], p["stock"]) for p in self.ledger.products()}, {"NEEM-100": (13000, 15), "TULSI": (25000, 3)})

    def test_mistakes_are_refused_whole(self):
        self.change("add", products=[SOAP])
        good = {"name": "Tulsi oil", "sku": "TULSI", "barcode": "", "price": 25000, "stock": 3}
        for action, rows, words in (
            ("add", [{**SOAP, "barcode": ""}], "already used"), ("import", [good, {**good, "sku": "X", "barcode": SOAP["barcode"]}], "already used by Neem soap"),
            ("import", [good, {**good, "sku": "tulsi"}], "more than once"), ("import", [good, {**good, "sku": "Y", "price": -1}], "Row 3"),
            ("import", [good, {**good, "sku": "Z", "stock": 1.5}], "whole number"), ("add", [], "between 1 and"),
        ):
            status, answer = self.change(action, products=rows)
            self.assertIn(status, (400, 409))
            self.assertIn(words, answer["error"])
        self.assertEqual([p["sku"] for p in self.ledger.products()], ["NEEM-100"])

    def test_the_shop_has_its_own_name(self):
        self.assertEqual({k: self.catalog()[k] for k in ("business", "receiptPrefix")}, {"business": "", "receiptPrefix": "SM"})
        self.assertEqual(self.request("POST", "/api/settings", {"business": "  Green   Leaf "}, self.admin)[0], 200)
        self.assertEqual(self.request("GET", "/api/session")[1]["business"], "Green Leaf")
        self.assertEqual(self.request("POST", "/api/settings", {"business": " "}, self.admin)[0], 400)

    def test_a_pos_already_in_use_keeps_its_name_and_receipt_numbers(self):
        with self.ledger.connect() as db:
            db.execute("DELETE FROM meta WHERE key IN ('business', 'receipt_prefix')")
        self.assertEqual(Ledger(self.ledger.path).business(), {"business": "The Slow Life Co.", "receiptPrefix": "TSLC"})


@unittest.skipUnless(sync_playwright, "needs playwright")
class ShopBrowserTest(ShopCase):
    @classmethod
    def setUpClass(cls):
        cls.play = sync_playwright().start()
        cls.browser = cls.play.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.play.stop()

    def device(self, role):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(10_000)
        page.on("pageerror", lambda error: self.fail(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(self.url)
        page.select_option("#login-form [name=role]", role)
        if role == "cashier":
            page.fill("#login-form [name=name]", "Asha")
        page.fill("#login-form [name=password]", CASHIER if role == "cashier" else ADMIN)
        page.click("#login-form .primary")
        page.wait_for_selector("#checkout:not([hidden])")
        return page

    def test_a_new_shop_sells_without_zoho(self):
        admin = self.device("admin")
        self.assertEqual(admin.inner_text("#business-name"), "StallMate")
        admin.click("nav [data-view=settings]")
        self.assertIn("Optional", admin.inner_text("#zoho-banner"))
        admin.click("[data-open=business-settings]")
        admin.fill("#business-form [name=business]", "Green Leaf")
        admin.click("#business-form .primary")
        admin.wait_for_selector("#business-name:has-text('Green Leaf')")

        admin.click("nav [data-view=inventory]")
        admin.click("#show-add-product")
        for field, value in (("name", "Neem soap"), ("sku", "NEEM-100"), ("price", "120"), ("stock", "5")):
            admin.fill(f"#add-product [name={field}]", value)
        admin.click("#add-product [type=submit]")
        admin.wait_for_selector("#stock-list :text('5 left')")
        admin.click("#show-import")
        admin.set_input_files("#import-products [name=file]", {"name": "p.csv", "mimeType": "text/csv", "buffer": "\ufeffName,SKU,Price,Stock\r\n\"Tulsi oil, 50ml\",TULSI,\"1,250.50\",3\r\nNeem soap,neem-100,130,\r\n".encode()})
        admin.click("#import-products [type=submit]")
        admin.wait_for_selector("#stock-list :text('Tulsi oil, 50ml')")
        self.assertEqual({p["sku"]: (p["price"], p["stock"]) for p in self.ledger.products()}, {"NEEM-100": (13000, 5), "TULSI": (125050, 3)})

        asha = self.device("cashier")
        asha.click(".product:has-text('Neem soap')")
        asha.click(".product:has-text('Neem soap')")
        asha.click("#bill [type=submit]")
        asha.wait_for_selector("#receipt-dialog[open]")
        receipt = asha.inner_text("#receipt")
        self.assertIn("Green Leaf", receipt)
        self.assertIn("SM-", receipt)
        self.assertNotIn("Slow Life", receipt)
        self.assertEqual({p["sku"]: p["stock"] for p in self.ledger.products()}["NEEM-100"], 3)
        asha.click("#receipt-dialog form button >> nth=0")
        asha.click("nav [data-view=inventory]")
        self.assertFalse(asha.is_visible("#show-add-product"))
        self.assertEqual(asha.locator("#stock-list form").count(), 0)

        row = "#stock-list article:has-text('Neem soap')"
        admin.fill(f"{row} input", "10")
        admin.click(f"{row} button:has-text('Move units')")
        admin.wait_for_selector(f"{row} :text('13 left')")
        admin.click(f"{row} button:has-text('Edit')")
        admin.fill("#add-product [name=price]", "140")
        admin.click("#add-product [type=submit]")
        admin.wait_for_selector(f"{row} :text('140.00')")
        self.assertEqual({p["sku"]: p["stock"] for p in self.ledger.products()}["NEEM-100"], 13)
        self.assertNotIn("zoho", admin.inner_text("#inventory").lower())
        if os.environ.get("SHOTS"):
            admin.screenshot(path=os.environ["SHOTS"] + "/sm-stock.png", full_page=True)
            admin.click("nav [data-view=settings]")
            admin.wait_for_timeout(600)
            admin.screenshot(path=os.environ["SHOTS"] + "/sm-settings.png", full_page=True)


if __name__ == "__main__":
    unittest.main()
