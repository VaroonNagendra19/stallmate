"""Many shops on one server. Each shop has its own folder with its own ledger, Zoho connection and backups.

A shop lives at /s/<its code>/ and runs the same POS as server.py. New shops sign up at /signup and wait until we
approve them on the admin page, which answers only at its own address. Nothing of a shop's sales is shown there.
"""
import argparse
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import hub
import plans
import threadline
import zoho
from server import (ADMIN_PASSWORD, INDIA, MIME, ROOT, ClientError, Handler, Ledger, Shop, clean_password, integer,
                    password_hash, require, verify_password)
from tickets import Tickets, send_mail

TRIAL_DAYS = 15
CONSOLE_SESSION = 8 * 60 * 60
CONSOLE_PASSWORD = 12
RESET_HOURS = 24
# Change this when the wording of pages/terms.html or pages/signup.html changes, then run terms-history.mjs: every owner is then asked to accept it.
TERMS = "2027-01-02.2"
TERMS_KEPT = ROOT / "pages/terms-history"
TERMS_WORDS = next(row["words"] for row in json.loads((TERMS_KEPT / "index.json").read_text()) if row["version"] == TERMS)
TERMS_NOTICE = 15  # days an owner may put it off, counted from the first time they are asked
CODE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
PAGES = {"/": "home.html", "/signup": "signup.html", "/reset": "reset.html", "/terms": "terms.html",
         "/pages.css": "pages.css", "/pages.js": "pages.js", "/terms.js": "look/terms.js"}
CONSOLE_PAGES = {"/": "console.html", "/admin.js": "admin.js", "/console.js": "look/console.js", "/terms.js": "look/terms.js", "/look.js": "look/look.js", "/look.css": "look/look.css"}
# This page's own password has no second step, so on our server it is off: everyone comes from the team's one sign-in, which asks for a code.
PASSWORD = os.environ.get("PASSWORD_SIGN_IN") != "off"
HELP_PAGES = {"/help": "help.html", "/help.js": "help.js"}
# The page with all our apps. It may read how many shops wait and how many questions are open, and nothing else.
HUB = hub.HUB
# What each step on a shop needs. A new password link opens the shop itself, so it goes with approving.
PARTS = {"approve": "approve", "password-link": "approve", "extend": "money", "plan": "money", "features": "money", "pause": "money", "resume": "money"}
STARTED = datetime.now(timezone.utc).isoformat(timespec="seconds")
SUPPORT = os.environ.get("SUPPORT_MAIL", "support@zoftiq.com")
FONTS = {**{f"/fonts/poppins-{weight}.woff2": ROOT / f"fonts/poppins-{weight}.woff2" for weight in (400, 500, 600)},
         **{f"/{name}.woff2": ROOT / f"pages/look/{name}.woff2" for name in ("jakarta", "jakarta-ext")}}
# Our own hash for links and codes: they are long and random, so one round is enough.
digest = lambda text: hashlib.sha256(text.encode()).hexdigest()
log = logging.getLogger("stallmate")


def line(value, limit, message):
    require(isinstance(value, str), message)
    text = " ".join(value.split())
    require(0 < len(text) <= limit, message)
    return text


def clean_email(value):
    text = line(value, 200, "Enter your email address.")
    require(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s.]+", text), "Check the email address.")
    return text.lower()


def clean_phone(value):
    text = line(value, 20, "Enter your phone number.")
    require(re.fullmatch(r"\+?[\d\s-]+", text) and 10 <= len(re.sub(r"\D", "", text)) <= 15, "Check the phone number.")
    return text


def today():
    return datetime.now(INDIA).date()


class Directory:
    """Who the shops are, and what each may use. Their sales are not here."""

    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS shops (
                    code TEXT PRIMARY KEY, name TEXT NOT NULL, owner TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL,
                    created TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'waiting', plan TEXT, until TEXT, cashiers INTEGER, price INTEGER,
                    terms TEXT NOT NULL, terms_time TEXT NOT NULL, terms_ip TEXT NOT NULL, terms_browser TEXT NOT NULL,
                    reset TEXT, reset_until TEXT
                );
                CREATE TABLE IF NOT EXISTS events (time TEXT NOT NULL, code TEXT NOT NULL, what TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS console (id INTEGER PRIMARY KEY CHECK (id=1), salt BLOB NOT NULL, digest BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS acceptances (code TEXT NOT NULL, version TEXT NOT NULL, time TEXT NOT NULL, who TEXT NOT NULL, email TEXT NOT NULL,
                    ip TEXT, browser TEXT, how TEXT NOT NULL, words TEXT, PRIMARY KEY (code, version));
                CREATE TABLE IF NOT EXISTS asked (code TEXT NOT NULL, version TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY (code, version));
                -- those who signed up before this list was kept
                INSERT INTO acceptances SELECT code, terms, terms_time, owner, email, terms_ip, terms_browser, 'sign_up', NULL FROM shops s
                    WHERE NOT EXISTS (SELECT 1 FROM acceptances a WHERE a.code=s.code);
            """)
            if "extras" not in {column[1] for column in db.execute("PRAGMA table_info(shops)")}:
                db.execute("ALTER TABLE shops ADD COLUMN extras TEXT NOT NULL DEFAULT '{}'")  # parts opened or blocked for one shop
                # Starter had full Ask until now, so shops already on it keep it.
                db.execute("UPDATE shops SET extras=? WHERE plan='starter'", (json.dumps({"ask": {"on": True, "price": 0}}),))

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def find(self, code):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM shops WHERE code=?", (code,)).fetchone()
        return dict(row) if row else None

    def all(self):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM shops ORDER BY state='waiting' DESC, created DESC")]

    def events(self, code):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute("SELECT time, what FROM events WHERE code=? ORDER BY rowid DESC LIMIT 20", (code,))]

    def add(self, **row):
        with self.connect() as db:
            db.execute(f"INSERT INTO shops ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
        self.note(row["code"], "Signed up")

    def accepted(self, code):
        """Every version of the terms this shop accepted, the newest first."""
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute("SELECT version, time, who, email, ip, browser, how, words FROM acceptances WHERE code=? ORDER BY time DESC, rowid DESC", (code,))]

    def accept(self, code, who, email, ip, browser, how):
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO acceptances VALUES (?,?,?,?,?,?,?,?,?)", (code, TERMS, now, who, email, ip, browser, how, TERMS_WORDS))

    def asked(self, code):
        """The day this shop's owner was first asked to accept the terms in force."""
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO asked VALUES (?,?,?)", (code, TERMS, today().isoformat()))
            return date.fromisoformat(db.execute("SELECT day FROM asked WHERE code=? AND version=?", (code, TERMS)).fetchone()[0])

    def change(self, code, what=None, **row):
        with self.connect() as db:
            db.execute(f"UPDATE shops SET {', '.join(key + '=?' for key in row)} WHERE code=?", (*row.values(), code))
        if what:
            self.note(code, what)

    def note(self, code, what):
        with self.connect() as db:
            db.execute("INSERT INTO events VALUES (?, ?, ?)", (datetime.now(timezone.utc).isoformat(timespec="seconds"), code, what))

    def waiting(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT COUNT(*) FROM shops WHERE state='waiting'").fetchone()[0]

    def console_secret(self):
        with closing(self.connect()) as db:
            row = db.execute("SELECT salt, digest FROM console").fetchone()
        return tuple(row) if row else None

    def set_console_password(self, password):
        salt = secrets.token_bytes(16)
        with self.connect() as db:
            db.execute("INSERT INTO console VALUES (1, ?, ?) ON CONFLICT(id) DO UPDATE SET salt=excluded.salt, digest=excluded.digest",
                       (salt, password_hash(password, salt)))


def standing(row):
    """Where a shop stands today: waiting, trial, active, ended (the days ran out) or paused (by us)."""
    if row["state"] in ("waiting", "paused"):
        return row["state"]
    if row["until"] and today() > date.fromisoformat(row["until"]):
        return "ended"
    return "active" if row["plan"] else "trial"


def plan_of(row):
    """The free days have everything open, like our own shop. What was opened or blocked for this shop alone comes on top."""
    plan = plans.PLANS[row["plan"]] if row["plan"] else None
    if plan and row["cashiers"]:
        plan = {**plan, "cashiers": row["cashiers"]}
    return plans.with_extras(plan, json.loads(row["extras"]))


class RentedShop(Shop):
    def __init__(self, folder, row):
        self.code, self.folder = row["code"], folder
        self.changing = threading.Lock()
        folder.mkdir(parents=True, exist_ok=True)
        self.plan = plan_of(row)
        self.open(Ledger(folder / "ledger.sqlite3"), zoho_config=folder / "zoho.json")
        self.follow_plan(row)

    def follow_plan(self, row):
        """Start or stop the connections that the plan has or does not have. What was set up stays for later."""
        with self.changing:
            self.plan = plan_of(row)
            stopped = standing(row) in ("waiting", "paused")
            if stopped or plans.missing(self.plan, "zoho"):
                if self.zoho and self.zoho.finish(5):
                    self.zoho = None
            elif not self.zoho:
                config = zoho.load_config(self.folder / "zoho.json")
                if config:
                    self.zoho = zoho.ZohoSync(config, self.ledger)
                    self.zoho.start()
            if stopped or plans.missing(self.plan, "threadline"):
                if self.threadline.thread:
                    self.threadline.stop.set()
                    self.threadline.wake.set()
                    self.threadline = threadline.ThreadlineSync(self.ledger)
            elif self.threadline.status()["connected"]:
                self.threadline.start()

    def close(self):
        self.threadline.stop.set()
        self.threadline.wake.set()
        if self.zoho:
            self.zoho.finish(5)


class ShopsServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, folder, *, host="127.0.0.1", console_host, setup_code=None, trust_proxy=False):
        super().__init__((host, port), ShopsHandler)
        self.folder, self.console_host, self.setup_code, self.trust_proxy = Path(folder), console_host, setup_code, trust_proxy
        self.folder.mkdir(parents=True, exist_ok=True)
        self.directory = Directory(self.folder / "shops.sqlite3")
        self.tickets = Tickets(self.directory, self.tell)
        self.opening = threading.Lock()
        self.open_shops = {}
        # For pages that belong to no shop: sign-up and the admin page.
        self.attempts, self.lock, self.console_sessions = {}, threading.Lock(), {}

    def shop(self, code):
        """The shop with this code, opened the first time it is asked for, or None."""
        found = self.open_shops.get(code)
        if found:
            return found
        with self.opening:
            row = code not in self.open_shops and self.directory.find(code)
            if row:
                self.open_shops[code] = RentedShop(self.folder / "shops" / code, row)
            return self.open_shops.get(code)

    def tell(self, what, code, to=None):
        """A short mail: to us about a new shop or question, or to the person we answered. It carries no more than the shop's name."""
        name, console = self.directory.find(code)["name"], f"https://{self.console_host}/"
        if what == "signup":
            send_mail(SUPPORT, f"StallMate: {name} signed up", f"{name} signed up for StallMate and waits for your approval.\n\nOpen the admin page: {console}\n")
        elif what == "ticket":
            send_mail(SUPPORT, f"StallMate: a question from {name}", f"{name} sent a question or a new message.\n\nOpen it on the admin page: {console}#help\n")
        elif to:
            send_mail(to, "We answered your question", f"We answered your question in StallMate.\n\nRead the answer: {console.replace('-admin.', '.')}s/{code}/help\n")

    def forget(self, code):
        with self.opening:
            shop = self.open_shops.pop(code, None)
        if shop:
            shop.close()

    def daily(self):
        """Backups, and plans that ran out since."""
        Ledger.backup(self.directory, self.folder / "backups")
        for row in self.directory.all():
            try:
                shop = self.shop(row["code"])
                shop.ledger.backup(shop.folder / "backups")
                shop.follow_plan(row)
            except (OSError, sqlite3.Error) as error:
                log.error("Shop %s: %s", row["code"], error)

    def keep_up(self):
        while True:
            try:
                self.daily()
            except (OSError, sqlite3.Error) as error:
                log.error("Daily work failed: %s", error)
            time.sleep(3600)

    def server_close(self):
        super().server_close()
        for shop in self.open_shops.values():
            shop.close()


Directory.copy_to = Ledger.copy_to


class ShopsHandler(Handler):
    allow = False
    support_by = "tickets"
    current = None
    row = None

    @property
    def shop(self):
        return self.current or self.server

    def route(self):
        # One connection can carry requests for different pages, so nothing is kept from the one before.
        self.current, self.row, self.base = None, None, "/"
        url = urlsplit(self.path)
        if self.headers.get("Host", "").lower() == self.server.console_host:
            return self.console(url)
        match = re.match(r"/s/([a-z0-9-]{1,80})(/.*)?$", url.path)
        if not match:
            return self.front(url)
        code, rest = match.groups()
        self.current = self.server.shop(code)
        if not self.current:
            if self.command == "GET" and rest == "/":
                return self.page("missing.html", 404)
            raise ClientError(404, "There is no shop at this address.")
        if not rest:
            return self.redirect(f"/s/{code}/")
        self.base, self.row = f"/s/{code}/", self.server.directory.find(code)
        if not self.row:  # removed while it was open
            self.server.forget(code)
            raise ClientError(404, "There is no shop at this address.")
        self.guard(rest)
        self.answer(url._replace(path=rest))

    def redirect(self, to):
        self.send_response(302)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def page(self, name, status=200):
        path = ROOT / "pages" / name
        self.send_bytes(status, path.read_bytes(), MIME[path.suffix] + "; charset=utf-8")

    def static(self, path, pages):
        if self.command != "GET":
            return False
        if path in FONTS:
            self.send_bytes(200, FONTS[path].read_bytes(), MIME[".woff2"])
        elif re.fullmatch(r"/terms-history/[\w-][\w.-]{0,40}\.json", path) and (TERMS_KEPT / path[15:]).exists():
            self.reply(json.loads((TERMS_KEPT / path[15:]).read_text()))  # the words of each version: public, like the terms page
        elif path in pages:
            self.page(pages[path])
        else:
            return False
        return True

    # ---- inside one shop ----

    def standing(self):
        if not self.row:
            return {}
        row, state = self.row, standing(self.row)
        left = (date.fromisoformat(row["until"]) - today()).days + 1 if row["until"] and state in ("trial", "active") else None
        return {"standing": {"state": state, "until": row["until"], "daysLeft": left}}

    def guard(self, path):
        """A shop that waits cannot start. One whose days ran out can read everything and send sales already made."""
        if not path.startswith("/api/") or path in ("/api/session", "/api/login", "/api/logout"):
            return
        state = standing(self.row)
        if state == "waiting":
            raise ClientError(403, "We are checking your new shop. You can start as soon as we approve it.", "waiting")
        if state in ("ended", "paused") and self.command != "GET" and path not in ("/api/sales", "/api/passwords", "/api/help", "/api/terms") and not path.startswith("/api/ask"):
            raise ClientError(402, self.closed(state), state)

    def closed(self, state):
        if state == "paused":
            return "This shop is paused. Write to support@zoftiq.com to start it again. Your sales and products are kept."
        over = "Your plan has ended." if self.row["plan"] else "Your free days are over."
        return f"{over} Write to support@zoftiq.com to go on. Your sales and products are kept."

    def record_sale(self, body, user):
        state = standing(self.row)
        # "check" marks a sale being made now. One without it was made before, on a phone without internet.
        if state in ("ended", "paused") and body.get("check") is True:
            raise ClientError(402, self.closed(state), state)
        super().record_sale(body, user)

    def zoho_connection(self, body):
        with self.shop.changing:
            super().zoho_connection(body)

    def answer(self, url):
        # With many shops, only those that use Threadline have a worker for it.
        if (self.command, url.path) == ("POST", "/api/threadline") and not plans.missing(self.shop.plan, "threadline"):
            self.shop.threadline.start()
        if self.static(url.path, HELP_PAGES):
            return
        if url.path == "/api/help" and self.command in ("GET", "POST"):
            _, user = self.session()
            if not user:
                raise ClientError(401, "Sign in to continue.")
            return self.reply(self.server.tickets.theirs(self.row["code"], self.asker(user), self.read_body() if self.command == "POST" else {}))
        if url.path == "/api/terms" and self.command in ("GET", "POST"):
            _, user = self.session()
            if not user:
                raise ClientError(401, "Sign in to continue.")
            return self.reply(self.terms(user, self.read_body() if self.command == "POST" else None))
        super().answer(url)

    def terms(self, user, body):
        """What the owner still has to accept, and their yes. Cashiers are never asked."""
        if user["role"] != "admin":
            if body is not None:
                raise ClientError(403, "Only the owner accepts the terms.")
            return {}
        directory, code = self.server.directory, self.row["code"]
        kept = directory.accepted(code)
        if any(row["version"] == TERMS for row in kept):
            return {}
        if body is not None:
            if body.get("version") != TERMS:
                raise ClientError(409, "The terms changed while this page was open. Open the page again.")
            require(body.get("agree") is True, "Tick the box to agree to the terms.")
            directory.accept(code, self.row["owner"], self.row["email"], self.client_ip(), self.headers.get("User-Agent", "")[:300], "sign_in")
            directory.note(code, f"Accepted the terms of {TERMS}")
            return {}
        start = directory.asked(code) + timedelta(days=TERMS_NOTICE)
        return {"version": TERMS, "last": kept[0]["version"] if kept else None, "from": start.isoformat(), "must": today() >= start, "company": self.row["name"]}

    def asker(self, user):
        owner = user["role"] == "admin"
        return {"who": "admin" if owner else f"cashier {user['id']}", "name": self.row["owner"] if owner else user["name"],
                "email": self.row["email"] if owner else "", "all": owner}

    def ask_support(self, user, subject, text, page="", trouble=""):
        """Send a question to us from this shop and return its number. The help chat can use this too. The answer shows on ./help."""
        return self.server.tickets.theirs(self.row["code"], self.asker(user), {"action": "ask", "subject": subject, "text": text,
                                                                               "page": page, "trouble": trouble, "brief": True})["id"]

    # ---- the front: open a shop, sign up, a new password ----

    def front(self, url):
        if self.static(url.path, PAGES):
            return
        if self.command == "POST" and url.path == "/api/signup":
            return self.sign_up(self.read_body())
        if self.command == "POST" and url.path == "/api/reset":
            return self.new_password(self.read_body())
        raise ClientError(404, "Page unavailable.")

    def sign_up(self, body):
        name = line(body.get("shop"), 60, "Enter your shop's name, up to 60 letters.")
        owner, email, phone = line(body.get("owner"), 60, "Enter your name."), clean_email(body.get("email")), clean_phone(body.get("phone"))
        password = clean_password(body.get("password"), ADMIN_PASSWORD)
        require(body.get("agree") is True, "Tick the box to agree to the terms.")
        self.count_attempt("signup")
        if self.server.directory.waiting() >= 200:
            raise ClientError(503, "Too many new shops are waiting right now. Please try again tomorrow.")
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24].strip("-") or "shop"
        code = f"{slug}-{''.join(secrets.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(5))}"
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.server.directory.add(code=code, name=name, owner=owner, email=email, phone=phone, created=now, terms=TERMS, terms_time=now,
                                  terms_ip=self.client_ip(), terms_browser=self.headers.get("User-Agent", "")[:300])
        self.server.directory.accept(code, owner, email, self.client_ip(), self.headers.get("User-Agent", "")[:300], "sign_up")
        shop = self.server.shop(code)
        shop.ledger.set_business(name)
        shop.passwords.update(shop.ledger.save_passwords({"admin": password}))
        self.server.tell("signup", code)
        self.reply({"address": f"/s/{code}/", "code": code})

    def new_password(self, body):
        code, token = body.get("code"), body.get("token")
        require(isinstance(code, str) and isinstance(token, str) and len(code) <= 80 and len(token) <= 100, "This link is not complete. Copy all of it.")
        password = clean_password(body.get("password"), ADMIN_PASSWORD)
        self.count_attempt("reset")
        row = self.server.directory.find(code)
        fresh = row and row["reset"] and row["reset_until"] > datetime.now(timezone.utc).isoformat(timespec="seconds")
        if not fresh or not hmac.compare_digest(row["reset"], digest(token)):
            raise ClientError(400, "This link has been used or is too old. Ask us for a new one.")
        self.server.directory.change(code, "The owner set a new password", reset=None, reset_until=None)
        self.current = self.server.shop(code)
        with self.shop.lock:
            self.shop.passwords.update(self.shop.ledger.save_passwords({"admin": password}))
        self.end_sessions(None, "admin")
        self.reply({"address": f"/s/{code}/"})

    # ---- our admin page ----

    def console_user(self):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        token = jar["stallmate_admin"].value if "stallmate_admin" in jar else ""
        with self.server.lock:
            expires = self.server.console_sessions.get(token, 0)
            if expires <= time.monotonic():
                self.server.console_sessions.pop(token, None)
                return None
        return token

    def asking(self, token):
        """Our own password here (everything), or someone from the team's one sign-in with their own parts."""
        if token and PASSWORD:
            return {"parts": hub.EVERYTHING, "name": None, "owner": True}
        found = re.search(r"(?:^|; )__Host-team-stall=([\w-]{20,100})", self.headers.get("Cookie", "")) or re.fullmatch(r"Hub ([\w-]{20,100})", self.headers.get("Authorization", ""))
        return hub.who(found.group(1)) if found else None

    def may(self, *parts):
        if not any(part in self.person["parts"] for part in parts):
            raise ClientError(403, "Your role cannot do this.")

    def enter(self):
        """From the team's one sign-in, with a pass that works once."""
        size = int(self.headers.get("Content-Length") or 0)
        if self.headers.get("Origin") != HUB or not 0 < size < 2000:
            self.close_connection = True  # what was sent is not read
            raise ClientError(403, "Open this app from the admin page.")
        got = hub.redeem(parse_qs(self.rfile.read(size).decode("utf-8", "replace")).get("pass", [""])[0])
        self.send_response(303)
        self.send_header("Location", "/" if got else HUB)
        if got:
            age = max(0, int(got["until"] / 1000 - time.time()))
            self.send_header("Set-Cookie", f"__Host-team-stall={got['grant']}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={age}")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def console_cookie(self, token, age):
        secure = "" if self.headers.get("Host", "").startswith(("localhost:", "127.0.0.1:")) else "; Secure"
        return f"stallmate_admin={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}{secure}"

    def console(self, url):
        if self.static(url.path, CONSOLE_PAGES):
            return
        action, token, secret = (self.command, url.path), self.console_user(), self.server.directory.console_secret()
        if action == ("POST", "/api/enter"):
            return self.enter()
        person = self.person = self.asking(token)
        if action == ("GET", "/api/hub"):
            return self.hub()
        if action == ("GET", "/api/session"):
            return self.reply({"signedIn": bool(person), "setup": PASSWORD and not secret and bool(self.server.setup_code), "hub": HUB, "password": PASSWORD,
                               **({"parts": list(person["parts"]), "name": person["name"], "email": person.get("email"), "owner": bool(person.get("owner"))} if person else {})})
        if not PASSWORD and action in (("POST", "/api/setup"), ("POST", "/api/login"), ("POST", "/api/password")):
            self.read_body()
            raise ClientError(403, "Sign in on the page with all our apps.")
        if action == ("POST", "/api/setup"):
            body = self.read_body()
            if secret or not self.server.setup_code:
                raise ClientError(409, "The admin page is already set up. Sign in.")
            code, password = body.get("code"), clean_password(body.get("password"), CONSOLE_PASSWORD)
            require(isinstance(code, str) and len(code) <= 200, "Enter the setup code.")
            self.count_attempt("console-setup")
            if not hmac.compare_digest(code.strip().encode(), self.server.setup_code.encode()):
                raise ClientError(400, "That setup code is not right.")
            self.server.directory.set_console_password(password)
            return self.reply({})
        if action == ("POST", "/api/login"):
            password = self.read_body().get("password")
            require(isinstance(password, str))
            self.check_password(secret, password, "console")
            token = secrets.token_urlsafe(32)
            with self.server.lock:
                now = time.monotonic()
                self.server.console_sessions = {k: v for k, v in self.server.console_sessions.items() if v > now}
                self.server.console_sessions[token] = now + CONSOLE_SESSION
            return self.reply({}, cookie=self.console_cookie(token, CONSOLE_SESSION))
        if not person:
            raise ClientError(401, "Sign in to continue.")
        if action == ("POST", "/api/logout"):
            self.read_body()
            with self.server.lock:
                self.server.console_sessions.pop(token, None)
            return self.reply({}, cookie=self.console_cookie("", 0) if token else "__Host-team-stall=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0")
        if action == ("POST", "/api/password"):
            require(token, "Change your password on the page with all our apps.")
            body = self.read_body()
            password = clean_password(body.get("newPassword"), CONSOLE_PASSWORD)
            require(isinstance(body.get("currentPassword"), str), "Enter the current password.")
            self.check_password(secret, body["currentPassword"], "console-password", error_status=400)
            self.server.directory.set_console_password(password)
            with self.server.lock:
                self.server.console_sessions = {token: self.server.console_sessions.get(token, 0)}
            return self.reply({})
        if url.path == "/api/tickets" and self.command in ("GET", "POST"):
            self.may("support")
            return self.reply(self.server.tickets.ours(self.read_body() if self.command == "POST" else {}))
        if url.path == "/api/shops":
            self.may("approve", "money", "support", "contacts")
        if action == ("GET", "/api/shops"):
            return self.reply([self.only_theirs(self.describe(row)) for row in self.server.directory.all()])
        if action == ("POST", "/api/shops"):
            return self.change_shop(self.read_body())
        raise ClientError(404, "Page unavailable.")

    def only_theirs(self, shop):
        """Only what the person's parts cover."""
        parts = self.person["parts"]
        if "contacts" not in parts and "approve" not in parts:
            shop = {key: value for key, value in shop.items() if key not in ("owner", "email", "phone")}
        if "money" not in parts:
            shop = {**{key: value for key, value in shop.items() if key != "price"}, "events": []}
        if not self.person.get("owner"):
            shop = {key: value for key, value in shop.items() if key != "accepted"}
        return shop

    def hub(self):
        answer, parts = {"error": "Sign in first."}, self.person["parts"] if self.person else ()
        if self.person:
            rows, answer = self.server.directory.all(), {}
            if set(parts) - {"tech"}:
                answer["companies"] = len(rows)
            if "approve" in parts or "contacts" in parts:
                answer["waiting"] = sum(row["state"] == "waiting" for row in rows)
            if "support" in parts:
                answer["tickets"] = self.server.tickets.open_count()
            if "tech" in parts:
                answer["tech"] = {"version": os.environ.get("POS_REF", "")[:7], "since": STARTED}
        self.allow = self.headers.get("Origin") == HUB
        try:
            self.reply(answer, status=200 if self.person else 401)
        finally:
            self.allow = False

    def end_headers(self):
        if self.allow:
            self.send_header("Access-Control-Allow-Origin", HUB)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")
        super().end_headers()

    def describe(self, row):
        ledger = self.server.shop(row["code"]).ledger
        with closing(ledger.connect()) as db:
            last = db.execute("SELECT MAX(day) FROM sales").fetchone()[0]
            people = db.execute("SELECT COUNT(*) FROM cashiers WHERE active=1").fetchone()[0]
        return {**{key: row[key] for key in ("code", "name", "owner", "email", "phone", "created", "plan", "until")},
                "price": plans.price(row), "features": plans.features(row["plan"], json.loads(row["extras"])), "limit": (plan_of(row) or {}).get("cashiers"),
                "accepted": self.server.directory.accepted(row["code"]), "state": standing(row), "cashiers": people, "lastSale": last, "events": self.server.directory.events(row["code"])}

    def change_shop(self, body):
        code, step, directory = body.get("code"), body.get("action"), self.server.directory
        row = directory.find(code) if isinstance(code, str) else None
        if not row:
            raise ClientError(404, "There is no such shop.")
        if step in PARTS:
            self.may(PARTS[step])
        answer, state = {}, standing(row)
        by = f", by {self.person['name']}" if self.person["name"] else ""
        if step == "approve":
            require(state == "waiting", "This shop is already approved.")
            until = today() + timedelta(days=TRIAL_DAYS - 1)
            directory.change(code, f"Approved, free until {until:%d %b %Y}{by}", state="open", until=until.isoformat())
        elif step == "extend":
            require(state in ("trial", "ended") and not row["plan"], "Only a shop in its free days can get more of them.")
            days = body.get("days")
            require(integer(days, 90) and days, "Choose 1 to 90 days.")
            until = max(today() - timedelta(days=1), date.fromisoformat(row["until"])) + timedelta(days=days)
            directory.change(code, f"{days} more free days, until {until:%d %b %Y}{by}", until=until.isoformat())
        elif step == "plan":
            self.set_plan(row, body, by)
        elif step == "features":
            self.set_features(row, body, by)
        elif step == "pause":
            require(state != "paused", "This shop is already paused.")
            require(state != "waiting", "This shop is not approved yet.")
            directory.change(code, f"Paused{by}", state="paused")
        elif step == "resume":
            require(state == "paused", "This shop is not paused.")
            directory.change(code, f"Started again{by}", state="open")
        elif step == "password-link":
            token = secrets.token_urlsafe(32)
            until = datetime.now(timezone.utc) + timedelta(hours=RESET_HOURS)
            directory.change(code, f"New password link made{by}", reset=digest(token), reset_until=until.isoformat(timespec="seconds"))
            # Kept after the # so that it never reaches a log on the way.
            answer = {"path": f"/reset#{code}.{token}"}
        else:
            raise ClientError(400, "Unknown action.")
        self.server.shop(code).follow_plan(directory.find(code))
        self.reply(answer)

    def set_features(self, row, body, by):
        """Opens a part as an add-on, or blocks it, for this shop alone."""
        asked, before, after = body.get("features"), json.loads(row["extras"]), {}
        require(isinstance(asked, dict), "Choose what to change.")
        for part in plans.NAMES:
            x = asked.get(part)
            if x is None:
                continue
            require(isinstance(x, dict) and type(x.get("on")) is bool, "Choose what to change.")
            require(not x["on"] or integer(x.get("price"), 100_000_000), "Enter the add-on's price in rupees. 0 is free.")
            after[part] = {"on": x["on"], "price": x["price"] if x["on"] else 0}
        say = lambda x: "as in the plan" if not x else "blocked" if not x["on"] else f"opened for ₹{x['price'] / 100:,.0f} a month" if x["price"] else "opened free of charge"
        changed = [f"{plans.NAMES[part]}: {say(after.get(part))}" for part in plans.NAMES if after.get(part) != before.get(part)]
        require(changed, "Nothing was changed.")
        self.server.directory.change(row["code"], ". ".join(changed) + by, extras=json.dumps(after))

    def set_plan(self, row, body, by):
        plan, until, cashiers, price = (body.get(key) for key in ("plan", "until", "cashiers", "price"))
        require(standing(row) != "waiting", "Approve this shop first.")
        require(plan in plans.PLANS, "Choose a plan.")
        if until is not None:
            try:
                until = date.fromisoformat(until).isoformat()
            except (TypeError, ValueError):
                raise ClientError(400, "Check the last day.") from None
            require(until >= today().isoformat(), "The last day has already passed.")
        if plan == "custom":
            require(integer(cashiers, 1000) and cashiers, "Enter how many cashiers, from 1 to 1,000.")
            require(integer(price, 100_000_000), "Enter the monthly price.")
        else:
            cashiers = price = None
        name = plans.PLANS[plan]["name"]
        extra = f", {cashiers} cashiers, ₹{price / 100:,.2f} a month" if plan == "custom" else ""
        last = f", until {date.fromisoformat(until):%d %b %Y}" if until else ", with no last day"
        self.server.directory.change(row["code"], f"{name} plan{extra}{last}{by}", plan=plan, until=until, cashiers=cashiers, price=price)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--port", type=int, default=8765)
    cli.add_argument("--host", default="127.0.0.1", help="address to listen on; use 0.0.0.0 only behind an HTTPS proxy")
    cli.add_argument("--folder", type=Path, default=Path.home() / ".stallmate", help="where the shops are kept")
    cli.add_argument("--trust-proxy", action="store_true", help="take the caller's address from the HTTPS proxy in front")
    args = cli.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    console = os.environ.get("STALLMATE_ADMIN_HOST", "").strip().lower()
    if not console:
        cli.error("Set STALLMATE_ADMIN_HOST to the address of the admin page.")
    with ShopsServer(args.port, args.folder, host=args.host, console_host=console, trust_proxy=args.trust_proxy,
                     setup_code=os.environ.get("STALLMATE_SETUP_CODE", "").strip()) as server:
        threading.Thread(target=server.keep_up, daemon=True, name="daily").start()
        print(f"StallMate for many shops is running at http://{args.host}:{args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
