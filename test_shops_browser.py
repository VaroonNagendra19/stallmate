"""The screens of many shops in a real browser: sign-up, approval, billing in two shops on one device, and our admin page."""
import os
import tempfile
import threading
import unittest
from pathlib import Path

from shops import ShopsServer
from test_browser import sync_playwright

SETUP, CONSOLE, OWNER = "one-time-setup-code", "a-long-admin-password", "owner-pass-1"
SCREENS = os.environ.get("POS_SCREENS")


@unittest.skipUnless(sync_playwright, "needs playwright")
class ShopsBrowserTest(unittest.TestCase):
    def setUp(self):
        self.play = sync_playwright().start()
        self.addCleanup(self.play.stop)
        self.browser = self.play.chromium.launch()
        self.addCleanup(self.browser.close)
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        self.server = ShopsServer(0, Path(files.name), console_host="", setup_code=SETUP)
        self.server.console_host = f"localhost:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url, self.admin_url = f"http://127.0.0.1:{self.server.server_port}", f"http://localhost:{self.server.server_port}"
        self.problems = []

    def page(self, context):
        page = context.new_page()
        page.set_default_timeout(10_000)
        page.on("pageerror", lambda error: self.problems.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())
        return page

    def picture(self, page, name):
        """Kept only when asked for, to look at: at laptop and phone width."""
        if SCREENS:
            Path(SCREENS).mkdir(exist_ok=True)
            page.wait_for_timeout(400)
            for kind, size in (("laptop", (1280, 850)), ("phone", (390, 844))):
                page.set_viewport_size({"width": size[0], "height": size[1]})
                page.wait_for_timeout(250)
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), size[0], f"{name} is wider than a {kind}")
                page.screenshot(path=f"{SCREENS}/{name}-{kind}.png", full_page=True)
            page.set_viewport_size({"width": 1280, "height": 850})

    def sign_up(self, page, name):
        page.goto(self.url + "/signup")
        self.picture(page, "signup")
        for field, value in (("shop", name), ("owner", "Asha Rao"), ("email", "asha@example.com"), ("phone", "98765 43210"), ("password", OWNER)):
            page.fill(f"[name={field}]", value)
        page.check("[name=agree]")
        page.click("text=Create my shop")
        page.wait_for_selector("#made:not([hidden])")
        self.picture(page, "signed-up")
        return page.text_content("#made-address")

    def sign_in(self, page, address):
        page.goto(address)
        page.select_option("#login-form [name=role]", "admin")
        page.fill("#login-form [name=password]", OWNER)
        page.click("#login-form button[type=submit]")

    def test_from_sign_up_to_the_first_sale(self):
        device = self.browser.new_context()
        owner = self.page(device)
        owner.goto(self.url)
        self.picture(owner, "home")
        owner.goto(self.url + "/terms")
        self.picture(owner, "terms")
        one, two = self.sign_up(owner, "Green Leaf Stall"), self.sign_up(owner, "Blue Door Shop")
        self.sign_in(owner, one)
        owner.wait_for_selector("#standing.waiting")
        self.assertTrue(owner.is_hidden("#register"))
        self.picture(owner, "waiting")

        admin = self.page(self.browser.new_context())
        admin.goto(self.admin_url)
        admin.fill("[name=code]", SETUP)
        admin.fill("[name=password]", CONSOLE)
        admin.click("text=Continue")
        admin.wait_for_selector(".lk-first")
        self.picture(admin, "admin-waiting")
        for name in ("Blue Door Shop", "Green Leaf Stall"):
            admin.click(".lk-nav >> text=Companies")
            admin.click(f"#list >> text={name}")
            admin.click(".lk-title button >> text=Approve")
            admin.wait_for_selector(".lk-title button >> text=Extend trial")
        admin.click(".lk-nav >> text=Companies")
        self.picture(admin, "admin-companies")
        admin.click("#list >> text=Blue Door Shop")
        admin.click(".lk-title button >> text=Set plan")
        admin.select_option(".lk-box [name=plan]", "custom")
        self.picture(admin, "admin-plan")
        admin.click(".lk-box .main")
        admin.wait_for_selector(".lk-box .wrong:not(:empty)")  # Custom needs its own limit and price
        admin.fill(".lk-box [name=cashiers]", "25")
        admin.fill(".lk-box [name=price]", "1999")
        admin.click(".lk-box .main")
        admin.click(".lk-page-tabs >> text=Billing")
        admin.wait_for_selector("text=₹1,999")
        admin.click(".lk-title button >> text=New password link")
        admin.click(".lk-box .main")
        admin.wait_for_selector(".lk-box [name=link]")
        link = admin.input_value(".lk-box [name=link]").replace(self.admin_url, self.url)
        admin.click(".lk-box >> text=Cancel")
        self.picture(admin, "admin")

        owner.click("#standing-again")
        owner.wait_for_selector("#register:not([hidden])")
        self.assertTrue(owner.is_hidden("#standing"))  # 15 days left: said under Settings only
        for address, name, price in ((one, "Soap", "50"), (two, "Lamp", "900")):
            if address == two:
                self.sign_in(owner, two)
            owner.wait_for_selector("#register:not([hidden])")
            owner.click("nav [data-view=inventory]")
            self.picture(owner, "stock") if address == one else None
            owner.click("#show-add-product")
            form = owner.locator("#add-product")
            form.locator("[name=name]").fill(name)
            form.locator("[name=sku]").fill(name.upper())
            form.locator("[name=price]").fill(price)
            form.locator("[name=stock]").fill("5")
            form.locator("button[type=submit]").click()
            owner.click("nav [data-view=checkout]")
            owner.wait_for_selector(f"#products >> text={name}")
        # Both shops were opened on this device: neither sees the other's products.
        self.assertEqual(owner.locator("#products >> text=Soap").count(), 0)
        self.assertTrue(owner.is_hidden("#standing"))  # a plan with no last day has nothing to say
        owner.goto(one)
        owner.wait_for_selector("#products >> text=Soap")
        self.assertEqual(owner.locator("#products >> text=Lamp").count(), 0)
        self.picture(owner, "checkout")
        owner.click("nav [data-view=settings]")
        owner.wait_for_selector("#standing.trial")
        self.picture(owner, "settings")

        owner.click("#help-banner")
        owner.fill("[name=subject]", "The scanner does not open")
        owner.fill("[name=text]", "It says camera not found on my tablet.\nWhat should I do?")
        owner.click("#ask-form .primary")
        owner.wait_for_selector("#list >> text=The scanner does not open")
        admin.click(".lk-nav >> text=Support")
        admin.wait_for_selector("#ticket-list >> text=The scanner does not open")
        self.picture(admin, "admin-help")
        admin.click("#ticket-list >> text=The scanner does not open")
        admin.fill("#ticket-form [name=text]", "Allow the camera in the browser's settings, then open the page again.")
        admin.click("#ticket-form .main")
        admin.wait_for_selector(".talk .ours")
        self.picture(admin, "admin-help-answer")
        owner.reload()
        owner.click("#list >> text=New answer")
        owner.wait_for_selector(".said.ours")
        self.picture(owner, "help")
        admin.click(".lk-nav >> text=Companies")
        admin.wait_for_selector("#list .lk-line")

        owner.goto(link)
        owner.fill("[name=password]", "brand-new-pass")
        owner.fill("[name=again]", "brand-new-pass")
        self.picture(owner, "new-password")
        owner.click("text=Save password")
        owner.wait_for_selector("#saved:not([hidden])")
        owner.goto(self.url)
        owner.fill("[name=code]", one)  # the whole address works as well as the code
        owner.click("#open-shop button")
        owner.wait_for_url(one)
        self.assertEqual(self.problems, [])


if __name__ == "__main__":
    unittest.main()
