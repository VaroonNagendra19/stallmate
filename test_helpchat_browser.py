"""The help chat in a real browser, at laptop and phone width, with a stand-in AI company."""
import json
import os
import re
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import shops
from helpchat import ai
from test_browser import sync_playwright
from test_helpchat import KEYS

OWNER, SCREENS = "owner-pass-1", os.environ.get("POS_SCREENS")
WISHES = {"Cashiers can give at most 10% discount": ("change_settings", {"changes": [{"setting": "cashier_discount_limit", "value": "10"}]}),
          "20 more soap came in": ("change_product", {"product": "soap", "add_units": 20}),
          "The scanner stays dark": ("send_to_support", {"subject": "The scanner stays dark", "message": "I press Scan barcode and the picture stays dark."})}


def stand_in(url, headers, body, wait):
    if url.endswith("/models"):
        return 200, "{}"
    name, args = WISHES[body["messages"][-1]["content"].split("</help_matches>")[-1].strip()]
    return 200, json.dumps({"choices": [{"message": {"content": None, "tool_calls": [{"id": "c", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}}]})


@unittest.skipUnless(sync_playwright, "needs playwright")
class HelpChatBrowserTest(unittest.TestCase):
    def setUp(self):
        self.play = sync_playwright().start()
        self.addCleanup(self.play.stop)
        self.browser = self.play.chromium.launch()
        self.addCleanup(self.browser.close)
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        for what in (patch.object(ai, "send", stand_in), patch.object(shops, "send_mail", lambda *_: None)):
            what.start()
            self.addCleanup(what.stop)
        self.server = shops.ShopsServer(0, Path(files.name), console_host="localhost")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        now = "2027-01-01T00:00:00+00:00"
        self.server.directory.add(code="leaf-1", name="Green Leaf Stall", owner="Asha", email="a@example.com", phone="1", created=now, terms=shops.TERMS, terms_time=now, terms_ip="", terms_browser="",
                                  state="open", until=(shops.today() + timedelta(days=9)).isoformat())
        self.server.directory.accept("leaf-1", "Asha", "a@example.com", "", "", "sign_up")
        self.shop = self.server.shop("leaf-1")
        self.shop.ledger.set_business("Green Leaf Stall")
        self.shop.passwords.update(self.shop.ledger.save_passwords({"admin": OWNER}))
        self.shop.ledger.add_cashier("Meena", "meena-pw")
        self.shop.ledger.save_products([{"name": n, "sku": n[:4].upper(), "price": 12000, "barcode": "", "stock": 8} for n in ("Neem soap", "Rose soap", "Tulsi tea")], "Admin")
        self.problems = []

    def open(self, width, height, role="admin"):
        page = self.browser.new_context(viewport={"width": width, "height": height}, has_touch=width < 700, is_mobile=width < 700).new_page()
        page.set_default_timeout(10_000)
        page.on("pageerror", lambda error: self.problems.append(str(error)))
        page.on("console", lambda message: message.type == "error" and self.problems.append(message.text))
        page.goto(f"http://127.0.0.1:{self.server.server_port}/s/leaf-1/")
        page.select_option("#login-form [name=role]", role)
        if role == "cashier":
            page.fill("#login-form [name=name]", "Meena")
        page.fill("#login-form [name=password]", OWNER if role == "admin" else "meena-pw")
        page.click("#login-form button[type=submit]")
        page.wait_for_selector("#products .product")
        return page

    def picture(self, page, name):
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), page.viewport_size["width"])
        if SCREENS:
            Path(SCREENS).mkdir(parents=True, exist_ok=True)
            page.wait_for_timeout(300)
            page.screenshot(path=f"{SCREENS}/{name}.png")

    def say(self, page, text):
        page.fill("#ask-panel .ask-form input", text)
        page.click("#ask-panel .ask-form button")

    def test_set_something_up_and_ask_support(self):
        for width, height in ((1440, 900), (390, 844)):
            with self.subTest(width=width):
                self.walk(width, height)
        self.assertEqual(self.problems, [])

    def walk(self, width, height):
        page, at = self.open(width, height), f"-{width}"
        self.picture(page, "0-button" + at)
        # The button covers nothing: it is what a press at its middle reaches, and the same goes for its neighbours.
        for selector in ("#ask", "#sign-out", *(("#menu",) if width < 900 else ())):
            self.assertTrue(page.evaluate("""s => { const node = document.querySelector(s), r = node.getBoundingClientRect();
                return r.left >= 0 && r.right <= innerWidth && node.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); }""", selector), selector)
        page.click("#ask")
        page.wait_for_selector("text=Get full answers")
        self.picture(page, "1-open" + at)
        self.say(page, "where do I change the shop name")
        page.wait_for_selector("#ask-panel details[open] >> text=Change the shop's name")
        self.picture(page, "2-search" + at)
        page.click("#ask-panel details[open] button")
        page.wait_for_selector("#business-form")
        if width < 640:
            page.click("#ask")
        page.click("text=New chat")
        page.click("button:has-text('Add an AI key')")
        self.picture(page, "3-key" + at)
        page.fill("#ask-panel form.ask-card input", KEYS["groq"])
        page.click("#ask-panel form.ask-card .primary")
        page.wait_for_selector("text=Answers by Groq")
        self.assertNotIn(KEYS["groq"], page.content())
        self.picture(page, "4-connected" + at)
        self.say(page, "Cashiers can give at most 10% discount")
        page.wait_for_selector(".ask-card >> text=Up to 10%")
        self.picture(page, "5-card" + at)
        self.assertEqual(self.shop.ledger.max_discount(), 100)
        page.click(".ask-card >> text=Save")
        page.wait_for_selector("text=✓ Saved")
        self.assertEqual(self.shop.ledger.max_discount(), 10)
        page.click(".ask-card >> text=Undo")
        page.wait_for_selector("text=Undone.")
        self.assertEqual(self.shop.ledger.max_discount(), 100)
        self.say(page, "20 more soap came in")
        page.click("text=Rose soap (ROSE)")
        page.wait_for_selector(".ask-card >> text=Rose soap")
        self.picture(page, "6-picked" + at)
        page.click(".ask-card >> text=Cancel")
        self.say(page, "The scanner stays dark")
        page.wait_for_selector(".ask-card textarea")
        self.assertNotIn("undefined", page.inner_text("#ask-panel"))
        self.picture(page, "7-support" + at)
        page.fill(".ask-card textarea", "The picture stays dark on my phone.")
        page.click(".ask-card >> text='Send'")
        page.wait_for_selector("text=/Sent. Your question is number \\d+/")
        self.assertEqual(self.server.tickets.talk(self.server.tickets.open_count())[0]["text"], "The picture stays dark on my phone.")
        # Without internet it says so, and the POS goes on.
        page.context.set_offline(True)
        self.say(page, "hello")
        page.wait_for_selector("text=No internet. Ask needs it.")
        page.context.set_offline(False)
        self.problems[:] = [problem for problem in self.problems if "ERR_INTERNET_DISCONNECTED" not in problem]
        page.click("#ask-panel [aria-label=Close]")
        page.evaluate("document.querySelector('nav [data-view=settings]').click()")
        page.wait_for_selector("#settings:not([hidden])")
        page.click("[data-open=chat-settings]")
        page.check("#chat-form [name=records]")
        self.picture(page, "8-settings" + at)
        page.click("#chat-form .primary")
        page.wait_for_selector("#notice >> text=Saved.")
        # The next person on this device finds nothing of it.
        page.click("#sign-out")
        page.wait_for_selector("#login:not([hidden])")
        self.assertTrue(page.is_hidden("#ask"))
        self.assertNotIn("scanner stays dark", page.inner_text("body"))
        self.shop.keys.remove("admin")

    def test_a_cashier_and_an_old_phone_width(self):
        page = self.open(360, 640, "cashier")
        self.picture(page, "9-cashier-360")
        page.click("#ask")
        page.wait_for_selector("text=How do I bill without internet?")
        self.assertEqual(page.locator("text=Where do I change the shop name?").count(), 0)
        page.click("text=How do I add a stall?")
        page.click("button:has-text('Not solved? Send to support')")
        self.assertTrue(re.match("I asked: How do I add a stall", page.input_value(".ask-card textarea")))
        self.assertEqual(self.problems, [])


if __name__ == "__main__":
    unittest.main()
