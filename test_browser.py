"""The checkout screen in a real browser, online and offline. Skipped when Playwright is not installed."""
import json
import tempfile
import threading
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import zoho
from server import INDIA, Ledger, POSServer, normalized_sale
from test_zoho import STALL, FakeZoho

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ADMIN, CASHIER = "admin-pw-1", "asha-pw"
READ = """() => new Promise(done => { const open = indexedDB.open('slowlife-stall-pos', 1); open.onsuccess = () => {
  const get = open.result.transaction('register').objectStore('register').get('state'); get.onsuccess = () => done(get.result ?? {}); }; })"""
WRITE = """change => new Promise(done => { const open = indexedDB.open('slowlife-stall-pos', 1); open.onsuccess = () => {
  const tx = open.result.transaction('register', 'readwrite'); const store = tx.objectStore('register'); const get = store.get('state');
  get.onsuccess = () => store.put({ ...get.result, ...change }, 'state'); tx.oncomplete = () => done(); }; })"""


@unittest.skipUnless(sync_playwright, "needs playwright")
class BrowserCase(unittest.TestCase):
    invoice_per = "bill"

    @classmethod
    def setUpClass(cls):
        cls.play = sync_playwright().start()
        cls.browser = cls.play.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.play.stop()

    def setUp(self):
        self.fake = FakeZoho()
        self.fake.contacts.append({"contact_id": "80", "contact_name": "Counter Sales", "contact_type": "customer", "notes": ""})
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        self.addCleanup(self.fake.server_close)
        self.addCleanup(self.fake.shutdown)
        self.addCleanup(setattr, zoho, "INDIA_ACCOUNTS", zoho.INDIA_ACCOUNTS)
        zoho.INDIA_ACCOUNTS = f"http://127.0.0.1:{self.fake.server_port}"
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        folder = Path(files.name)
        self.ledger = Ledger(folder / "ledger.sqlite3")
        self.ledger.keep_tslc()
        self.ledger.set_invoice_per(self.invoice_per)
        self.ledger.save_passwords({"admin": ADMIN})
        self.ledger.add_cashier("Asha", CASHIER)
        connector = zoho.ZohoConnector(folder / "zoho.json")
        connector.sign_in("id", "secret", "good-code")
        connector.organization("1")
        connector.customers("Counter")
        zoho.save_config(folder / "zoho.json", connector.config(STALL, "80", True))
        self.sync = zoho.ZohoSync(zoho.load_config(folder / "zoho.json"), self.ledger)
        self.sync.client.min_interval = 0
        self.sync.refresh_catalog(True)
        self.sync.start()
        self.addCleanup(self.sync.finish)
        self.server = POSServer(0, self.ledger, self.sync, zoho_config=folder / "zoho.json")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        self.problems = []

    def device(self, role="cashier"):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(10_000)
        page.on("pageerror", lambda error: self.problems.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(self.url)
        self.sign_in(page, role)
        page.evaluate("navigator.serviceWorker.ready.then(() => true)")
        page.wait_for_timeout(500)
        return context, page

    def sign_in(self, page, role="cashier"):
        page.select_option("#login-form [name=role]", role)
        if role == "cashier":
            page.fill("#login-form [name=name]", "Asha")
        page.fill("#login-form [name=password]", CASHIER if role == "cashier" else ADMIN)
        page.click("#login-form .primary")
        page.wait_for_selector(".product")

    def add(self, page, name, times=1):
        for _ in range(times):
            page.click(f".product:has-text('{name}')")

    def record(self, page):
        page.click("#bill [type=submit]")
        page.wait_for_selector("#receipt-dialog[open]")
        page.click("#receipt-dialog form button >> nth=0")

    def uploaded(self, page):
        page.wait_for_selector("#sync-status:empty", state="attached", timeout=20_000)

    def sales(self):
        with self.ledger.connect() as db:
            return db.execute("SELECT COUNT(*) FROM sales").fetchone()[0]


@unittest.skipUnless(sync_playwright, "needs playwright")
class BrowserTest(BrowserCase):
    def test_online_sale_reaches_the_server_at_once(self):
        _, page = self.device()
        self.add(page, "Peppermint", 2)
        self.record(page)
        self.assertEqual(self.sales(), 1)
        self.assertEqual(page.evaluate(READ)["pending"], [])
        self.assertEqual(page.inner_text("#cart").strip(), "No products yet. Tap a product or scan it to add it.")
        self.assertEqual(self.problems, [])

    def test_storage_closed_by_the_phone_is_opened_again(self):
        # iPhones close a page's storage while it sleeps: "The database connection is closing."
        context = self.browser.new_context()
        self.addCleanup(context.close)
        context.add_init_script("""window.stores = []; const open = IDBFactory.prototype.open;
          IDBFactory.prototype.open = function (...args) { const request = open.apply(this, args);
            request.addEventListener('success', () => window.stores.push(request.result)); return request; };""")
        page = context.new_page()
        page.set_default_timeout(10_000)
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(self.url)
        page.wait_for_selector("#login-form")
        page.wait_for_timeout(500)
        sleep = "() => { for (const store of window.stores.splice(0)) store.close(); }"
        page.evaluate(sleep)
        self.sign_in(page)
        self.assertEqual(page.inner_text("#notice"), "")
        page.evaluate(sleep)
        self.add(page, "Peppermint")
        self.record(page)
        self.assertEqual((self.sales(), page.evaluate(READ)["pending"]), (1, []))
        # Lost in the middle of saving: the change is made once, not twice or never.
        page.evaluate("""() => { const put = IDBObjectStore.prototype.put; let failed = false;
          IDBObjectStore.prototype.put = function (...args) { const request = put.apply(this, args);
            if (!failed) { failed = true; this.transaction.abort(); } return request; }; }""")
        self.add(page, "Lavender")
        self.record(page)
        self.assertEqual(self.sales(), 2)
        self.assertEqual({p["sku"]: p["stock"] for p in page.evaluate(READ)["products"]}["LAV10"], 4)

    def test_offline_reopen_sell_and_catch_up(self):
        context, page = self.device()
        context.set_offline(True)
        self.add(page, "Peppermint")
        self.record(page)
        page.reload()
        page.wait_for_selector(".product")
        self.assertIn("No connection", page.inner_text("#notice"))
        self.assertEqual(page.inner_text("#session-label"), "Asha")
        self.assertFalse(page.is_visible("nav button[data-view=sales]"))
        self.add(page, "Peppermint")
        self.record(page)
        self.assertEqual(len(page.evaluate(READ)["pending"]), 2)
        self.assertEqual(self.sales(), 0)
        context.set_offline(False)
        self.uploaded(page)
        self.assertEqual(self.sales(), 2)
        self.assertEqual(self.problems, [])

    def test_offline_sign_out_is_final(self):
        context, page = self.device()
        context.set_offline(True)
        page.click("#sign-out")
        page.wait_for_selector("#login-form")
        page.reload()
        page.wait_for_selector("#login-form")
        self.assertFalse(page.is_visible("#register"))
        context.set_offline(False)
        page.reload()
        page.wait_for_timeout(1000)
        self.assertFalse(page.is_visible("#register"))  # the old sign-in was ended on the server too
        self.assertEqual(self.server.sessions, {})
        self.sign_in(page)

    def test_old_saved_sign_in_does_not_open_offline(self):
        context, page = self.device()
        page.evaluate(WRITE, {"session": {"role": "cashier", "id": "x", "name": "Asha", "until": 1}})
        context.set_offline(True)
        page.reload()
        page.wait_for_selector("#login-form")
        self.assertFalse(page.is_visible("#register"))

    def test_last_unit_sold_on_another_device(self):
        _, first = self.device()
        _, second = self.device()
        self.add(first, "Peppermint", 12)
        self.add(second, "Peppermint", 12)
        self.record(first)
        second.click("#bill [type=submit]")
        second.wait_for_selector("#notice:has-text('Sale not recorded')")
        self.assertIn("Only 0 of Peppermint", second.inner_text("#notice"))
        self.assertFalse(second.is_visible("#receipt-dialog"))
        self.assertIn("Peppermint", second.inner_text("#cart"))
        self.assertEqual(second.evaluate(READ)["pending"], [])
        self.assertEqual(self.sales(), 1)

    def test_server_down_saves_the_sale_on_the_device(self):
        context, page = self.device()
        context.route("**/api/sales", lambda route: route.abort())
        self.add(page, "Peppermint")
        self.record(page)
        self.assertEqual(len(page.evaluate(READ)["pending"]), 1)
        context.unroute("**/api/sales")
        page.evaluate("window.dispatchEvent(new Event('online'))")
        self.uploaded(page)
        self.assertEqual(self.sales(), 1)

    def test_lost_answer_records_the_sale_once(self):
        context, page = self.device()

        def lose(route):
            route.fetch()
            route.abort()
        context.route("**/api/sales", lose)
        self.add(page, "Peppermint")
        self.record(page)
        self.assertEqual((self.sales(), len(page.evaluate(READ)["pending"])), (1, 1))
        context.unroute("**/api/sales")
        page.evaluate("window.dispatchEvent(new Event('online'))")
        self.uploaded(page)
        self.assertEqual(self.sales(), 1)
        self.sync.wake.set()
        page.wait_for_timeout(1500)
        self.assertEqual(len(self.fake.invoices), 1)

    def test_refused_sale_is_set_aside_and_others_go_through(self):
        context, page = self.device("admin")
        line = {"sku": "PEP10", "name": "Peppermint Oil 10ml", "price": 35000, "quantity": 1, "zoho": "11", "net": 35000}
        sale = {"id": "11111111-1111-4111-8111-111111111111", "time": page.evaluate("new Date().toISOString()"), "payment": "Cash", "discount": 0,
                "subtotal": 35000, "total": 35000, "items": [line], "returns": []}
        page.evaluate(WRITE, {"pending": [{**sale, "payment": "Cheque"}, {**sale, "id": "22222222-2222-4222-8222-222222222222"}]})
        page.reload()
        page.wait_for_selector("#refused:visible")
        self.assertEqual(self.sales(), 1)
        self.assertEqual(len(page.evaluate(READ)["pending"]), 1)
        page.click("#refused button:has-text('Remove')")
        page.wait_for_selector("#refused", state="hidden")
        self.assertEqual(page.evaluate(READ)["pending"], [])

    def test_discount_in_percent_reaches_zoho_in_rupees(self):
        self.ledger.set_max_discount(25)
        _, page = self.device()
        self.add(page, "Peppermint", 3)
        page.fill("#bill [name=discount]", "25")
        self.assertEqual(page.inner_text("#total"), "₹1,025.00")  # rupees until % is chosen
        page.click("#discount-unit [data-value='%']")
        self.assertEqual((page.inner_text("#discount-amount"), page.inner_text("#total")), ("₹262.50 off", "₹787.50"))
        self.add(page, "Peppermint")  # follows the bill
        self.assertEqual(page.inner_text("#total"), "₹1,050.00")
        for wrong, text in (("26", "up to 25%"), ("120", "0 to 100%")):
            page.fill("#bill [name=discount]", wrong)
            self.assertTrue(page.is_disabled("#bill [type=submit]"))
            self.assertIn(text, page.inner_text("#discount-amount") + page.inner_text("#discount-limit"))
        page.fill("#bill [name=discount]", "25")
        page.click("#bill [type=submit]")
        page.wait_for_selector("#receipt-dialog[open]")
        self.assertIn("350.00", page.inner_text("#receipt"))
        page.click("#receipt-dialog form button >> nth=0")
        self.assertEqual((page.input_value("#bill [name=discount]"), page.get_attribute("#discount-unit [data-value='%']", "aria-pressed")), ("0", "true"))
        self.sync.wake.set()
        page.wait_for_timeout(1500)
        invoice, = self.fake.invoices.values()
        self.assertEqual([(float(line["rate"]), line["quantity"], float(line["discount"])) for line in invoice["line_items"]], [(350.0, 4, 350.0)])
        page.click("#sign-out")
        page.wait_for_selector("#login-form")
        self.sign_in(page)
        self.assertEqual(page.get_attribute("#discount-unit [data-value='₹']", "aria-pressed"), "true")
        self.assertEqual(self.problems, [])

    def test_discount_on_one_item_only(self):
        _, page = self.device()
        self.add(page, "Peppermint", 2)
        self.add(page, "Lavender")
        page.click("#discount-scope [data-value=item]")
        self.assertFalse(page.is_visible("#discount-value"))
        mint, lavender = page.get_by_label("Discount on Peppermint Oil 10ml", exact=True), page.get_by_label("Discount on Lavender Oil 10ml", exact=True)
        lavender.fill("50")
        self.assertEqual((page.inner_text("#item-discount-total"), page.inner_text("#total")), ("₹50.00 off", "₹1,050.00"))
        self.assertIn("₹400.00 ₹350.00", page.inner_text("#cart"))
        # typing is not interrupted by the regular refresh, and Enter does not record the sale
        page.evaluate("window.dispatchEvent(new Event('online'))")
        page.wait_for_timeout(700)
        self.assertTrue(lavender.evaluate("node => node === document.activeElement"))
        page.keyboard.press("Enter")
        page.wait_for_timeout(300)
        self.assertEqual(self.sales(), 0)
        # another product, in percent; adding one more keeps what was typed
        page.locator(".cart-line", has_text="Peppermint").get_by_role("button", name="Percent").click()
        mint.fill("10")
        self.add(page, "Peppermint")
        self.assertEqual((mint.input_value(), page.inner_text("#total")), ("10", "₹1,295.00"))
        for wrong in ("500", "", "abc"):
            lavender.fill(wrong)
            self.assertTrue(page.is_disabled("#bill [type=submit]"), wrong)
        # back to the whole bill, and to the items again
        page.click("#discount-scope [data-value=bill]")
        self.assertEqual(page.inner_text("#total"), "₹1,450.00")
        page.click("#discount-scope [data-value=item]")
        lavender.fill("50")
        page.click("#bill [type=submit]")
        page.wait_for_selector("#receipt-dialog[open]")
        receipt = page.inner_text("#receipt")
        self.assertIn("Total discount", receipt)
        self.assertIn("155.00", receipt)
        page.click("#receipt-dialog form button >> nth=0")
        self.assertTrue(page.is_visible("#discount-value"))  # the next bill starts with the whole bill
        self.sync.wake.set()
        page.wait_for_timeout(1500)
        invoice, = self.fake.invoices.values()
        self.assertEqual({line["item_id"]: float(line.get("discount", 0)) for line in invoice["line_items"]}, {"11": 105.0, "12": 50.0})
        self.assertEqual(self.problems, [])

    def test_item_discount_follows_the_cashier_limit_and_works_offline(self):
        self.ledger.set_max_discount(10)
        context, page = self.device()
        context.set_offline(True)
        self.add(page, "Peppermint")
        self.add(page, "Lavender")
        page.click("#discount-scope [data-value=item]")
        lavender = page.get_by_label("Discount on Lavender Oil 10ml", exact=True)
        lavender.fill("41")  # 5.5% of the bill, but more than 10% of this product
        self.assertTrue(page.is_disabled("#bill [type=submit]"))
        self.assertIn("up to 10% on an item", page.inner_text("#discount-limit"))
        lavender.fill("40")
        self.record(page)
        context.set_offline(False)
        self.uploaded(page)
        with self.ledger.connect() as db:
            sale = json.loads(db.execute("SELECT payload FROM sales").fetchone()[0])
        self.assertEqual([(line["sku"], line["net"]) for line in sale["items"]], [("PEP10", 35000), ("LAV10", 36000)])
        self.assertNotIn("flags", sale)

    def test_settings_discount_limit_and_backup(self):
        _, admin = self.device("admin")
        admin.click("nav button[data-view=settings]")
        admin.click(".banner[data-open=discount-settings]")
        admin.fill("#discount-form [name=maxDiscount]", "10")
        admin.click("#discount-form .primary")
        admin.wait_for_selector("#notice:has-text('Saved')")
        admin.click("#discount-settings .back")
        admin.wait_for_selector("#discount-banner:has-text('10%')")
        with admin.expect_download() as download:
            admin.click("#download-backup")
        self.assertTrue(Path(download.value.path()).read_bytes().startswith(b"SQLite format 3"))
        _, cashier = self.device()
        self.add(cashier, "Peppermint")
        cashier.fill("#bill [name=discount]", "36")
        self.assertTrue(cashier.is_disabled("#bill [type=submit]"))
        self.assertIn("up to 10%", cashier.inner_text("#discount-limit"))
        cashier.fill("#bill [name=discount]", "35")
        self.record(cashier)
        self.assertEqual(self.problems, [])

    def test_items_sold_by_cashier_day_by_day_and_in_total(self):
        self.ledger.add_cashier("Meena", "meena-pw")
        people = {c["name"]: {"id": c["id"], "name": c["name"]} for c in self.ledger.cashiers()}
        today = datetime.now(INDIA).date()

        def sell(name, ago, *items):
            moment = datetime.combine(today - timedelta(days=ago), datetime.min.time(), INDIA)
            sale = normalized_sale({"id": str(uuid4()), "device": str(uuid4()), "time": moment.isoformat(), "payment": "Cash", "discount": 0,
                                    "items": [{"sku": sku, "name": product, "price": price, "quantity": n} for sku, product, price, n in items]})
            sale["cashier"] = people[name]
            with self.ledger.connect() as db:
                db.execute("INSERT INTO sales VALUES (?, ?, ?, ?)", (sale["id"], sale["device"], Ledger.day(sale["time"]), json.dumps(sale)))
            return sale["id"]
        wash, balm = ("FW", "Green Tea Facewash", 17700), ("LB", "=Beetroot Lipbalm", 17700)
        sell("Asha", 0, (*wash, 3), (*balm, 1))
        sell("Meena", 0, (*wash, 2))
        old = sell("Asha", 2, (*wash, 5))
        sell("Meena", 20, (*balm, 7))
        self.ledger.refund({"id": str(uuid4()), "saleId": old, "quantities": {"FW": 1}, "restock": False})
        _, page = self.device("admin")
        page.click("nav button[data-view=sales]")
        page.click(".banner[data-open=items-report]")
        page.wait_for_selector(".day-items")
        cards = lambda: page.locator("#items-summary h3").all_inner_texts()
        days = lambda: page.locator(".day-items>summary span").all_inner_texts()
        # Last 7 days, one block for each day with sales, not one sum
        self.assertEqual(cards(), ["10", "11", "1", "₹1,770.00"])
        self.assertEqual(days(), ["5 items · ₹885.00", "5 items · ₹885.00"])
        self.assertEqual(page.locator(".day-items[open]").count(), 1)
        self.assertEqual(page.locator(".day-items[open] .heading").all_inner_texts(), ["Asha\n3 items · ₹531.00", "Meena\n2 items · ₹354.00"])
        # one date
        self.assertEqual(page.locator("#items-day option").count(), 3)
        page.select_option("#items-day", (today - timedelta(days=2)).isoformat())
        self.assertEqual((cards()[0], days()), ("5", ["5 items · ₹885.00"]))
        page.select_option("#items-day", "")
        # the whole period as a separate choice
        page.click("#items-span [data-value=total]")
        self.assertFalse(page.is_visible("#items-day"))
        self.assertEqual(page.locator(".day-items").count(), 0)
        self.assertEqual(page.locator("#items-list .heading").all_inner_texts(), ["Asha\n8 items · ₹1,416.00", "Meena\n2 items · ₹354.00"])
        page.click("#items-layout [data-value=compare]")
        self.assertEqual([row.split("\t") for row in page.locator("#items-list tr").all_inner_texts()], [
            ["Product (sold less returned)", "Asha", "Meena", "Total"], ["Green Tea Facewash", "7", "2", "9"], ["=Beetroot Lipbalm", "1", "–", "1"], ["All products", "8", "2", "10"]])
        # filters
        page.fill("#items-search", "wash green")
        self.assertEqual(cards()[0], "9")
        page.fill("#items-search", "")
        page.select_option("#items-cashier", label="Meena")
        self.assertEqual(cards()[0], "2")
        page.select_option("#items-cashier", "")
        # chosen dates, and the file
        page.click("#items-range [data-value=custom]")
        page.fill("#items-dates [name=from]", (today - timedelta(days=30)).isoformat())
        page.click("#items-dates .primary")
        page.wait_for_selector("#items-summary h3:text-is('17')")
        page.click("#items-span [data-value=days]")
        self.assertEqual(len(days()), 3)
        with page.expect_download() as download:
            page.click("#items-export")
        lines = Path(download.value.path()).read_text().splitlines()
        self.assertEqual(len(lines), 6)
        self.assertIn('"Meena","\'=Beetroot Lipbalm","LB","7","0","7","1239.00"', lines[1])
        page.click("#items-range [data-value=yesterday]")
        page.wait_for_selector("#items-list:has-text('No sales on these dates.')")
        self.assertEqual(self.problems, [])
        _, cashier = self.device()
        self.assertFalse(cashier.is_visible("nav button[data-view=sales]"))

    def test_every_screen_fits_every_device(self):
        for n in range(8):
            self.fake.items[f"9{n}"] = {**deepcopy(self.fake.items["11"]), "item_id": f"9{n}", "sku": f"LONG{n}", "name": f"TSLC Lavender and Horsetail Night Shampoo {n} - 100mL"}
        self.sync.refresh_catalog(True)
        wide = """() => [...document.querySelectorAll('body *')].filter(e => { const r = e.getBoundingClientRect();
          return r.width && r.right > document.documentElement.clientWidth + 1 && !e.closest('.table-wrap, nav, svg'); }).map(e => e.tagName + '#' + e.id + '.' + e.className).slice(0, 5)"""
        seen = """name => { const r = document.querySelector(name).getBoundingClientRect(); const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
          return r.top >= 0 && r.bottom <= innerHeight && !!top?.closest(name); }"""
        # width, height, touch, and the real screen of the phone
        for name, width, height, touch, screen in (("small phone", 320, 640, True, None), ("phone", 390, 844, True, None), ("phone sideways", 844, 390, True, None),
                                                   ("phone desktop site", 980, 2000, True, (390, 844)), ("tablet", 768, 1024, True, None), ("tablet sideways", 1024, 768, True, None),
                                                   ("laptop", 1366, 650, False, None), ("monitor", 1920, 1080, False, None)):
            with self.subTest(name):
                context = self.browser.new_context(viewport={"width": width, "height": height}, has_touch=touch, is_mobile=touch,
                                                   screen={"width": screen[0], "height": screen[1]} if screen else None)
                page = context.new_page()
                page.set_default_timeout(10_000)
                page.on("pageerror", lambda error: self.problems.append(str(error)))
                page.goto(self.url)
                self.assertEqual(page.evaluate(wide), [])
                self.sign_in(page, "admin")
                for n in range(8):
                    self.add(page, f"Shampoo {n}")
                self.assertEqual(page.evaluate("document.documentElement.classList.contains('phone-desktop')"), name == "phone desktop site")
                for view in ("office", "checkout", "inventory", "offline", "stall-lists", "sales", "items-report", "move-stock", "zoho-sync", "settings", "cashiers", "discount-settings", "invoice-settings", "zoho-connect"):
                    page.evaluate("view => document.querySelector(`nav [data-view=${view}], [data-open=${view}]`).click()", view)
                    page.wait_for_timeout(250)
                    self.assertEqual(page.evaluate(wide), [], view)
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0, view)
                    if view == "checkout" and width > 760 and height > 520:
                        # a long bill never pushes these out of sight
                        self.assertTrue(page.evaluate(seen, "#bill [type=submit]"))
                        for part in (".total", ".discount", ".payment"):
                            self.assertTrue(page.evaluate(seen, "#bill " + part), part)
                        self.assertEqual(page.evaluate("document.querySelector('#cart').scrollTop + document.querySelector('#cart').clientHeight - document.querySelector('#cart').scrollHeight >= -1"), True)  # the product just added shows
                if width < 900 or screen:
                    page.click("#menu")
                    page.click("nav [data-view=checkout]")
                    page.wait_for_selector("nav", state="hidden")
                else:
                    page.click("nav [data-view=checkout]")
                page.click("#bill [type=submit]")
                page.wait_for_selector("#receipt-dialog[open]")
                self.assertEqual(page.evaluate(wide), [])
                context.close()
        self.assertEqual(self.sales(), 8)
        self.assertEqual(self.problems, [])

    def test_admin_dashboard_return_and_notes(self):
        _, page = self.device("admin")
        self.add(page, "Peppermint", 2)
        self.record(page)
        page.click("nav button[data-view=sales]")
        page.click("#history button:has-text('Show receipt')")
        page.click("#receipt button:has-text('Record a return')")
        page.fill("#return-lines input", "1")
        page.click("#return-form [type=submit]")
        page.wait_for_selector("#history :text('Return')")
        self.assertIn("350.00", page.inner_text("#summary"))
        with page.expect_download() as download:
            page.click("#export")
        self.assertEqual(len(Path(download.value.path()).read_text().splitlines()), 3)
        self.assertEqual(self.problems, [])

    def test_todays_sales_show_each_receipt_online_and_offline(self):
        context, page = self.device()
        self.add(page, "Peppermint", 2)
        self.record(page)
        self.uploaded(page)
        context.set_offline(True)
        self.add(page, "Lavender")
        self.record(page)
        page.click("#today-sales")
        page.wait_for_selector("#today-dialog[open]")
        self.assertIn("No internet", page.inner_text("#today-note"))
        self.assertEqual(page.locator("#today-list .row").count(), 1)  # only the one still on the phone
        self.assertIn("waiting to upload", page.inner_text("#today-list"))
        page.click("#today-dialog form button")
        context.set_offline(False)
        self.uploaded(page)
        page.click("#today-sales")
        page.wait_for_selector("#today-list .row >> nth=1")
        self.assertIn("2 sales", page.inner_text("#today-note"))
        page.click("#today-list .row:has-text('2 items') button:has-text('Show receipt')")
        self.assertIn("2 × Peppermint", page.inner_text("#receipt"))
        self.assertEqual(page.locator("#receipt-dialog button:has-text('Print')").count(), 0)
        page.click("#receipt-dialog form button")
        page.click("#today-dialog form button")
        _, admin = self.device("admin")
        admin.click("#today-sales")
        admin.wait_for_selector("#today-dialog[open]")
        self.assertIn("No sales yet today", admin.inner_text("#today-list"))  # each person sees their own
        self.assertEqual(self.problems, [])


if __name__ == "__main__":
    unittest.main()
