"""Each plan opens what the website says, and without a plan everything is open."""
import os
import unittest
from unittest.mock import patch

import plans
import test_products
from test_products import ADMIN, ShopCase


class PlanTest(ShopCase):
    request = test_products.SharedProductsTest.request
    sign_in = test_products.SharedProductsTest.sign_in

    def call(self, method, path, body=None):
        return self.request(method, path, body, self.admin)

    def setUp(self):
        super().setUp()
        self.admin = self.sign_in("admin", ADMIN)

    def use(self, name):
        with patch.dict(os.environ, {"POS_PLAN": name}):
            self.server.plan = plans.current()

    def refused(self, *args):
        status, body = self.call(*args)[:2]
        self.assertEqual(status, 403, body)
        return body["error"]

    def add(self, name, **more):
        return self.call("POST", "/api/cashiers", {"name": name, "password": "a-long-password-" + name, **more})

    def test_starter(self):
        self.use("starter")
        self.assertIn("Growth plan", self.refused("GET", "/api/items-sold?from=2027-01-01&to=2027-01-01"))
        self.assertIn("Growth plan", self.refused("POST", "/api/threadline", {"address": "x"}))
        self.assertIn("Business plan", self.refused("POST", "/api/zoho/connection", {"step": "sign-in"}))
        start = sum(c["active"] for c in self.ledger.cashiers())
        for n in range(2 - start):
            self.assertEqual(self.add(f"C{n}")[0], 200)
        self.assertIn("2 cashier logins", self.refused("POST", "/api/cashiers", {"name": "Extra", "password": "a-long-password-x"}))
        first = self.ledger.cashiers()[0]["id"]
        self.assertEqual(self.call("POST", "/api/cashiers", {"id": first, "active": False})[0], 200)
        self.assertEqual(self.add("Extra")[0], 200)
        self.refused("POST", "/api/cashiers", {"id": first, "active": True})
        self.assertEqual(self.call("GET", "/api/session")[1]["plan"]["closed"], {"items-sold": "Growth", "threadline": "Growth", "ask": "Growth", "zoho": "Business"})

    def test_growth_and_business(self):
        self.use("growth")
        self.assertEqual(self.call("GET", "/api/items-sold?from=2027-01-01&to=2027-01-01")[0], 200)
        self.refused("POST", "/api/zoho/connection", {"step": "sign-in"})
        self.use("business")
        self.assertEqual(self.call("POST", "/api/zoho/connection", {"step": "sign-in"})[0], 400)
        for n in range(12):
            self.assertEqual(self.add(f"C{n}")[0], 200)

    def test_no_plan_is_everything(self):
        self.use("")
        self.assertNotIn("plan", self.call("GET", "/api/session")[1])
        self.assertEqual(self.call("GET", "/api/items-sold?from=2027-01-01&to=2027-01-01")[0], 200)
        with self.assertRaises(SystemExit):
            self.use("gold")


if __name__ == "__main__":
    unittest.main()
