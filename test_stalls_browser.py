"""Stall lists on the screen: made by the admin, sold by a cashier online and offline, then closed."""
import unittest

from test_browser import READ, BrowserCase, sync_playwright
from test_zoho import MAIN, STALL


@unittest.skipUnless(sync_playwright, "needs playwright")
class StallListScreens(BrowserCase):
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
        _, admin = self.device("admin")
        self.new_list(admin, "Phoenix Mall", {"Peppermint Oil 10ml": 6, "Lavender Oil 10ml": 2})
        order = next(iter(self.fake.orders.values()))
        self.assertEqual((order["status"], sorted(line["quantity"] for line in order["line_items"])), ("open", [2, 6]))
        context, page = self.device()
        # The only open stall is chosen by itself, and shows what is on the list, not the whole location.
        page.wait_for_selector("#sell-from:visible")
        page.wait_for_selector(".product:has-text('6 left')")
        self.add(page, "Peppermint", 2)
        self.record(page)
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
        admin.click("#stall-buttons button:has-text('Close and make the invoices')")
        admin.wait_for_selector("#notice:has-text('Something changed while you were counting')")
        self.assertEqual(self.fake.invoices, {})
        admin.get_by_label("Counted units of Peppermint Oil 10ml").fill("3")
        self.assertIn("1 missing", admin.inner_text("#stall-detail tbody"))
        admin.click("#stall-buttons button:has-text('Close and make the invoices')")
        self.closed(admin)
        self.assertEqual(sorted(i["total"] for i in self.fake.invoices.values()), [400.0, 400.0, 700.0])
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
        admin.click("#stall-buttons button:has-text('Close and make the invoices')")
        self.closed(admin)
        admin.click("#stall-detail .back")
        admin.click("#new-stall")
        admin.select_option("#stall-form [name=copy]", label="What was left from Saturday")
        self.assertEqual(admin.get_by_label("Units to take of Peppermint Oil 10ml").input_value(), "7")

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
                    page.click("#stall-buttons button:has-text('Close stall')")
                page.wait_for_timeout(100)
                wide = page.evaluate("""() => [document.documentElement.scrollWidth - innerWidth,
                    ...[...document.querySelectorAll('.table-wrap')].filter(box => box.offsetParent).map(box => box.scrollWidth - box.clientWidth)]""")
                self.assertTrue(all(extra <= 0 for extra in wide), (width, step, wide))


if __name__ == "__main__":
    unittest.main()
