"""Many shops on one server: each is apart from the others, new ones wait for approval, and plans are kept to."""
import json
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import hub as team
import server
import shops
from shops import ShopsServer, today

CONSOLE, SETUP, OWNER = "a-long-admin-password", "one-time-setup-code", "owner-pass-1"


class ShopsCase(unittest.TestCase):
    def setUp(self):
        # Slow hashing is checked in test_safety. Here it would only take time.
        fast = patch.object(server, "PASSWORD_ROUNDS", 1000)
        fast.start()
        self.addCleanup(fast.stop)
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        self.folder = Path(files.name)
        self.start()

    def start(self):
        self.server = ShopsServer(0, self.folder, console_host="admin.test", setup_code=SETUP)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, cookie="", host=None, origin=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port)
        host = host or f"127.0.0.1:{self.server.server_port}"
        headers = {"Cookie": cookie, "Host": host}
        if body is not None:
            headers |= {"Content-Type": "application/json", "Origin": origin or ("https://" if host == "admin.test" else "http://") + host}
        try:
            conn.request(method, path, None if body is None else json.dumps(body), headers)
            response = conn.getresponse()
            raw = response.read()
            data = json.loads(raw) if "json" in response.getheader("Content-Type", "") else raw.decode(errors="replace")
            return response.status, data, response.getheader("Set-Cookie") or response.getheader("Location") or ""
        finally:
            conn.close()

    def sign_up(self, name="Green Leaf", **changes):
        status, data, _ = self.ask("POST", "/api/signup", {"shop": name, "owner": "Asha", "email": "Asha@Example.com", "phone": "98765 43210",
                                                           "password": OWNER, "agree": True, **changes})
        return (status, data) if changes or status != 200 else data["code"]

    def sign_in(self, code, password=OWNER, **more):
        status, data, cookie = self.ask("POST", f"/s/{code}/api/login", {"role": "admin", "password": password, **more})
        self.assertEqual(status, 200, data)
        return cookie.split(";")[0]

    def console(self):
        if not self.server.directory.console_secret():
            self.assertEqual(self.ask("POST", "/api/setup", {"code": SETUP, "password": CONSOLE}, host="admin.test")[0], 200)
        status, _, cookie = self.ask("POST", "/api/login", {"password": CONSOLE}, host="admin.test")
        self.assertEqual(status, 200)
        self.assertIn("Secure", cookie)
        return cookie.split(";")[0]

    def manage(self, code, action, expect=200, **more):
        self.admin = getattr(self, "admin", None) or self.console()
        status, data, _ = self.ask("POST", "/api/shops", {"code": code, "action": action, **more}, self.admin, "admin.test")
        self.assertEqual(status, expect, data)
        return data

    def open_shop(self, name="Green Leaf"):
        code = self.sign_up(name)
        self.manage(code, "approve")
        return code, self.sign_in(code)

    def sale(self, sku="S1", **more):
        return {"id": str(uuid4()), "device": str(uuid4()), "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "payment": "Cash", "items": [{"sku": sku, "name": "Soap", "price": 5000, "quantity": 1}], "discount": 0, **more}

    def product(self, code, cookie, sku="S1", stock=5):
        status, data, _ = self.ask("POST", f"/s/{code}/api/products", {"action": "add", "products": [{"sku": sku, "name": "Soap", "price": 5000, "stock": stock}]}, cookie)
        self.assertEqual(status, 200, data)

    def stock(self, code, cookie):
        return {p["sku"]: p["stock"] for p in self.ask("GET", f"/s/{code}/api/catalog", cookie=cookie)[1].get("products", [])}


class SignUpTest(ShopsCase):
    def test_a_new_shop_waits_for_approval(self):
        code = self.sign_up()
        self.assertRegex(code, r"^green-leaf-[a-z2-9]{5}$")
        cookie = self.sign_in(code)
        session = self.ask("GET", f"/s/{code}/api/session", cookie=cookie)[1]
        self.assertEqual([session["standing"]["state"], session["business"], session["receiptPrefix"]], ["waiting", "Green Leaf", "SM"])
        for method, path, body in (("GET", "catalog", None), ("POST", "sales", self.sale()), ("POST", "cashiers", {"name": "B", "password": "b-pass-1"})):
            status, data, _ = self.ask(method, f"/s/{code}/api/{path}", body, cookie)
            self.assertEqual([status, data["code"]], [403, "waiting"])
        self.manage(code, "approve")
        self.assertEqual(self.ask("GET", f"/s/{code}/api/session", cookie=cookie)[1]["standing"],
                         {"state": "trial", "until": (today() + timedelta(days=14)).isoformat(), "daysLeft": 15})
        self.assertEqual(self.ask("GET", f"/s/{code}/api/catalog", cookie=cookie)[0], 200)
        self.manage(code, "approve", 400)

    def test_what_sign_up_refuses(self):
        for changes in ({"agree": False}, {"agree": "yes"}, {"email": "nobody"}, {"phone": "123"}, {"password": "short"}, {"shop": " "}, {"shop": "x" * 61}, {"owner": None}):
            self.assertEqual(self.sign_up(**changes)[0], 400, changes)
        self.assertEqual(self.server.directory.all(), [])

    def test_it_keeps_who_agreed_to_what(self):
        row = self.server.directory.find(self.sign_up())
        self.assertEqual([row["email"], row["terms"], row["terms_ip"], row["state"]], ["asha@example.com", shops.TERMS, "127.0.0.1", "waiting"])
        self.assertNotIn(OWNER, json.dumps(row))

    def test_new_terms_are_accepted_by_the_owner_after_signing_in(self):
        code = self.sign_up()
        directory, terms = self.server.directory, f"/s/{code}/api/terms"
        cookie = self.ask("POST", f"/s/{code}/api/login", {"role": "admin", "password": OWNER})[2]
        directory.change(code, state="open", until=(today() + timedelta(days=5)).isoformat())
        self.assertEqual(self.ask("GET", terms, cookie=cookie)[1], {})
        first = directory.accepted(code)
        self.assertEqual([(row["version"], row["how"], row["who"], row["words"]) for row in first], [(shops.TERMS, "sign_up", directory.find(code)["owner"], shops.TERMS_WORDS)])
        with directory.connect() as db:
            db.execute("UPDATE acceptances SET version='2027-01-01-2', time='2027-01-01T05:00:00+00:00', words=NULL WHERE code=?", (code,))
        owed = self.ask("GET", terms, cookie=cookie)[1]
        self.assertEqual([owed["version"], owed["last"], owed["must"], owed["from"]], [shops.TERMS, "2027-01-01-2", False, (today() + timedelta(days=15)).isoformat()])
        with directory.connect() as db:
            db.execute("UPDATE asked SET day=? WHERE code=?", ((today() - timedelta(days=15)).isoformat(), code))
        self.assertTrue(self.ask("GET", terms, cookie=cookie)[1]["must"])
        self.assertEqual(self.ask("GET", terms)[0], 401)
        self.assertEqual(self.ask("POST", terms, {"version": shops.TERMS, "agree": False}, cookie)[0], 400)
        self.assertEqual(self.ask("POST", terms, {"version": "2027-01-01-2", "agree": True}, cookie)[0], 409)
        directory.change(code, state="open", until=(today() - timedelta(days=1)).isoformat())
        self.assertEqual(self.ask("POST", terms, {"version": shops.TERMS, "agree": True}, cookie)[0], 200, "also when the free days are over")
        self.assertEqual(self.ask("GET", terms, cookie=cookie)[1], {})
        self.assertEqual([(row["version"], row["how"]) for row in directory.accepted(code)], [(shops.TERMS, "sign_in"), ("2027-01-01-2", "sign_up")])
        self.assertEqual(self.ask("GET", f"/terms-history/{shops.TERMS}.json")[1]["version"], shops.TERMS)
        self.assertEqual(self.ask("GET", "/terms-history/index.json", host="admin.test")[1][-1]["version"], shops.TERMS)
        self.assertEqual(self.ask("GET", "/terms-history/../terms.json")[0], 404)
        with directory.connect() as db:  # a list from before acceptances were kept
            db.execute("DELETE FROM acceptances")
        self.assertEqual([(row["version"], row["how"], row["words"]) for row in shops.Directory(directory.path).accepted(code)], [(shops.TERMS, "sign_up", None)])

    def test_the_words_of_this_version_are_kept(self):
        """After a change of the terms: set a new TERMS and run terms-history.mjs."""
        kept = json.loads((shops.TERMS_KEPT / f"{shops.TERMS}.json").read_text())
        now = subprocess.run(["node", "--input-type=module", "-e", "import { readFileSync as r } from 'node:fs'; const { words } = await import('./terms-history.mjs'); console.log(JSON.stringify(words(r('pages/terms.html', 'utf8'), r('pages/signup.html', 'utf8'))))"],
                             cwd=shops.ROOT, capture_output=True, check=True, text=True).stdout
        self.assertEqual({**kept, "pages": kept["pages"][:1]}, {"version": shops.TERMS, **json.loads(now)})

    def test_many_tries_from_one_place_are_stopped(self):
        answers = [self.sign_up(f"Shop {n}", owner="Asha")[0] for n in range(12)]
        self.assertEqual([answers.count(200), answers[-1]], [10, 429])

    def test_any_name_makes_a_good_address(self):
        for name in ("கடை", "--", "A & B's Café!", "x" * 60):
            code = self.sign_up(name)
            self.assertTrue(shops.CODE.fullmatch(code), code)
            self.assertEqual(self.ask("GET", f"/s/{code}/")[0], 200)

    def test_pages(self):
        code = self.sign_up()
        for path, words in (("/", "Open your shop"), ("/signup", "15 days free"), ("/terms", "Salem"), ("/reset", "new password"), (f"/s/{code}/", "Sign in to StallMate"), (f"/s/{code}/sw.js", "caches")):
            status, text, _ = self.ask("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn(words, text)
        self.assertEqual(self.ask("GET", f"/s/{code}")[0::2], (302, f"/s/{code}/"))
        self.assertEqual(self.ask("GET", "/s/no-such-shop/")[0], 404)
        for path in ("/api/session", "/server.py", "/shops.sqlite3", "/console.js", f"/s/{code}/ledger.sqlite3", f"/s/{code}/../../shops.sqlite3", "/s/../shops/", "/api/shops"):
            self.assertEqual(self.ask("GET", path)[0], 404, path)
        self.assertEqual(len(list((self.folder / "shops").iterdir())), 1)


class ApartTest(ShopsCase):
    def test_nothing_crosses_from_one_shop_to_another(self):
        (one, a), (two, b) = self.open_shop("One"), self.open_shop("Two")
        self.product(one, a, stock=5)
        self.product(two, b, stock=9)
        sale = self.sale()
        self.assertEqual(self.ask("POST", f"/s/{one}/api/sales", {**sale, "check": True}, a)[0], 200)
        self.assertEqual([self.stock(one, a), self.stock(two, b)], [{"S1": 4}, {"S1": 9}])
        day = today().isoformat()
        self.assertEqual([len(self.ask("GET", f"/s/{code}/api/sales?day={day}", cookie=cookie)[1]) for code, cookie in ((one, a), (two, b))], [1, 0])
        # A sign-in of one shop is worth nothing in the other, in both directions.
        for code, cookie in ((one, b), (two, a)):
            for path in ("catalog", "cashiers", f"sales?day={day}", "backup"):
                self.assertEqual(self.ask("GET", f"/s/{code}/api/{path}", cookie=cookie)[0], 401)
            self.assertEqual(self.ask("POST", f"/s/{code}/api/sales", sale, cookie)[0], 401)
        self.assertIsNone(self.ask("GET", f"/s/{two}/api/session", cookie=a)[1]["role"])

    def test_cookies_stay_with_their_shop(self):
        code = self.sign_up()
        cookie = self.ask("POST", f"/s/{code}/api/login", {"role": "admin", "password": OWNER})[2]
        self.assertIn(f"Path=/s/{code}/;", cookie)
        self.assertIn("HttpOnly", cookie)

    def test_the_same_cashier_name_in_two_shops(self):
        (one, a), (two, b) = self.open_shop("One"), self.open_shop("Two")
        for code, cookie, password in ((one, a, "ravi-pass-1"), (two, b, "ravi-pass-2")):
            self.assertEqual(self.ask("POST", f"/s/{code}/api/cashiers", {"name": "Ravi", "password": password}, cookie)[0], 200)
        sign_in = lambda code, password: self.ask("POST", f"/s/{code}/api/login", {"role": "cashier", "name": "ravi", "password": password})[0]
        self.assertEqual([sign_in(one, "ravi-pass-1"), sign_in(one, "ravi-pass-2"), sign_in(two, "ravi-pass-2")], [200, 401, 200])

    def test_wrong_passwords_in_one_shop_do_not_lock_another(self):
        one, two = self.sign_up("One"), self.sign_up("Two")
        for _ in range(11):
            last = self.ask("POST", f"/s/{one}/api/login", {"role": "admin", "password": "wrong-pass"})[0]
        self.assertEqual(last, 429)
        self.sign_in(two)

    def test_everything_is_there_after_a_restart(self):
        code, cookie = self.open_shop()
        self.product(code, cookie, stock=3)
        self.server.shutdown()
        self.server.server_close()
        self.start()
        self.assertEqual(self.ask("GET", f"/s/{code}/api/catalog", cookie=cookie)[0], 401)
        self.assertEqual(self.stock(code, self.sign_in(code)), {"S1": 3})

    def test_backups_of_each_shop(self):
        code, _ = self.open_shop()
        self.server.daily()
        self.assertEqual(len(list((self.folder / "shops" / code / "backups").glob("ledger-*.sqlite3"))), 1)
        self.assertEqual(len(list((self.folder / "backups").glob("ledger-*.sqlite3"))), 1)


class PlanTest(ShopsCase):
    def over(self, code, **more):
        self.server.directory.change(code, until=(today() - timedelta(days=1)).isoformat(), **more)

    def test_when_the_days_are_over(self):
        code, cookie = self.open_shop()
        self.product(code, cookie)
        self.over(code)
        self.assertEqual(self.ask("GET", f"/s/{code}/api/session", cookie=cookie)[1]["standing"]["state"], "ended")
        status, data, _ = self.ask("POST", f"/s/{code}/api/sales", {**self.sale(), "check": True}, cookie)
        self.assertEqual([status, data["code"]], [402, "ended"])
        self.assertIn("free days are over", data["error"])
        # A sale already made on a phone without internet is never lost, and everything can still be read.
        self.assertEqual(self.ask("POST", f"/s/{code}/api/sales", self.sale(), cookie)[0], 200)
        for path in ("catalog", "cashiers", "backup", f"sales?day={today().isoformat()}"):
            self.assertEqual(self.ask("GET", f"/s/{code}/api/{path}", cookie=cookie)[0], 200, path)
        self.assertEqual(self.ask("POST", f"/s/{code}/api/products", {"action": "remove", "sku": "S1"}, cookie)[0], 402)
        self.manage(code, "extend", days=7)
        self.assertEqual(self.ask("GET", f"/s/{code}/api/session", cookie=cookie)[1]["standing"]["daysLeft"], 7)
        self.assertEqual(self.ask("POST", f"/s/{code}/api/sales", {**self.sale(), "check": True}, cookie)[0], 200)

    def test_plans(self):
        code, cookie = self.open_shop()
        add = lambda name: self.ask("POST", f"/s/{code}/api/cashiers", {"name": name, "password": f"pass-of-{name}"}, cookie)
        for name in ("A", "B", "C"):
            self.assertEqual(add(name)[0], 200)  # the free days have no limit
        self.manage(code, "plan", plan="starter")
        self.assertEqual(add("D")[0], 403)
        session = self.ask("GET", f"/s/{code}/api/session", cookie=cookie)[1]
        self.assertEqual([session["plan"]["name"], session["standing"]["state"], session["standing"]["daysLeft"]], ["Starter", "active", None])
        self.assertEqual(self.ask("GET", f"/s/{code}/api/items-sold?from=2027-01-01&to=2027-01-01", cookie=cookie)[0], 403)
        self.manage(code, "plan", plan="custom", cashiers=4, price=250000)
        self.assertEqual([add("D")[0], add("E")[0]], [200, 403])
        self.assertEqual(self.ask("GET", f"/s/{code}/api/items-sold?from=2027-01-01&to=2027-01-01", cookie=cookie)[0], 200)
        self.manage(code, "plan", plan="growth", until=today().isoformat())
        self.assertEqual(self.ask("GET", f"/s/{code}/api/session", cookie=cookie)[1]["standing"]["daysLeft"], 1)
        self.over(code)
        self.assertIn("plan has ended", self.ask("POST", f"/s/{code}/api/sales", {**self.sale(), "check": True}, cookie)[1]["error"])
        for wrong in ({"plan": "gold"}, {"plan": "custom"}, {"plan": "custom", "cashiers": 0, "price": 1}, {"plan": "growth", "until": "2020-01-01"}, {"plan": "growth", "until": "soon"}):
            self.manage(code, "plan", 400, **wrong)
        self.manage(code, "extend", 400, days=5)

    def test_one_part_is_opened_or_blocked_for_one_shop(self):
        (code, cookie), (other, other_cookie) = self.open_shop("One"), self.open_shop("Two")
        for shop in (code, other):
            self.manage(shop, "plan", plan="starter", until=None)
        sold = lambda shop, who: self.ask("GET", f"/s/{shop}/api/items-sold?from=2027-01-01&to=2027-01-01", cookie=who)[:2]
        self.assertEqual(sold(code, cookie)[0], 403)
        self.manage(code, "features", 400, features={"items-sold": {"on": True, "price": -1}})
        self.manage(code, "features", 400, features={})
        self.manage(code, "features", features={"items-sold": {"on": True, "price": 9900}})
        self.assertEqual(sold(code, cookie)[0], 200)
        self.assertEqual(sold(other, other_cookie)[0], 403)
        listed = self.ask("GET", "/api/shops", cookie=self.admin, host="admin.test")[1]
        row = next(s for s in (listed if isinstance(listed, list) else listed["shops"]) if s["code"] == code)
        self.assertIn("opened for ₹99 a month", row["events"][0]["what"])
        self.assertEqual({f["id"]: f["inPlan"] for f in row["features"]}, {"items-sold": False, "threadline": False, "ask": False, "zoho": False})
        ask = self.ask("GET", f"/s/{code}/api/ask", cookie=cookie)[1]
        self.assertIn("Growth plan", ask["basic"])
        self.assertEqual(self.ask("POST", f"/s/{code}/api/ask/change", {"token": "x"}, cookie)[0], 403)
        self.manage(code, "plan", plan="growth", until=None)
        self.assertIsNone(self.ask("GET", f"/s/{code}/api/ask", cookie=cookie)[1]["basic"])
        self.manage(code, "features", features={"items-sold": {"on": False}})
        status, data = sold(code, cookie)
        self.assertEqual(status, 403)
        self.assertIn("switched off for this shop", data["error"])

    def test_connections_follow_the_plan(self):
        code, cookie = self.open_shop()
        shop = self.server.shop(code)
        with patch("threadline.ThreadlineSync.send_new", return_value=False):
            address = "https://threadline.zoftiq.com/api/inbound/" + "a" * 32
            self.assertEqual(self.ask("POST", f"/s/{code}/api/threadline", {"address": address}, cookie)[0], 200)
            self.assertTrue(shop.threadline.thread)
            self.manage(code, "plan", plan="starter")
            self.assertIsNone(shop.threadline.thread)
            self.assertTrue(shop.threadline.status()["connected"])  # what was set up stays
            self.manage(code, "plan", plan="growth")
            self.assertTrue(shop.threadline.thread)

    def test_pause(self):
        code, cookie = self.open_shop()
        self.manage(code, "pause")
        self.assertEqual(self.ask("POST", f"/s/{code}/api/sales", {**self.sale(), "check": True}, cookie)[1]["code"], "paused")
        self.manage(code, "pause", 400)
        self.manage(code, "resume")
        self.assertEqual(self.ask("GET", f"/s/{code}/api/session", cookie=cookie)[1]["standing"]["state"], "trial")


class HelpTest(ShopsCase):
    def setUp(self):
        self.mails = []
        sent = patch.object(shops, "send_mail", lambda *mail: self.mails.append(mail))
        sent.start()
        self.addCleanup(sent.stop)
        super().setUp()

    def test_a_shop_asks_and_we_answer(self):
        code, cookie = self.open_shop()
        other, stranger = self.open_shop("Other")
        self.assertEqual([mail[1] for mail in self.mails], ["StallMate: Green Leaf signed up", "StallMate: Other signed up"])
        ask = lambda body=None, shop=code, who=cookie: self.ask("POST" if body else "GET", f"/s/{shop}/api/help", body, who)
        ours = lambda body=None, who=self.admin, host="admin.test": self.ask("POST" if body else "GET", "/api/tickets", body, who, host)
        self.assertIn("Ask us", self.ask("GET", f"/s/{code}/help")[1])
        self.assertEqual([ask(who="")[0], ask(who=stranger)[0], ours(who="")[0], ours(host=None)[0]], [401, 401, 401, 404])
        self.assertEqual(ask({"action": "ask", "subject": " ", "text": "x"})[0], 400)
        number = ask({"action": "ask", "subject": "Printer", "text": "Secret words", "page": "Settings", "trouble": "No paper"})[1]["tickets"][0]["id"]
        self.assertEqual(self.mails[-1][:2], ("support@zoftiq.com", "StallMate: a question from Green Leaf"))
        self.assertNotIn("Secret", "".join(self.mails[-1]))
        self.assertNotIn("Printer", "".join(self.mails[-1]))
        for step in ("read", "reply", "close"):
            self.assertEqual(ask({"action": step, "id": number, "text": "x"}, other, stranger)[0], 404)
        self.assertEqual(ask(None, other, stranger)[1], {"tickets": []})
        hub = self.ask("GET", "/api/hub", cookie=self.admin, host="admin.test", origin="https://admin.zoftiq.com")
        self.assertTrue(hub[1].pop("tech")["since"])
        self.assertEqual(hub[:2], (200, {"companies": 2, "waiting": 0, "tickets": 1}))
        self.assertEqual(self.ask("GET", "/api/hub", host="admin.test")[0], 401)
        ticket = ours({"action": "reply", "id": number, "text": "Try again now."})[1]["ticket"]
        self.assertEqual([ticket["company"], ticket["state"], len(ticket["messages"]), ticket["page"], ticket["trouble"]], ["Green Leaf", "answered", 2, "Settings", "No paper"])
        self.assertEqual(self.mails[-1][0], "asha@example.com")
        self.assertNotIn("Try again", self.mails[-1][2])
        self.assertTrue(ask()[1]["tickets"][0]["unread"])
        self.assertEqual(ask({"action": "read", "id": number})[1]["ticket"]["messages"][1]["text"], "Try again now.")
        self.assertFalse(ask()[1]["tickets"][0]["unread"])
        self.assertEqual(ask({"action": "reply", "id": number, "text": "Thanks"})[1]["tickets"][0]["state"], "open")
        self.assertEqual(ours({"action": "close", "id": number})[1]["ticket"]["state"], "closed")
        self.server.directory.change(code, until="2020-01-01")  # the days are over: help still works
        self.assertIn("id", ask({"action": "ask", "subject": "Plan", "text": "I want to go on", "brief": True})[1])


class TeamTest(ShopsCase):
    """Our one sign-in opening the admin page, with a stand-in for the page that keeps the people."""
    PEOPLE = {"owner": ["approve", "money", "support", "contacts", "tech"], "money": ["money"], "support": ["support"], "contacts": ["contacts"], "dev": ["tech"]}

    def setUp(self):
        super().setUp()
        self.passes, self.asked = dict.fromkeys(self.PEOPLE, True), []
        team.seen.clear()

    def answer(self, what, **body):
        self.asked.append(what)
        name = body.get("pass") or body.get("grant", "").split("_")[0]
        if name not in self.PEOPLE or (what == "redeem" and not self.passes.pop(name, False)):
            return None
        return {"name": name.title(), "parts": self.PEOPLE[name], "until": (time.time() + 3600) * 1000, "grant": name + "_" + "x" * 40}

    def enter(self, one_time, origin="https://admin.zoftiq.com"):
        conn = HTTPConnection("127.0.0.1", self.server.server_port)
        conn.request("POST", "/api/enter", "pass=" + one_time, {"Host": "admin.test", "Origin": origin, "Content-Type": "application/x-www-form-urlencoded"})
        response = conn.getresponse()
        response.read()
        conn.close()
        return response.status, response.getheader("Location"), (response.getheader("Set-Cookie") or "").split(";")[0]

    def test_each_person_gets_their_part_and_nothing_more(self):
        code = self.sign_up()
        with patch.object(team, "ask", self.answer):
            cookies = {name: self.enter(name) for name in self.PEOPLE}
            self.assertTrue(all(got[:2] == (303, "/") and got[2].startswith("__Host-team-stall=") for got in cookies.values()))
            self.assertEqual(self.enter("owner"), (303, "https://admin.zoftiq.com", ""))  # the same pass again
            self.assertEqual(self.enter("owner", "https://someone.example")[0], 403)
            ask = lambda name, method, path, body=None: self.ask(method, path, body, cookies[name][2], "admin.test")[:2]
            act = lambda name, step, **more: ask(name, "POST", "/api/shops", {"code": code, "action": step, **more})[0]
            self.assertEqual(ask("owner", "GET", "/api/session")[1]["name"], "Owner")
            for name in ("money", "support", "contacts", "dev"):
                self.assertEqual([act(name, "approve"), act(name, "password-link")], [403, 403])
            self.assertEqual(act("owner", "approve"), 200)
            for name in ("support", "contacts", "dev"):
                self.assertEqual([act(name, "pause"), act(name, "extend", days=1), act(name, "plan", plan="growth", until=None)], [403] * 3)
            self.assertEqual(act("money", "plan", plan="growth", until=None), 200)
            shop = {name: ask(name, "GET", "/api/shops")[1][0] for name in ("owner", "money", "support", "contacts")}
            self.assertFalse({"email", "phone", "owner"} & shop["money"].keys())
            self.assertFalse({"email", "phone", "owner", "price"} & shop["support"].keys())
            self.assertEqual(("email" in shop["contacts"], "price" in shop["contacts"]), (True, False))
            self.assertIn("by Money", shop["owner"]["events"][0]["what"] + shop["owner"]["events"][1]["what"])
            self.assertEqual([ask(name, "GET", "/api/tickets")[0] for name in ("support", "money", "contacts", "dev")], [200, 403, 403, 403])
            self.assertEqual(ask("dev", "GET", "/api/shops")[0], 403)
            self.assertEqual(ask("money", "GET", "/api/hub")[1], {"companies": 1})
            self.assertEqual(list(ask("dev", "GET", "/api/hub")[1]), ["tech"])
            self.assertEqual(ask("money", "POST", "/api/password", {"currentPassword": "x", "newPassword": "y" * 12})[0], 400)
            self.PEOPLE = {**self.PEOPLE, "money": ["tech"]}  # a change of role counts once the minute is over
            team.seen.clear()
            self.assertEqual(ask("money", "GET", "/api/shops")[0], 403)
        self.manage(code, "pause")  # our own password still opens everything


class ConsoleTest(ShopsCase):
    def test_only_at_its_own_address_and_signed_in(self):
        self.assertIn("StallMate admin", self.ask("GET", "/", host="admin.test")[1])
        self.assertNotIn("StallMate admin", self.ask("GET", "/")[1])
        self.assertEqual(self.ask("GET", "/signup", host="admin.test")[0], 401)
        self.assertEqual(self.ask("GET", "/api/shops", host="admin.test")[0], 401)
        code = self.sign_up()
        owner, admin = self.sign_in(code), self.console()
        self.assertEqual(self.ask("GET", "/api/shops", cookie=owner.replace("pos_session", "stallmate_admin"), host="admin.test")[0], 401)
        self.assertEqual(self.ask("GET", "/api/shops", cookie=admin)[0], 404)
        self.assertEqual(self.ask("GET", f"/s/{code}/", cookie=admin, host="admin.test")[0], 404)
        self.assertEqual(self.ask("POST", "/api/shops", {"code": code, "action": "approve"}, admin, "admin.test", "https://evil.test")[0], 400)
        listed = self.ask("GET", "/api/shops", cookie=admin, host="admin.test")[1]
        self.assertEqual([listed[0]["code"], listed[0]["state"], listed[0]["cashiers"], listed[0]["lastSale"]], [code, "waiting", 0, None])
        for secret in ("reset", "terms_ip", "digest"):
            self.assertNotIn(secret, listed[0])

    def test_setup_happens_once(self):
        self.assertEqual(self.ask("POST", "/api/setup", {"code": "wrong", "password": CONSOLE}, host="admin.test")[0], 400)
        self.assertEqual(self.ask("POST", "/api/setup", {"code": SETUP, "password": "short"}, host="admin.test")[0], 400)
        admin = self.console()
        self.assertEqual(self.ask("POST", "/api/setup", {"code": SETUP, "password": "another-long-one"}, host="admin.test")[0], 409)
        other = self.console()
        self.assertEqual(self.ask("POST", "/api/password", {"currentPassword": CONSOLE, "newPassword": "another-long-one"}, admin, "admin.test")[0], 200)
        self.assertEqual([self.ask("GET", "/api/shops", cookie=c, host="admin.test")[0] for c in (admin, other)], [200, 401])
        self.assertEqual(self.ask("POST", "/api/login", {"password": CONSOLE}, host="admin.test")[0], 401)

    def test_a_new_password_link_works_once(self):
        code, cookie = self.open_shop()
        other, _ = self.open_shop("Other")
        path = self.manage(code, "password-link")["path"]
        token = path.split("#")[1].split(".")[1]
        self.assertNotIn(token, json.dumps(self.server.directory.find(code)))
        use = lambda code, token, password="brand-new-pass": self.ask("POST", "/api/reset", {"code": code, "token": token, "password": password})[0]
        self.assertEqual([use(other, token), use(code, "wrong"), use(code, token, "short")], [400, 400, 400])
        self.assertEqual([use(code, token), use(code, token)], [200, 400])
        self.assertEqual(self.ask("GET", f"/s/{code}/api/catalog", cookie=cookie)[0], 401)  # signed out everywhere
        self.sign_in(code, "brand-new-pass")
        self.sign_in(other)
        token = self.manage(code, "password-link")["path"].split(".")[1]
        self.server.directory.change(code, reset_until="2020-01-01T00:00:00+00:00")
        self.assertEqual(use(code, token), 400)


if __name__ == "__main__":
    unittest.main()
