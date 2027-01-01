"""Preparing a device and billing on it without internet, in a real browser. Skipped when Playwright is not installed."""
import unittest

import test_browser
from test_browser import READ, sync_playwright

# A camera that shows what the test draws: a label with the name running up it, or a barcode.
CAMERA = """
window.show = { kind: 'nothing' };
const draw = context => {
  const { kind, text, hide } = window.show;
  context.fillStyle = '#7a3fa0'; context.fillRect(0, 0, 720, 1280);
  if (kind === 'label') {
    context.fillStyle = '#f3e2aa'; context.fillRect(250, 250, 220, 800);
    context.save(); context.translate(250, 1050); context.rotate(-Math.PI / 2);
    context.fillStyle = '#19231c'; context.font = '600 74px sans-serif';
    text.forEach((line, index) => context.fillText(line, 60, 90 + index * 90));
    context.restore();
    if (hide) { context.fillStyle = '#c49274'; context.fillRect(230, 240, 260, 800 * hide); }
  }
  if (kind === 'barcode') {
    const L = ['0001101', '0011001', '0010011', '0111101', '0100011', '0110001', '0101111', '0111011', '0110111', '0001011'];
    const P = ['LLLLLL', 'LLGLGG', 'LLGGLG', 'LLGGGL', 'LGLLGG', 'LGGLLG', 'LGGGLL', 'LGLGLG', 'LGLGGL', 'LGGLGL'][text[0]];
    const flip = code => code.replace(/./g, bit => bit === '1' ? '0' : '1');
    const left = [...text.slice(1, 7)].map((digit, index) => P[index] === 'L' ? L[digit] : [...flip(L[digit])].reverse().join('')).join('');
    const bars = '101' + left + '01010' + [...text.slice(7)].map(digit => flip(L[digit])).join('') + '101';
    context.fillStyle = '#fff'; context.fillRect(60, 400, 600, 400);
    context.fillStyle = '#000';
    [...bars].forEach((bar, index) => { if (bar === '1') context.fillRect(122 + index * 5, 440, 5, 300); });
  }
};
navigator.mediaDevices.getUserMedia = async () => {
  const canvas = document.createElement('canvas'); canvas.width = 720; canvas.height = 1280;
  const context = canvas.getContext('2d'); draw(context);
  const timer = setInterval(() => draw(context), 100);
  const stream = canvas.captureStream(10);
  for (const track of stream.getTracks()) { const stop = track.stop.bind(track); track.stop = () => { clearInterval(timer); stop(); }; }
  return stream;
};
"""


@unittest.skipUnless(sync_playwright, "needs playwright")
class OfflineTest(test_browser.BrowserCase):
    def device(self, role="cashier"):
        context, page = super().device(role)
        context.add_init_script(CAMERA)
        page.evaluate(CAMERA)
        return context, page

    def prepare(self, page):
        page.click("nav button[data-view=offline]")
        page.click("#prepare-offline")
        page.wait_for_selector("#prepare-offline:enabled", timeout=90_000)

    def rows(self, page):
        return dict(page.eval_on_selector_all("#offline-checks li", "rows => rows.map(row => [row.querySelector('strong').textContent, row.className])"))

    def label(self, page, *text, hide=0):
        page.evaluate("show => { window.show = show; }", {"kind": "label", "text": text, "hide": hide})
        page.click("#scan-label")
        page.wait_for_selector("#label-matches .product:enabled", timeout=40_000)

    def barcode(self, page, text):
        page.evaluate("show => { window.show = show; }", {"kind": "barcode", "text": text})
        page.click("#scan-barcode")

    def test_cashier_prepares_and_bills_without_internet(self):
        context, page = self.device()
        page.wait_for_selector("#chip-offline:has-text('Prepare for offline')")
        self.prepare(page)
        self.assertEqual(set(self.rows(page).values()), {"good"}, self.rows(page))
        self.assertEqual(len(self.rows(page)), 9)
        self.assertIn("No stall list is open", page.inner_text("#offline-checks"))
        self.assertIn("Ready", page.inner_text("#offline-state"))

        context.set_offline(True)
        page.reload()  # nothing is left in memory: all must come from the device
        page.wait_for_selector(".product")
        page.wait_for_selector("#chip-server:has-text('No internet')")
        page.wait_for_selector("#chip-offline:has-text('Ready for offline')")
        self.assertIn("saved on this device at", page.inner_text("#saved-stock"))
        self.assertIn("when last checked", page.inner_text("#chip-zoho"))

        page.fill("#search", "oil mint")
        self.assertEqual(page.locator("#products .product").count(), 1)
        page.click("#products .product")
        self.barcode(page, "8901234567890")
        page.wait_for_selector("#notice:has-text('Quantity in cart: 2')")
        self.assertFalse(page.is_visible("#scanner-dialog"))  # one scan adds one unit
        page.fill("#search", "")

        self.label(page, "Lavender", "Oil", hide=0.62)  # a thumb over the end of the name
        choices = page.locator("#label-matches .product").all_inner_texts()
        self.assertEqual(len(choices), 1)
        self.assertIn("Lavender Oil 10ml", choices[0])
        self.assertNotIn("Lavender", page.inner_text("#cart"))  # nothing is billed until it is tapped
        page.click("#label-matches .product")
        page.wait_for_selector("#cart:has-text('Lavender Oil 10ml')")
        self.record(page)
        page.wait_for_selector("#sync-status:has-text('1 sale waiting to upload')")
        self.assertEqual(self.sales(), 0)
        self.assertEqual(self.problems, [])

        context.set_offline(False)
        self.uploaded(page)
        self.assertEqual(self.sales(), 1)
        page.wait_for_selector("#chip-server:has-text('POS server connected')")
        self.sync.wake.set()
        page.wait_for_timeout(1500)
        self.assertEqual([sorted(line["quantity"] for line in invoice["line_items"]) for invoice in self.fake.invoices.values()], [[1, 2]])

    def test_offline_search_and_scan_say_what_is_wrong(self):
        context, page = self.device()
        context.set_offline(True)
        page.reload()
        page.wait_for_selector(".product")
        self.assertEqual(page.locator("#products .product").count(), 2)
        page.fill("#search", "warehouse")
        page.wait_for_selector("#products:has-text('Found, but out of stock at the stall.')")
        self.assertTrue(page.is_disabled("#products .product"))
        page.fill("#search", "zzz")
        page.wait_for_selector("#products:has-text('No product matches “zzz”.')")
        self.assertIn("No internet. Searching the products saved on this device", page.inner_text("#products"))

    def test_unregistered_barcode(self):
        _, page = self.device()
        self.barcode(page, "8900000000012")
        page.wait_for_selector("#notice:has-text('is not registered to any product')")
        self.assertEqual(page.input_value("#search"), "8900000000012")
        self.assertEqual(page.evaluate(READ).get("pending") or [], [])

    def test_blocked_camera(self):
        _, page = self.device()
        page.evaluate("() => { navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('no', 'NotAllowedError'); }; }")
        page.click("#scan-barcode")
        page.wait_for_selector("#scanner-dialog:has-text('The camera is blocked for this site')")

    def test_phone_reader_that_fails_is_replaced(self):
        _, page = self.device()
        page.evaluate("""() => { window.BarcodeDetector = class { static async getSupportedFormats() { return ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128', 'code_39']; }
          async detect() { throw new Error('not available'); } }; }""")
        self.barcode(page, "8901234567890")
        page.wait_for_selector("#notice:has-text('Peppermint Oil 10ml added')")

    def test_unprepared_device_says_so(self):
        context, page = self.device()
        context.set_offline(True)
        self.prepare(page)
        self.assertIn("could not be downloaded", page.inner_text("#notice"))
        self.assertIn("Not ready", page.inner_text("#offline-state"))
        self.assertEqual(self.rows(page)["Label scanner"], "bad")
        page.click("nav button[data-view=checkout]")
        page.click("#scan-label")
        page.wait_for_selector("#label-dialog:has-text('not saved on this device yet')", timeout=20_000)

    def test_preparing_keeps_waiting_sales(self):
        context, page = self.device()
        context.set_offline(True)
        self.add(page, "Peppermint")
        self.record(page)
        before = page.evaluate(READ)["pending"]
        context.route("**/api/sales", lambda route: route.abort())
        context.set_offline(False)
        self.prepare(page)
        after = page.evaluate(READ)["pending"]
        self.assertEqual([(s["id"], s["total"]) for s in after], [(s["id"], s["total"]) for s in before])
        self.assertEqual(self.sales(), 0)
        context.unroute("**/api/sales")
        self.prepare(page)
        self.uploaded(page)
        self.assertEqual(self.sales(), 1)

    def test_nothing_in_stock_is_not_ready(self):
        for item in self.fake.items.values():
            item["stock"] = {}
        self.sync.refresh_catalog(True)
        context = self.browser.new_context()
        self.addCleanup(context.close)
        page = context.new_page()
        page.goto(self.url)
        page.select_option("#login-form [name=role]", "admin")
        page.fill("#login-form [name=password]", test_browser.ADMIN)
        page.click("#login-form .primary")
        page.wait_for_selector("#products:has-text('No stock at the stall yet')")
        page.click("nav button[data-view=settings]")
        page.click(".banner[data-open=offline]")
        page.wait_for_selector("#offline-checks li")
        self.assertEqual((self.rows(page)["Products and prices"], self.rows(page)["Stall stock"]), ("good", "bad"))
        page.click("nav button[data-view=inventory]")
        page.click("#zoho-list summary")
        self.assertEqual(page.locator("#zoho-list details article").count(), 3)

    def test_server_and_zoho_are_shown_apart(self):
        context, page = self.device()
        page.wait_for_selector("#chip-zoho:has-text('Zoho connected')")
        self.sync.set_paused(True)
        self.add(page, "Peppermint")
        self.record(page)
        page.wait_for_selector("#chip-zoho:has-text('Zoho sync paused')", timeout=20_000)
        page.wait_for_selector("#chip-waiting:has-text('1 sale waiting for Zoho')")
        self.assertEqual(page.inner_text("#chip-server"), "POS server connected")
        context.route("**/api/**", lambda route: route.fulfill(status=502, content_type="text/html", body="Bad gateway"))
        page.wait_for_selector("#chip-server:has-text('POS server not reachable')", timeout=20_000)
        self.assertEqual(page.inner_text("#network"), "POS server not reachable")
        page.reload()  # opens from the device although the phone itself is "online"
        page.wait_for_selector(".product")
        self.assertEqual(page.inner_text("#session-label"), "Asha")


if __name__ == "__main__":
    unittest.main()
