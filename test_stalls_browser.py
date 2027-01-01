"""Stall lists on the screen: made by the admin, sold by a cashier online and offline, then closed."""
import unittest

from test_browser import READ, BrowserCase, sync_playwright
from test_offline import CAMERA
from test_zoho import MAIN, STALL


@unittest.skipUnless(sync_playwright, "needs playwright")
class StallListScreens(BrowserCase):
    invoice_per = "day"

    def new_list(self, page, name, units, place="Stall"):
        page.click("nav [data-view=stall-lists]")
        page.click("#new-stall")
        page.fill("#stall-form [name=name]", name)
        page.select_option("#stall-form [name=location]", label=place)
        for product, quantity in units.items():
            page.get_by_label(f"Units to take of {product}", exact=True).fill(str(quantity))
        page.click("#stall-form .primary")
        page.wait_for_selector(f"#stall-title:text-is('{name}')")

    def closed(self, page):
        page.wait_for_selector("#stall-about:has-text('Closed')", timeout=20_000)

    def test_from_making_the_list_to_closing_the_stall(self):
        context, page = self.device()  # already selling before the list is made
        page.wait_for_selector(".product:has-text('12 left')")
        _, admin = self.device("admin")
        self.new_list(admin, "Phoenix Mall", {"Peppermint Oil 10ml": 6, "Lavender Oil 10ml": 2})
        order = next(iter(self.fake.orders.values()))
        self.assertEqual((order["status"], sorted(line["quantity"] for line in order["line_items"])), ("open", [2, 6]))
        # The only open stall is chosen by itself, and shows what is on the list, not the whole location.
        page.wait_for_selector("#sell-from:visible", timeout=40_000)
        page.wait_for_selector(".product:has-text('6 left')")
        self.add(page, "Peppermint", 2)
        page.fill("#bill [name=customerName]", "Priya")
        page.fill("#bill [name=customerPhone]", "98765 43210")
        page.click("#bill [type=submit]")
        page.wait_for_selector("#receipt:has-text('Customer: Priya · 98765 43210')")
        page.click("#receipt-dialog button:has-text('Close')")
        page.wait_for_selector(".product:has-text('4 left')")
        context.set_offline(True)
        self.add(page, "Lavender")
        self.record(page)
        page.wait_for_selector(".product:has-text('1 left')")
        self.assertEqual(page.evaluate(READ)["pending"][0]["list"], page.evaluate(READ)["list"])
        context.set_offline(False)
        self.uploaded(page)
        self.assertEqual(self.fake.invoices, {})
        admin.click("#stall-buttons button:has-text('Close stall')")
        admin.get_by_label("Counted units of Peppermint Oil 10ml").fill("3")
        self.add(page, "Lavender")  # sold while the admin counts
        self.record(page)
        admin.click("#stall-buttons button:has-text('Close and make the invoice')")
        admin.wait_for_selector("#notice:has-text('Something changed while you were counting')")
        self.assertEqual(self.fake.invoices, {})
        admin.get_by_label("Counted units of Peppermint Oil 10ml").fill("3")
        self.assertIn("1 missing", admin.inner_text("#stall-detail tbody"))
        admin.click("#stall-buttons button:has-text('Close and make the invoice')")
        self.closed(admin)
        self.assertEqual([i["total"] for i in self.fake.invoices.values()], [1500.0])  # one for all three customers
        self.assertEqual((self.fake.items["11"]["stock"][STALL], self.fake.free("11", STALL), self.fake.free("12", STALL)), (10, 10, 3))
        # The cashier's phone goes back to the stall location by itself.
        page.wait_for_selector("#sell-from", state="hidden", timeout=40_000)
        page.wait_for_selector(".product:has-text('10 left')", timeout=40_000)
        self.assertEqual(self.problems, [])

    def test_two_stalls_ask_the_seller_which_one(self):
        _, admin = self.device("admin")
        self.new_list(admin, "T Nagar", {"Peppermint Oil 10ml": 5}, "Main")
        self.new_list(admin, "Adyar", {"Peppermint Oil 10ml": 3, "Warehouse-only Oil": 2}, "Main")
        context = self.browser.new_context()
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(10_000)
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(self.url)
        page.fill("#login-form [name=name]", "Asha")
        page.fill("#login-form [name=password]", "asha-pw")
        page.click("#login-form .primary")
        page.wait_for_selector("#products:has-text('Choose the stall you are selling at')")
        self.assertEqual(page.locator(".product").count(), 0)
        page.select_option("#sell-from select", label="Adyar · Main stock")
        page.wait_for_selector(".product:has-text('3 left')")
        # A product that is not on the list cannot be sold from it.
        page.fill("#search", "Lavender")
        page.wait_for_selector("#products:has-text('on this stall list')")
        page.fill("#search", "")
        self.add(page, "Peppermint")
        page.select_option("#sell-from select", label="T Nagar · Main stock")
        page.wait_for_selector(".product:has-text('5 left')")
        self.assertIn("No products yet", page.inner_text("#cart"))
        self.add(page, "Peppermint")
        self.record(page)
        page.wait_for_selector(".product:has-text('4 left')")
        self.assertEqual((self.fake.free("11", MAIN), self.fake.free("11", STALL)), (92, 12))

    def test_a_cashier_invoices_at_the_office_and_closes_the_stall(self):
        _, page = self.device()
        self.new_list(page, "Mall", {"Peppermint Oil 10ml": 4})
        page.click("nav [data-view=checkout]")
        page.wait_for_selector(".product:has-text('4 left')")
        self.add(page, "Peppermint")
        self.record(page)
        # The office sells what is not on the list; the bill of the stall does not come along.
        self.add(page, "Peppermint")
        page.click("nav [data-view=office]")
        page.wait_for_selector("#sell-title:text-is('Office sale')")
        page.wait_for_selector(".product:has-text('8 left')")
        self.assertIn("No products yet", page.inner_text("#cart"))
        self.assertFalse(page.is_visible("#sell-from"))
        self.assertEqual(page.get_attribute("nav [data-view=office]", "aria-pressed"), "true")
        self.add(page, "Lavender")
        page.fill("#bill [name=customerName]", "Ravi")
        page.click("#bill button:has-text('Make invoice')")
        page.wait_for_selector("#receipt .invoice-number:has-text('INV-')", timeout=30_000)
        page.click("#receipt-dialog button:has-text('Close')")
        self.assertEqual([i["total"] for i in self.fake.invoices.values()], [400.0])
        page.click("nav [data-view=checkout]")
        page.wait_for_selector(".product:has-text('3 left')")
        self.assertEqual(page.inner_text("#record-sale"), "Record sale")
        page.click("nav [data-view=stall-lists]")
        page.click(".stall")
        page.click("#stall-buttons button:has-text('Close stall')")
        page.click("#stall-buttons button:has-text('Close and make the invoice')")
        self.closed(page)
        self.assertEqual([i["total"] for i in self.fake.invoices.values()], [400.0, 350.0])
        self.assertEqual(self.problems, [])

    def test_close_today_and_continue_tomorrow(self):
        _, page = self.device()
        self.new_list(page, "Mall", {"Peppermint Oil 10ml": 6}, "Main")
        page.click("nav [data-view=checkout]")
        page.wait_for_selector(".product:has-text('6 left')")
        self.add(page, "Peppermint", 2)
        self.record(page)
        page.click("nav [data-view=stall-lists]")
        page.click(".stall")
        page.click("#stall-buttons button:has-text('Close today and continue tomorrow')")
        page.wait_for_selector("#tomorrow-name:visible")
        self.assertEqual(page.input_value("#tomorrow-name input"), "Mall, day 2")
        page.click("#stall-buttons button:has-text('Close today and make the next list')")
        page.wait_for_selector("#stall-title:text-is('Mall, day 2')")
        page.click("#stall-buttons button:has-text('Add stock')", timeout=30_000)
        page.get_by_label("Units of Peppermint Oil 10ml").fill("10")
        page.get_by_label("Units of Warehouse-only Oil").fill("3")
        page.click("#stall-form .primary")
        page.wait_for_selector("#stall-summary:has-text('13')")
        page.click("nav [data-view=checkout]")
        page.wait_for_selector(".product:has-text('10 left')")
        page.wait_for_selector(".product:has-text('3 left')")
        self.assertEqual([i["total"] for i in self.fake.invoices.values()], [700.0])
        self.assertEqual(self.fake.items["11"]["stock"][MAIN], 98)
        self.assertEqual(self.problems, [])

    def test_leftovers_start_the_next_list(self):
        _, admin = self.device("admin")
        self.new_list(admin, "Saturday", {"Peppermint Oil 10ml": 6})
        admin.click("#stall-buttons button:has-text('Add or change stock')")
        admin.get_by_label("Units of Peppermint Oil 10ml").fill("13")
        self.assertIn("Only 12 of Peppermint", admin.inner_text("#stall-form .problem"))
        admin.get_by_label("Units of Peppermint Oil 10ml").fill("8")
        admin.click("#stall-form .primary")
        admin.wait_for_selector("#stall-summary:has-text('8')")
        admin.click("#stall-buttons button:has-text('Close stall')")
        admin.get_by_label("Counted units of Peppermint Oil 10ml").fill("7")
        admin.click("#stall-buttons button:has-text('Close and make the invoice')")
        self.closed(admin)
        admin.click("#stall-detail .back")
        admin.click("#new-stall")
        admin.select_option("#stall-form [name=copy]", label="What was left from Saturday")
        self.assertEqual(admin.get_by_label("Units to take of Peppermint Oil 10ml").input_value(), "7")

    def test_a_cashier_makes_a_list_by_scanning_labels(self):
        context = self.browser.new_context(permissions=["camera"])
        self.addCleanup(context.close)
        context.add_init_script(CAMERA)
        page = context.new_page()
        page.set_default_timeout(20_000)
        page.goto(self.url)
        self.sign_in(page)
        page.click("nav [data-view=stall-lists]")
        self.assertTrue(page.is_visible("#adopt-stall"))
        page.click("#new-stall")
        page.fill("#stall-form [name=name]", "Adyar")
        page.evaluate("show => { window.show = show; }", {"kind": "label", "text": ["Peppermint", "Oil"], "hide": 0})
        page.click("#scan-stall-label")
        units = page.get_by_label("Scanned units of Peppermint Oil 10ml")
        units.wait_for(timeout=60_000)
        units.fill("99")
        page.click(".pick:has-text('Peppermint') button")
        self.assertIn("Only 12 free there", page.inner_text("#label-matches"))
        units.fill("4")
        page.evaluate("show => { window.show = show; }", {"kind": "label", "text": ["Lavender", "Oil"], "hide": 0})
        page.wait_for_timeout(1500)
        self.assertEqual(units.input_value(), "4")  # the next label does not replace what is being typed
        page.click(".pick:has-text('Peppermint') button")
        lavender = page.get_by_label("Scanned units of Lavender Oil 10ml")
        lavender.wait_for(timeout=60_000)
        lavender.fill("2")
        page.click(".pick:has-text('Lavender') button")
        page.click("#label-dialog button:has-text('Close scanner')")
        self.assertEqual(page.inner_text("#stall-form [role=status]"), "2 products, 6 units")
        page.click("#stall-form .primary")
        page.wait_for_selector("#stall-title:text-is('Adyar')")
        order, = self.fake.orders.values()
        self.assertEqual({line["item_id"]: line["quantity"] for line in order["line_items"]}, {"11": 4, "12": 2})
        self.assertEqual(page.locator("#stall-buttons button").all_inner_texts(), ["Close today and continue tomorrow", "Close stall", "Add stock"])
        page.click("#stall-detail .back")
        page.wait_for_selector(".stall:has-text('Adyar')")
        # The scanner of the bill is not affected.
        page.click("nav [data-view=checkout]")
        page.click("#scan-label")
        page.wait_for_selector("#label-matches .product:enabled", timeout=60_000)

    def test_the_pages_fit_phones_and_computers(self):
        _, page = self.device("admin")
        self.new_list(page, "Phoenix Mall, Sunday evening", {"Peppermint Oil 10ml": 6, "Lavender Oil 10ml": 2})
        for width, height in ((320, 640), (390, 844), (768, 1024), (1024, 768), (1366, 650), (1920, 1080)):
            page.set_viewport_size({"width": width, "height": height})
            for step in ("stall-lists", "new", "detail", "close", "checkout"):
                if step == "checkout":
                    page.evaluate("document.querySelector('nav [data-view=checkout]').click()")
                else:
                    page.evaluate("document.querySelector('nav [data-view=stall-lists]').click()")
                    page.wait_for_selector(".stall")
                if step == "new":
                    page.click("#new-stall")
                if step in ("detail", "close"):
                    page.click(".stall")
                    page.wait_for_selector("#stall-buttons button")
                if step == "close":
                    page.click("#stall-buttons button:has-text('Close today')")
                page.wait_for_timeout(100)
                wide = page.evaluate("""() => [document.documentElement.scrollWidth - innerWidth,
                    ...[...document.querySelectorAll('.table-wrap')].filter(box => box.offsetParent).map(box => box.scrollWidth - box.clientWidth)]""")
                self.assertTrue(all(extra <= 0 for extra in wide), (width, step, wide))


if __name__ == "__main__":
    unittest.main()
