"""Customers who leave a phone number reach Threadline, once, and billing never waits for it."""
import json
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch
from uuid import uuid4

import threadline
from server import normalized_sale
from test_products import ShopCase

TOKEN = "t" * 32


class FakeThreadline(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.server.answer == 200:
            self.server.got.extend(body)
        self.send_response(self.server.answer)
        self.send_header("Location", "http://127.0.0.1:1/elsewhere")
        self.end_headers()

    def log_message(self, *args):
        pass


class ThreadlineTest(ShopCase):
    def setUp(self):
        super().setUp()
        self.fake = HTTPServer(("127.0.0.1", 0), FakeThreadline)
        self.fake.got, self.fake.answer = [], 200
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        self.addCleanup(self.fake.server_close)
        self.addCleanup(self.fake.shutdown)
        host = patch.object(threadline, "HOST", f"127.0.0.1:{self.fake.server_port}")
        host.start()
        self.addCleanup(host.stop)
        self.sync = self.server.threadline

    def sell(self, phone=None, price=10000):
        sale = {"id": str(uuid4()), "device": str(uuid4()), "time": datetime.now(timezone.utc).isoformat(), "payment": "Cash", "discount": 0,
                "items": [{"sku": "S", "name": "Soap", "price": price, "quantity": 1}], "customer": {"name": "Meera", "phone": phone} if phone else None}
        self.ledger.add(normalized_sale(sale))
        return sale["id"]

    def connect(self):
        self.sync.connect(threadline.clean_address(f"http://{threadline.HOST}/api/inbound/{TOKEN}"))

    def test_only_an_address_of_threadline_is_taken(self):
        with patch.object(threadline, "HOST", "threadline.zoftiq.com"):
            self.assertTrue(threadline.clean_address(f" https://threadline.zoftiq.com/api/inbound/{TOKEN} "))
            for bad in (f"http://threadline.zoftiq.com/api/inbound/{TOKEN}", f"https://evil.test/api/inbound/{TOKEN}", f"https://threadline.zoftiq.com@evil.test/api/inbound/{TOKEN}",
                        "https://threadline.zoftiq.com/login", "", None, 5):
                self.assertFalse(threadline.clean_address(bad), bad)

    def test_customers_from_now_on_are_sent_once_with_all_they_bought(self):
        first = self.sell("+91 98222-00001")
        self.connect()
        self.sync.send_new()
        self.assertEqual(self.fake.got, [], "earlier sales are not sent")
        self.sell("9822200001", 25050)
        self.sell()
        self.ledger.refund({"id": str(uuid4()), "saleId": first, "quantities": {"S": 1}, "restock": False})
        self.sync.send_new()
        self.sync.send_new()
        self.assertEqual(len(self.fake.got), 1)
        today = self.ledger.day(datetime.now(timezone.utc).isoformat())
        self.assertEqual(self.fake.got[0], {"app": "stallmate", "name": "Meera", "phone": "9822200001", "email": "",
                                            "last_stall_purchase": today, "stall_purchases": 2, "stall_total": "250.50"})
        self.assertEqual(self.sync.status(), {"connected": True, "sent": 1, "problem": None})

    def test_a_customer_waits_while_threadline_is_away(self):
        self.connect()
        self.sell("9822200002")
        for answer, words in ((500, "tried again"), (403, "turned off"), (404, "no longer knows"), (302, "tried again")):
            self.fake.answer = answer
            self.sync.send_new()
            self.assertIn(words, self.sync.status()["problem"])
        self.fake.answer = 200
        self.sync.send_new()
        self.assertEqual([person["phone"] for person in self.fake.got], ["9822200002"])

    def test_many_customers_go_in_small_groups_and_stop_when_disconnected(self):
        self.connect()
        for number in range(45):
            self.sell(f"98222{number:05d}")
        while self.sync.send_new():
            pass
        self.assertEqual(len({person["phone"] for person in self.fake.got}), 45)
        self.sync.disconnect()
        self.sell("9822299999")
        self.assertFalse(self.sync.send_new())
        self.assertEqual((len(self.fake.got), self.sync.status()["connected"]), (45, False))


if __name__ == "__main__":
    unittest.main()
