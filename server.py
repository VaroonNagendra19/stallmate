"""Local POS server. Expose through a trusted HTTPS proxy for phone testing."""
import argparse
import getpass
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import plans
import threadline
import zoho
from helpchat.chat import Chat, Keys, Problem

ROOT = Path(__file__).resolve().parent
INDIA = timezone(timedelta(hours=5, minutes=30))
SESSION_DURATION = 12 * 60 * 60
ROLES = ("admin", "cashier")
PASSWORD_ROUNDS = 600_000
ADMIN_PASSWORD, CASHIER_PASSWORD = 8, 6  # shortest new passwords; older ones keep working
CLOCK_AHEAD, CLOCK_BEHIND = timedelta(minutes=10), timedelta(days=31)  # sale times believed from a device
STATIC = {
    "/": "index.html", "/index.html": "index.html", "/app.js": "app.js",
    "/register.js": "register.js", "/store.js": "store.js", "/scanner.js": "scanner.js",
    "/style.css": "style.css", "/sw.js": "sw.js",
    "/label.js": "label.js", "/stalls.js": "stalls.js", "/chat.js": "chat.js", "/chat.css": "chat.css",
    **{f"/fonts/poppins-{weight}.woff2": f"fonts/poppins-{weight}.woff2" for weight in (400, 500, 600)},
    **{f"/{path}": path for path in (
        "node_modules/tesseract.js/dist/tesseract.esm.min.js", "node_modules/tesseract.js/dist/worker.min.js",
        "node_modules/tesseract.js-core/tesseract-core-lstm.wasm.js", "node_modules/tesseract.js-core/tesseract-core-simd-lstm.wasm.js",
        "node_modules/tesseract.js-core/tesseract-core-relaxedsimd-lstm.wasm.js",
        "node_modules/@tesseract.js-data/eng/4.0.0_best_int/eng.traineddata.gz")},
    "/node_modules/@zxing/library/umd/index.min.js": "node_modules/@zxing/library/umd/index.min.js",
}
MIME = {".js": "text/javascript", ".html": "text/html", ".css": "text/css", ".gz": "application/gzip", ".woff2": "font/woff2"}


class ClientError(Exception):
    def __init__(self, status, message, code=None):
        self.status = status
        self.code = code
        super().__init__(message)


def require(condition, message="Invalid request."):
    if not condition:
        raise ClientError(400, message)


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ROUNDS)


def verify_password(password, stored):
    salt, digest = stored
    return hmac.compare_digest(password_hash(password, salt), digest)


# Checked when no such account exists, so the reply takes as long as for a wrong password.
NO_ACCOUNT = (b"stallmate", bytes(32))


def uuid(value):
    require(isinstance(value, str) and len(value) == 36)
    require(str(UUID(value)) == value)
    return value


def integer(value, limit):
    return type(value) is int and 0 <= value <= limit


def normalized_sale(body):
    sale_id, device = uuid(body["id"]), uuid(body["device"])
    timestamp = datetime.fromisoformat(body["time"])
    require(timestamp.tzinfo is not None)
    require(body["payment"] in (*zoho.METHODS, "Split"))
    require(isinstance(body["items"], list) and 0 < len(body["items"]) <= 500)
    items = []
    seen = set()
    for line in body["items"]:
        sku, name, price, quantity = (line[key] for key in ("sku", "name", "price", "quantity"))
        require(isinstance(sku, str) and 0 < len(sku) <= 80 and sku not in seen)
        require(isinstance(name, str) and 0 < len(name) <= 120)
        require(integer(price, 999_999_999) and integer(quantity, 1_000_000) and quantity > 0)
        seen.add(sku)
        entry = {"sku": sku, "name": name, "price": price, "quantity": quantity}
        if line.get("zoho"):
            require(isinstance(line["zoho"], str) and line["zoho"].isdigit() and len(line["zoho"]) <= 30)
            entry["zoho"] = line["zoho"]
        if line.get("location"):
            # Sold from a Zoho location other than the stall (for example Head Office stock).
            require(isinstance(line["location"], str) and line["location"].isdigit() and len(line["location"]) <= 30)
            require(entry.get("zoho"), "A product sold from another location must come from Zoho.")
            entry["location"] = line["location"]
        if line.get("discount"):  # agreed for this product alone
            require(integer(line["discount"], price * quantity), "A discount is more than the price of the product.")
            entry["discount"] = line["discount"]
        items.append(entry)
    subtotal = sum(line["price"] * line["quantity"] for line in items)
    require(subtotal <= 9_007_199_254_740_991 and integer(body["discount"], subtotal))
    discount = body["discount"]
    per_item = any("discount" in line for line in items)
    require(not per_item or discount == sum(line.get("discount", 0) for line in items), "The item discounts do not add up to the bill.")
    running = allocated = 0
    for line in items:
        gross = line["price"] * line["quantity"]
        running += gross
        cumulative = (discount * running + subtotal // 2) // subtotal if subtotal else 0
        line["net"] = gross - (line.get("discount", 0) if per_item else cumulative - allocated)
        allocated = cumulative
    sale = {
        "id": sale_id, "device": device, "time": timestamp.astimezone(timezone.utc).isoformat(timespec="milliseconds"),
        "payment": body["payment"], "items": items, "subtotal": subtotal, "discount": discount,
        "total": subtotal - discount, "returns": [],
    }
    if body["payment"] == "Split":  # part in one way, the rest in another
        split = body.get("split")
        require(isinstance(split, dict) and len(split) == 2 and set(split) <= set(zoho.METHODS), "Choose two ways of payment.")
        require(all(integer(amount, sale["total"]) and amount > 0 for amount in split.values()), "Enter an amount for both ways of payment.")
        require(sum(split.values()) == sale["total"], "The two amounts must add up to the total.")
        sale["split"] = {method: split[method] for method in zoho.METHODS if method in split}
    if body.get("list"):  # sold from the stock of a stall list
        sale["list"] = uuid(body["list"])
    elif body.get("office") is True:  # a customer at the office: invoiced at once, never with the day's other sales
        sale["office"] = True
    # Optional. The register checks the format; here only the shape matters, so a queued sale is never stuck.
    if body.get("customer"):
        require(isinstance(body["customer"], dict))
        customer = {}
        for key, limit in (("name", 80), ("phone", 25), ("email", 120)):
            value = body["customer"].get(key) or ""
            require(isinstance(value, str) and len(value) <= limit)
            if value.strip():
                customer[key] = " ".join(value.split())
        if customer:
            sale["customer"] = customer
    return sale


class Ledger:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS credentials (role TEXT PRIMARY KEY, salt BLOB NOT NULL, digest BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS sales (id TEXT PRIMARY KEY, device TEXT NOT NULL, day TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS refunds (id TEXT PRIMARY KEY, sale_id TEXT NOT NULL, day TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS sales_day ON sales(day);
                CREATE INDEX IF NOT EXISTS refunds_day ON refunds(day);
                CREATE INDEX IF NOT EXISTS refunds_sale ON refunds(sale_id);
                CREATE INDEX IF NOT EXISTS sales_device ON sales(device);
                CREATE TABLE IF NOT EXISTS stall_sales (sale_id TEXT PRIMARY KEY, list_id TEXT NOT NULL, late INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS stall_sales_list ON stall_sales(list_id);
                CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, name TEXT NOT NULL, list_id TEXT, waiting INTEGER NOT NULL, seen REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS cashiers (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    salt BLOB NOT NULL, digest BLOB NOT NULL, active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS products (
                    sku TEXT PRIMARY KEY COLLATE NOCASE, name TEXT NOT NULL, barcode TEXT NOT NULL DEFAULT '', price INTEGER NOT NULL,
                    stock INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, added TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stock_moves (id TEXT PRIMARY KEY, sku TEXT NOT NULL, delta INTEGER NOT NULL, time TEXT NOT NULL, who TEXT NOT NULL);
            """)
            # The shop's own name came later. A ledger already in use then belongs to The Slow Life Co. and stays as it was.
            named = db.execute("SELECT 1 FROM meta WHERE key='business'").fetchone()
            used = not named and db.execute("SELECT 1 FROM credentials WHERE role='admin'").fetchone()
            if not named:
                db.executemany("INSERT INTO meta VALUES (?, ?)", (("business", ""), ("receipt_prefix", "SM")))
            # Older versions had one shared cashier password. Keep it working as a cashier named "Cashier".
            legacy = db.execute("SELECT salt, digest FROM credentials WHERE role='cashier'").fetchone()
            if legacy:
                if not db.execute("SELECT 1 FROM cashiers").fetchone():
                    db.execute("INSERT INTO cashiers (id, name, salt, digest) VALUES (?, 'Cashier', ?, ?)", (str(uuid4()), *legacy))
                db.execute("DELETE FROM credentials WHERE role='cashier'")
        if used:
            self.keep_tslc()

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def backup(self, folder, keep=30):
        """Copy the ledger to a dated file, once a day. Safe while the POS is in use. Returns the new file, if any."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"ledger-{datetime.now(INDIA).date().isoformat()}.sqlite3"
        if target.exists():
            return None
        part = target.with_suffix(".part")
        part.unlink(missing_ok=True)
        self.copy_to(part)
        part.replace(target)
        for old in sorted(folder.glob("ledger-*.sqlite3"))[:-keep]:
            old.unlink()
        return target

    def copy_to(self, path):
        with closing(self.connect()) as source, closing(sqlite3.connect(path)) as copy:
            source.backup(copy)

    def max_discount(self):
        """The largest discount a cashier may give, as a percentage of the bill."""
        with self.connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key='max_discount'").fetchone()
        return int(row[0]) if row else 100

    def invoice_per(self):
        """"day": one Zoho invoice for a day at a stall. "bill": one for each bill."""
        with self.connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key='invoice_per'").fetchone()
        return row[0] if row else "day"

    def set_invoice_per(self, choice):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('invoice_per', ?)", (choice,))

    def set_max_discount(self, percent):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('max_discount', ?)", (str(percent),))

    def business(self):
        """The shop's name on screens and receipts ("" until it is set), and what its receipt numbers start with."""
        with self.connect() as db:
            found = dict(db.execute("SELECT key, value FROM meta WHERE key IN ('business', 'receipt_prefix')"))
        return {"business": found.get("business", ""), "receiptPrefix": found.get("receipt_prefix", "SM")}

    def keep_tslc(self):
        """The Slow Life Co.'s own POS: its name, and receipt numbers that match its invoices in Zoho."""
        with self.connect() as db:
            db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", (("business", "The Slow Life Co."), ("receipt_prefix", "TSLC")))

    def set_business(self, name):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('business', ?)", (name,))

    # ---- products kept in the POS, for a shop without Zoho. Every device shares them. ----

    def products(self):
        with self.connect() as db:
            return [dict(zip(("sku", "name", "barcode", "price", "stock", "added"), row)) for row in db.execute(
                "SELECT sku, name, barcode, price, stock, added FROM products WHERE active=1 ORDER BY name COLLATE NOCASE")]

    def save_products(self, entries, who, *, new=False):
        """Add products, or with new=False also change ones that are there. Stock is set when an entry has it."""
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for entry in entries:
                sku = entry["sku"]
                row = db.execute("SELECT stock, active FROM products WHERE sku=?", (sku,)).fetchone()
                if new and row and row[1]:
                    raise ClientError(409, f"The SKU {sku} is already used.")
                if entry["barcode"]:
                    other = db.execute("SELECT name FROM products WHERE barcode=? AND sku<>? AND active=1", (entry["barcode"], sku)).fetchone()
                    if other:
                        raise ClientError(409, f"The barcode {entry['barcode']} is already used by {other[0]}.")
                # A product taken off the list and added again starts afresh.
                before = row[0] if row and row[1] else 0
                stock = entry["stock"] if entry["stock"] is not None else before
                db.execute("""
                    INSERT INTO products (sku, name, barcode, price, stock, active, added) VALUES (?, ?, ?, ?, ?, 1, ?)
                    ON CONFLICT(sku) DO UPDATE SET name=excluded.name, barcode=excluded.barcode, price=excluded.price, stock=excluded.stock,
                        added=CASE WHEN active=1 THEN added ELSE excluded.added END, active=1
                """, (sku, entry["name"], entry["barcode"], entry["price"], stock, now))
                if stock != before:
                    db.execute("INSERT INTO stock_moves VALUES (?, ?, ?, ?, ?)", (str(uuid4()), sku, stock - before, now, who))

    def move_stock(self, move_id, sku, delta, who):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM stock_moves WHERE id=?", (move_id,)).fetchone():
                return  # the same press sent twice
            row = db.execute("SELECT stock FROM products WHERE sku=? AND active=1", (sku,)).fetchone()
            if not row:
                raise ClientError(404, "That product is no longer on the list.")
            if not 0 <= row[0] + delta <= 1_000_000:
                raise ClientError(400, f"Only {row[0]} left. Stock has to stay between 0 and 1,000,000 units.")
            db.execute("UPDATE products SET stock=stock+? WHERE sku=?", (delta, sku))
            db.execute("INSERT INTO stock_moves VALUES (?, ?, ?, ?, ?)", (
                move_id, sku, delta, datetime.now(timezone.utc).isoformat(timespec="milliseconds"), who))

    def listed(self):
        """Whether the shop ever kept its products here, even if all were removed since."""
        with self.connect() as db:
            return db.execute("SELECT 1 FROM products LIMIT 1").fetchone() is not None

    def remove_product(self, sku):
        with self.connect() as db:
            db.execute("UPDATE products SET active=0 WHERE sku=?", (sku,))

    def has_sale(self, sale_id):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM sales WHERE id=?", (sale_id,)).fetchone() is not None

    def credentials(self):
        with self.connect() as db:
            return {role: (salt, digest) for role, salt, digest in db.execute("SELECT role, salt, digest FROM credentials")}

    def cashiers(self):
        with self.connect() as db:
            return [
                {"id": id_, "name": name, "active": bool(active), "secret": (salt, digest)}
                for id_, name, salt, digest, active in db.execute("SELECT id, name, salt, digest, active FROM cashiers ORDER BY name")
            ]

    def add_cashier(self, name, password):
        salt = secrets.token_bytes(16)
        cashier_id = str(uuid4())
        try:
            with self.connect() as db:
                db.execute("INSERT INTO cashiers (id, name, salt, digest) VALUES (?, ?, ?, ?)", (cashier_id, name, salt, password_hash(password, salt)))
        except sqlite3.IntegrityError:
            raise ClientError(409, "A cashier with that name already exists.")
        return cashier_id

    def update_cashier(self, cashier_id, *, password=None, active=None):
        with self.connect() as db:
            if password is not None:
                salt = secrets.token_bytes(16)
                db.execute("UPDATE cashiers SET salt=?, digest=? WHERE id=?", (salt, password_hash(password, salt), cashier_id))
            if active is not None:
                db.execute("UPDATE cashiers SET active=? WHERE id=?", (int(active), cashier_id))

    def save_passwords(self, passwords, *, initialize=False):
        credentials = {}
        for role, password in passwords.items():
            salt = secrets.token_bytes(16)
            credentials[role] = (salt, password_hash(password, salt))
        with self.connect() as db:
            statement = "INSERT OR IGNORE" if initialize else "INSERT OR REPLACE"
            db.executemany(f"{statement} INTO credentials VALUES (?, ?, ?)", (
                (role, salt, digest) for role, (salt, digest) in credentials.items()
            ))
        return credentials

    def seen(self, device, name, list_id, waiting):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO devices VALUES (?, ?, ?, ?, ?)", (device, name, list_id, waiting, time.time()))

    def devices(self, list_id):
        """The phones that sell from a stall list: who uses them, when they last answered and what they still hold."""
        with self.connect() as db:
            rows = db.execute("""
                SELECT d.name, d.waiting, d.seen, d.list_id=? FROM devices d WHERE d.list_id=? OR d.id IN (
                    SELECT s.device FROM stall_sales l JOIN sales s ON s.id = l.sale_id WHERE l.list_id=?) ORDER BY d.seen DESC
            """, (list_id, list_id, list_id)).fetchall()
        return [{"name": name, "waiting": waiting, "minutes": int((time.time() - seen) // 60), "selling": bool(selling)} for name, waiting, seen, selling in rows]

    def add(self, sale, late=False, *, own_stock=False):
        """Keep a sale. "late" is one from a stall list that was closed before it arrived.

        With own_stock its units leave the shared products, in the same step and only once."""
        payload = json.dumps(sale)
        with self.connect() as db:
            added = db.execute("INSERT OR IGNORE INTO sales VALUES (?, ?, ?, ?)", (
                sale["id"], sale["device"], self.day(sale["time"]), payload,
            )).rowcount
            if added and own_stock:
                # A sale from before a product was listed was never part of the stock counted then.
                for line in sale["items"]:
                    db.execute("UPDATE products SET stock=stock-? WHERE sku=? AND added<=?", (line["quantity"], line["sku"], sale["time"]))
            existing, = db.execute("SELECT payload FROM sales WHERE id=?", (sale["id"],)).fetchone()
            if sale.get("list"):
                db.execute("INSERT OR IGNORE INTO stall_sales VALUES (?, ?, ?)", (sale["id"], sale["list"], int(late)))
            # A queued sale can be re-sent after another cashier signs in, so compare without what the server added.
            added = ("cashier", "uploadedBy", "flags", "deviceTime")
            unstamped = lambda record: {**{key: value for key, value in record.items() if key not in added},
                                        "time": record.get("deviceTime", record["time"])}
            if unstamped(json.loads(existing)) != unstamped(sale):
                raise ClientError(409, "Receipt ID already belongs to another sale.")

    @staticmethod
    def day(timestamp):
        return datetime.fromisoformat(timestamp).astimezone(INDIA).date().isoformat()

    @staticmethod
    def refunds(db, sale_id):
        return [json.loads(row[0]) for row in db.execute("SELECT payload FROM refunds WHERE sale_id=? ORDER BY rowid", (sale_id,))]

    def history(self, day):
        with self.connect() as db:
            db.execute("BEGIN")
            rows = db.execute("""
                SELECT payload FROM sales WHERE day=? OR id IN (SELECT sale_id FROM refunds WHERE day=?)
            """, (day, day))
            sales = [json.loads(row[0]) for row in rows]
            for sale in sales:
                sale["returns"] = self.refunds(db, sale["id"])
            return sales

    def items_sold(self, first, last):
        """Units and money per day, cashier and product. A return counts on its own day, against the cashier of the sale."""
        with self.connect() as db:
            db.execute("BEGIN")
            sales = db.execute("SELECT day, payload FROM sales WHERE day BETWEEN ? AND ? ORDER BY rowid", (first, last)).fetchall()
            refunds = db.execute("""
                SELECT r.day, s.payload, r.payload FROM refunds r JOIN sales s ON s.id = r.sale_id
                WHERE r.day BETWEEN ? AND ? ORDER BY r.rowid
            """, (first, last)).fetchall()
        totals = {}

        def add(day, sale, line, sold, returned, amount):
            cashier = sale.get("cashier") or {}
            key = (day, cashier.get("id") or sale.get("cashierId") or "unassigned", line["sku"])
            row = totals.setdefault(key, {"day": key[0], "cashier": key[1], "sku": key[2], "sold": 0, "returned": 0, "amount": 0})
            row["cashierName"] = cashier.get("name") or sale.get("cashierName") or "Unassigned"
            row["name"] = line["name"]
            row["sold"] += sold
            row["returned"] += returned
            row["amount"] += amount
        for day, payload in sales:
            sale = json.loads(payload)
            for line in sale["items"]:
                add(day, sale, line, line["quantity"], 0, line["net"])
        for day, payload, returned in refunds:
            sale = json.loads(payload)
            for line in json.loads(returned)["items"]:
                add(day, sale, line, 0, line["quantity"], -line["amount"])
        return list(totals.values())

    def refund(self, body, *, own_stock=False):
        sale_id, refund_id = uuid(body["saleId"]), uuid(body["id"])
        quantities, restock = body["quantities"], body["restock"]
        require(isinstance(quantities, dict) and type(restock) is bool)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM sales WHERE id=?", (sale_id,)).fetchone()
            if row is None:
                raise ClientError(404, "Original sale unavailable.")
            sale = json.loads(row[0])
            previous = self.refunds(db, sale_id)
            for refund in previous:
                if refund["id"] == refund_id:
                    original = {item["sku"]: item["quantity"] for item in refund["items"]}
                    if original != {sku: n for sku, n in quantities.items() if n} or refund["restock"] != restock:
                        raise ClientError(409, "That refund was already recorded with different details.")
                    return
            require(set(quantities) <= {item["sku"] for item in sale["items"]})
            lines = []
            for item in sale["items"]:
                quantity = quantities.get(item["sku"], 0)
                require(integer(quantity, item["quantity"]))
                if not quantity:
                    continue
                prior = [line for refund in previous for line in refund["items"] if line["sku"] == item["sku"]]
                returned = sum(line["quantity"] for line in prior) + quantity
                require(returned <= item["quantity"], "Return quantity exceeds the remaining units.")
                amount = item["net"] * returned // item["quantity"] - sum(line["amount"] for line in prior)
                lines.append({"sku": item["sku"], "name": item["name"], "quantity": quantity, "amount": amount})
            require(lines, "Enter at least one return quantity.")
            timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            refund = {"id": refund_id, "time": timestamp, "items": lines, "restock": restock, "total": sum(line["amount"] for line in lines)}
            db.execute("INSERT INTO refunds VALUES (?, ?, ?, ?)", (refund_id, sale_id, self.day(timestamp), json.dumps(refund)))
            if own_stock and restock:
                for line in lines:
                    db.execute("UPDATE products SET stock=stock+? WHERE sku=?", (line["quantity"], line["sku"]))

    def restocks(self, device):
        with self.connect() as db:
            rows = db.execute("SELECT r.payload FROM refunds r JOIN sales s ON s.id=r.sale_id WHERE s.device=?", (device,))
            records = [json.loads(row[0]) for row in rows]
            return [
                {"id": record["id"], "items": [{"sku": line["sku"], "quantity": line["quantity"]} for line in record["items"]]}
                for record in records if record["restock"]
            ]


class Shop:
    """One shop: its ledger, connections, logins and plan. A server has one shop, or many (shops.py)."""

    def open(self, ledger, zoho_sync=None, *, setup_code=None, zoho_config=None):
        self.setup_code = setup_code
        self.zoho_config = zoho_config
        self.connector = zoho.ZohoConnector(zoho_config) if zoho_config else None
        self.connecting = threading.Lock()
        self.selling = threading.Lock()  # stock is checked and the sale recorded as one step
        self.ledger = ledger
        self.zoho = zoho_sync
        self.threadline = threadline.ThreadlineSync(ledger)
        self.keys = Keys(Path(ledger.path).parent)  # people's own AI keys, for the help chat
        self.passwords = ledger.credentials()
        self.sessions = {}
        self.attempts = {}
        self.lock = threading.Lock()


class POSServer(ThreadingHTTPServer, Shop):
    def __init__(self, port, ledger, zoho_sync=None, *, host="127.0.0.1", setup_code=None, zoho_config=None, trust_proxy=False):
        super().__init__((host, port), Handler)
        self.trust_proxy = trust_proxy
        self.plan = plans.current()
        self.open(ledger, zoho_sync, setup_code=setup_code, zoho_config=zoho_config)


def back_up_daily(ledger, folder):
    while True:
        try:
            ledger.backup(folder)
        except (OSError, sqlite3.Error) as error:
            print(f"Backup failed: {error}", flush=True)
        time.sleep(3600)


def clean_name(value):
    require(isinstance(value, str), "Enter the cashier name.")
    name = " ".join(value.split())
    require(0 < len(name) <= 40, "Enter a cashier name of up to 40 characters.")
    return name


def clean_product(row, number):
    """One product as typed or from a spreadsheet row. Prices are in paise."""
    where = f"Row {number}: " if number else ""
    require(isinstance(row, dict), "Invalid request.")
    text = {key: " ".join(str(row.get(key) or "").split()) for key in ("sku", "name", "barcode")}
    require(0 < len(text["name"]) <= 120, where + "a product needs a name of up to 120 letters.")
    require(0 < len(text["sku"]) <= 80, where + f"{text['name']} needs a SKU of up to 80 letters.")
    require(len(text["barcode"]) <= 80, where + f"the barcode of {text['name']} is too long.")
    require(integer(row.get("price"), 999_999_999), where + f"check the price of {text['name']}.")
    stock = row.get("stock")
    require(stock is None or integer(stock, 1_000_000), where + f"the stock of {text['name']} has to be a whole number from 0 to 1,000,000.")
    return {**text, "price": row["price"], "stock": stock}


def clean_password(value, shortest):
    require(isinstance(value, str) and value.strip(), "Enter a nonblank password.")
    require(len(value) >= shortest, f"Use a password of at least {shortest} characters.")
    require(len(value) <= 200, "Use a password of up to 200 characters.")
    return value


class Handler(BaseHTTPRequestHandler):
    base = "/"  # where this shop's pages start
    support_by = "mail"  # how a question reaches us. With many shops: "tickets"

    @property
    def shop(self):
        return self.server

    def standing(self):
        """What the screens need to know about the shop's subscription. Nothing for our own shop."""
        return {}

    def send_bytes(self, code, data, content_type, cookie=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def reply(self, data, status=200, cookie=None):
        self.send_bytes(status, json.dumps(data).encode(), "application/json", cookie)

    def session(self):
        """Return the cookie token and the signed-in user ({role, id, name}) or None."""
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except CookieError:
            return "", None
        token = jar["pos_session"].value if "pos_session" in jar else ""
        with self.shop.lock:
            entry = self.shop.sessions.get(token)
            if entry is None or entry["expires"] <= time.monotonic():
                self.shop.sessions.pop(token, None)
                return token, None
            return token, {key: entry[key] for key in ("role", "id", "name")}

    def cookie(self, token, age):
        local = self.headers.get("Host") in (f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}")
        secure = "" if local else "; Secure"
        return f"pos_session={token}; Path={self.base}; HttpOnly; SameSite=Strict; Max-Age={age}{secure}"

    def read_body(self):
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        local_hosts = (f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}")
        require(origin == f"https://{host}" or (host in local_hosts and origin == f"http://{host}"), "Invalid request origin.")
        require(self.headers.get_content_type() == "application/json")
        size = int(self.headers.get("Content-Length", "0"))
        require(0 < size <= 256_000)
        body = json.loads(self.rfile.read(size))
        require(isinstance(body, dict))
        return body

    def client_ip(self):
        # The proxy adds the caller's address last; anything before it can be made up by the caller.
        forwarded = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip() if self.server.trust_proxy else ""
        return forwarded or self.client_address[0]

    def count_attempt(self, name):
        """Count a try before checking it. Limits are per caller, so a stranger cannot lock the owner out."""
        ip, now = self.client_ip(), time.monotonic()
        limits = {f"{name}|{ip}": 10, f"any|{ip}": 40, name: 300}
        with self.shop.lock:
            attempts = self.shop.attempts
            for key in [key for key, times in attempts.items() if times[-1] <= now - 60]:
                del attempts[key]
            recent = {key: [entry for entry in attempts.get(key, []) if entry > now - 60] for key in limits}
            if any(len(recent[key]) >= limit for key, limit in limits.items()):
                raise ClientError(429, "Too many attempts. Try again in a minute.")
            for key in limits:
                attempts[key] = recent[key] + [now]
        return f"{name}|{ip}", limits, now

    def forget_attempt(self, counted):
        own, limits, now = counted
        with self.shop.lock:
            self.shop.attempts.pop(own, None)
            for key in limits:
                times = self.shop.attempts.get(key, [])
                if now in times:
                    times.remove(now)
                if not times:
                    self.shop.attempts.pop(key, None)

    def check_password(self, secret, password, attempt_key, error_status=401, message="Incorrect password."):
        counted = self.count_attempt(attempt_key)
        # Hashing is slow on purpose: do it without holding up everyone else.
        if not verify_password(password, secret or NO_ACCOUNT) or secret is None:
            raise ClientError(error_status, message)
        self.forget_attempt(counted)

    def login(self, body, old_token):
        role, password = body.get("role"), body.get("password")
        require(role in ROLES and isinstance(password, str))
        if role == "admin":
            user, secret, key, message = {"id": "admin", "name": "Admin"}, None, "admin", "Incorrect password."
        else:
            name = clean_name(body.get("name"))
            match = next((c for c in self.shop.ledger.cashiers() if c["active"] and c["name"].lower() == name.lower()), None)
            user = match and {"id": match["id"], "name": match["name"]}
            secret, key, message = match and match["secret"], "cashier:" + name.lower(), "Incorrect cashier name or password."
        if role == "admin":
            secret = self.shop.passwords.get("admin")
        self.check_password(secret, password, key, message=message)
        with self.shop.lock:
            now = time.monotonic()
            self.shop.sessions = {k: v for k, v in self.shop.sessions.items() if v["expires"] > now and k != old_token}
            token = secrets.token_urlsafe(32)
            self.shop.sessions[token] = {"role": role, **user, "expires": now + SESSION_DURATION}
        self.reply({"role": role, **user, **plans.describe(self.shop.plan), **self.standing()}, cookie=self.cookie(token, SESSION_DURATION))

    def needs_setup(self):
        return bool(self.shop.setup_code) and "admin" not in self.shop.passwords

    def first_setup(self, body):
        """A hosted POS has no console: the owner sets the first passwords here, with the one-time setup code."""
        if not self.needs_setup():
            raise ClientError(409, "This POS is already set up. Sign in.")
        code = body.get("code")
        require(isinstance(code, str) and len(code) <= 200, "Enter the setup code.")
        admin = clean_password(body.get("adminPassword"), ADMIN_PASSWORD)
        name, password = clean_name(body.get("cashierName")), clean_password(body.get("cashierPassword"), CASHIER_PASSWORD)
        require(admin != password, "Use a cashier password that is different from the admin password.")
        self.count_attempt("setup")
        if not hmac.compare_digest(code.strip().encode(), self.shop.setup_code.encode()):
            raise ClientError(400, "That setup code is not right.")
        with self.shop.lock:
            if "admin" in self.shop.passwords:
                raise ClientError(409, "This POS is already set up. Sign in.")
            if not self.shop.ledger.cashiers():
                self.shop.ledger.add_cashier(name, password)
            self.shop.passwords.update(self.shop.ledger.save_passwords({"admin": admin}))
        self.reply({})

    def zoho_connection(self, body):
        """The admin's Connect Zoho Books screen."""
        connector = self.shop.connector
        if not connector:
            raise ClientError(400, "Connect Zoho on the POS computer with --zoho-setup.")
        def text(key, limit=300):
            value = body.get(key)
            require(isinstance(value, str) and 0 < len(value.strip()) <= limit, "Fill in every field.")
            return value.strip()
        step = body.get("step")
        try:
            if step == "sign-in":
                return self.reply({"organizations": connector.sign_in(text("clientId"), text("clientSecret"), text("code"))})
            if step == "reuse":
                return self.reply({"organizations": connector.sign_in()})
            if step == "organization":
                return self.reply({"locations": connector.organization(text("id"))})
            if step == "customers":
                return self.reply({"customers": connector.customers(text("search", 100))})
            require(step == "finish")
            require(type(body.get("pricesIncludeGst")) is bool, "Say whether your Zoho prices include GST.")
            config = connector.config(text("location"), text("customer"), body["pricesIncludeGst"])
            if self.shop.ledger.business()["receiptPrefix"] != "TSLC":
                config.setdefault("item_name_prefix", "")  # another shop: every item, not only names starting with TSLC
            moved = connector.moves(config)
            with self.shop.connecting:
                if moved and self.shop.zoho and self.shop.zoho.lists.all("making", "open", "closing"):
                    raise ClientError(409, "Close the open stall lists first. They belong to the organisation and location in use now.")
                summary = self.shop.zoho.summary() if self.shop.zoho else {"waiting": 0, "held": 0}
                waiting = summary["waiting"] + summary["held"]
                if moved and waiting and body.get("leaveWaiting") is not True:
                    raise ClientError(409, f"{waiting} sale(s) have not reached Zoho yet. If you change the organisation or location now, "
                                      "they will not be sent; they will be listed for you to enter by hand.", "waiting")
                # The old connection must be idle first, or a sale could be sent by both.
                if self.shop.zoho and not self.shop.zoho.finish():
                    raise ClientError(503, "Zoho is still busy. Try again in a minute.")
                zoho.save_config(connector.path, config)
                sync = zoho.ZohoSync(zoho.load_config(connector.path), self.shop.ledger)
                sync.start()
                self.shop.zoho = sync
                connector.draft = None
            return self.reply(connector.describe())
        except zoho.ZohoError as error:
            raise ClientError(502 if error.retry else 400, str(error))

    def end_sessions(self, keep, user_id):
        with self.shop.lock:
            self.shop.sessions = {k: v for k, v in self.shop.sessions.items() if k == keep or v["id"] != user_id}

    def confirm_admin(self, body, now_key):
        current = body.get("currentPassword")
        require(isinstance(current, str), "Enter the current admin password.")
        self.check_password(self.shop.passwords["admin"], current, now_key, error_status=400, message="Incorrect admin password.")

    def change_admin_password(self, body, token):
        password = clean_password(body.get("newPassword"), ADMIN_PASSWORD)
        self.confirm_admin(body, "change-password")
        with self.shop.lock:
            self.shop.passwords.update(self.shop.ledger.save_passwords({"admin": password}))
        self.end_sessions(token, "admin")
        self.reply({})

    def find_cashier(self, cashier_id):
        match = next((c for c in self.shop.ledger.cashiers() if c["id"] == cashier_id), None)
        if match is None:
            raise ClientError(404, "Cashier not found.")
        return match

    def not_admin_password(self, password):
        if verify_password(password, self.shop.passwords["admin"]):
            raise ClientError(400, "Use a cashier password that is different from the admin password.")

    def needs_plan(self, part):
        why = plans.missing(self.shop.plan, part)
        if why:
            raise ClientError(403, why)

    def room_for_cashier(self):
        plan = self.shop.plan
        if plan and plan["cashiers"] is not None and sum(c["active"] for c in self.shop.ledger.cashiers()) >= plan["cashiers"]:
            raise ClientError(403, f"The {plan['name']} plan has {plan['cashiers']} cashier logins. Turn one off, or move to a bigger plan.")

    def save_cashier(self, body):
        """Add a cashier, or for an existing id reset the password and/or turn the account on or off."""
        cashier_id = body.get("id")
        if cashier_id is None:
            name, password = clean_name(body.get("name")), clean_password(body.get("password"), CASHIER_PASSWORD)
            self.not_admin_password(password)
            self.room_for_cashier()
            return self.reply({"id": self.shop.ledger.add_cashier(name, password)})
        cashier = self.find_cashier(uuid(cashier_id))
        password, active = body.get("password"), body.get("active")
        require(active is None or type(active) is bool)
        if password is not None:
            password = clean_password(password, CASHIER_PASSWORD)
            self.not_admin_password(password)
        require(password is not None or active is not None)
        if active and not cashier["active"]:
            self.room_for_cashier()
        self.shop.ledger.update_cashier(cashier["id"], password=password, active=active)
        if password is not None or active is False:
            self.end_sessions(None, cashier["id"])
        if active is False:
            self.shop.keys.remove(cashier["id"])
        self.reply({})

    def stamp(self, sale, body, user):
        """Credit the sale to the cashier who rang it up, even if it uploads later under another sign-in."""
        claimed = body.get("cashierId")
        known = {c["id"]: c["name"] for c in self.shop.ledger.cashiers()}
        known["admin"] = "Admin"
        if isinstance(claimed, str) and claimed in known:
            sale["cashier"] = {"id": claimed, "name": known[claimed]}
        else:
            sale["cashier"] = {"id": user["id"], "name": user["name"]}
        if sale["cashier"]["id"] != user["id"]:
            sale["uploadedBy"] = user["name"]
        return sale

    def sale_problems(self, sale, user, stall_list=None):
        """What does not fit this sale, as (reason for the seller, note for the admin)."""
        problems = []
        limit = self.shop.ledger.max_discount()
        if user["role"] != "admin" and sale["discount"] * 100 > sale["subtotal"] * limit:
            problems.append((f"Cashiers can give a discount of up to {limit}%.", f"Discount above the {limit}% limit"))
        elif user["role"] != "admin":
            for line in sale["items"]:
                if line.get("discount", 0) * 100 > line["price"] * line["quantity"] * limit:
                    problems.append((f"Cashiers can give a discount of up to {limit}% on {line['name']}.",
                                     f"Discount on {line['name']} above the {limit}% limit"))
        sync = self.shop.zoho
        if not sync:
            return problems + self.own_stock_problems(sale)
        stall = str(sync.config["location_id"])
        known = {product["zoho"]: product for product in sync.catalog(everything=True)}
        listed = {row["zoho"]: row["left"] for row in sync.lists.figures(stall_list)} if stall_list else None
        for line in sale["items"]:
            product = known.get(line.get("zoho"))
            if not product:
                problems.append((f"{line['name']} is not in the POS's copy of Zoho.", f"{line['name']} was not in Zoho's list"))
                continue
            location = line.get("location") or stall
            left = listed.get(product["zoho"], 0) if stall_list else product["stock"] if location == stall else product["locations"].get(location, 0)
            if line["quantity"] > left:
                problems.append((f"Only {left} of {product['name']} left. Another device may have sold it. Change the bill.",
                                 f"Sold {line['quantity']} of {product['name']} with {left} in stock"))
            if line["price"] != product["price"]:
                problems.append((f"The price of {product['name']} has changed to ₹{product['price'] / 100:.2f}. Check the bill.",
                                 f"{product['name']} sold at ₹{line['price'] / 100:.2f}; Zoho price ₹{product['price'] / 100:.2f}"))
        return problems

    def own_stock_problems(self, sale):
        known = {product["sku"].lower(): product for product in self.shop.ledger.products()}
        problems = []
        for line in sale["items"] if known else ():
            product = known.get(line["sku"].lower())
            if not product:
                problems.append((f"{line['name']} is no longer on the product list.", f"{line['name']} was not on the product list"))
                continue
            left = max(product["stock"], 0)
            if line["quantity"] > left:
                problems.append((f"Only {left} of {product['name']} left. Another device may have sold it. Change the bill.",
                                 f"Sold {line['quantity']} of {product['name']} with {left} in stock"))
            if line["price"] != product["price"]:
                problems.append((f"The price of {product['name']} has changed to ₹{product['price'] / 100:.2f}. Check the bill.",
                                 f"{product['name']} sold at ₹{line['price'] / 100:.2f}; list price ₹{product['price'] / 100:.2f}"))
        return problems

    def change_products(self, body, user):
        """The admin's product list, when no Zoho is connected."""
        if self.shop.zoho:
            raise ClientError(400, "Products come from Zoho. Change them there.")
        action, ledger = body.get("action"), self.shop.ledger
        if action in ("add", "import"):
            rows = body.get("products")
            require(isinstance(rows, list) and 0 < len(rows) <= 5000, "Add between 1 and 5,000 products at a time.")
            entries = [clean_product(row, number if action == "import" else None) for number, row in enumerate(rows, 2)]
            skus = [entry["sku"].lower() for entry in entries]
            twice = next((sku for sku in skus if skus.count(sku) > 1), None) if len(set(skus)) < len(skus) else None
            require(not twice, f"The SKU {twice} is there more than once.")
            with self.shop.selling:
                ledger.save_products(entries, user["name"], new=action == "add")
        elif action == "move":
            require(type(body.get("delta")) is int and body["delta"], "Enter how many units to add, or a minus number to take away.")
            require(isinstance(body.get("sku"), str))
            with self.shop.selling:
                ledger.move_stock(uuid(body["id"]), body["sku"], body["delta"], user["name"])
        elif action == "remove":
            require(isinstance(body.get("sku"), str))
            ledger.remove_product(body["sku"])
        else:
            raise ClientError(400, "Unknown product action.")
        self.reply({})

    def record_sale(self, body, user):
        """Record a sale. With "check", nothing is recorded if stock, price or discount does not fit.

        A sale made offline has already happened: it is always kept, with a note for the admin instead.
        """
        sale = self.stamp(normalized_sale(body), body, user)
        flags, received = [], datetime.now(timezone.utc)
        made = datetime.fromisoformat(sale["time"])
        if not received - CLOCK_BEHIND <= made <= received + CLOCK_AHEAD:
            sale["deviceTime"], sale["time"] = sale["time"], received.isoformat(timespec="milliseconds")
            flags.append("The device's date or time was wrong; recorded when received")
        if sale["cashier"]["id"] == "admin" and user["role"] != "admin":
            flags.append(f"Credited to Admin but uploaded by {user['name']}")
        with self.shop.selling:
            late, stall_list = False, None
            if sale.get("list"):
                stall_list = self.shop.zoho and self.shop.zoho.lists.get(sale["list"])
                late = not stall_list or stall_list["state"] not in ("open", "making")
                if stall_list:
                    for line in sale["items"]:
                        line["location"] = stall_list["location"]
            if not self.shop.ledger.has_sale(sale["id"]):
                problems = self.sale_problems(sale, user, None if late else stall_list)
                if late:
                    problems.insert(0, ("This stall list is closed. Choose what you are selling from, above the products.",
                                        "Came in after its stall list was closed, so it is invoiced separately"))
                if problems and body.get("check") is True:
                    raise ClientError(409, " ".join(reason for reason, _ in problems), "review")
                flags += [note for _, note in problems]
            if flags:
                sale["flags"] = flags
            self.shop.ledger.add(sale, late, own_stock=not self.shop.zoho)
        if self.shop.zoho:
            self.shop.zoho.wake.set()
        self.shop.threadline.wake.set()
        self.reply({})

    def send_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.sqlite3"
            self.shop.ledger.copy_to(path)
            self.send_bytes(200, path.read_bytes(), "application/vnd.sqlite3")

    def zoho_report(self):
        if not self.shop.zoho:
            return {"connected": False}
        report = self.shop.zoho.summary()
        with self.shop.ledger.connect() as db:
            problems = db.execute("""
                SELECT s.payload, z.state, z.message, z.invoice_number FROM zoho_sales z JOIN sales s ON s.id = z.sale_id
                WHERE z.state IN ('error', 'review') OR (z.state = 'retrying' AND z.attempts >= ?) ORDER BY s.day DESC LIMIT 100
            """, (zoho.ALERT_ATTEMPTS,)).fetchall()
            since, = db.execute("SELECT value FROM meta WHERE key='zoho_since'").fetchone()
            db.execute("CREATE TABLE IF NOT EXISTS zoho_refunds_entered (refund_id TEXT PRIMARY KEY)")
            refunds = db.execute("""
                SELECT r.payload, s.payload, z.invoice_number FROM refunds r JOIN sales s ON s.id = r.sale_id
                LEFT JOIN zoho_sales z ON z.sale_id = s.id
                WHERE r.id NOT IN (SELECT refund_id FROM zoho_refunds_entered) ORDER BY r.rowid DESC LIMIT 100
            """).fetchall()
        settled = self.shop.zoho.lists.settled_refunds()
        report["problems"] = [
            {"saleId": sale["id"], "time": sale["time"], "total": sale["total"], "state": state, "message": message,
             "invoice": number, "cashier": sale.get("cashier", {}).get("name", "Unassigned")}
            for sale, state, message, number in ((json.loads(p), st, m, n) for p, st, m, n in problems)
        ]
        report["refunds"] = [
            {"id": refund["id"], "time": refund["time"], "total": refund["total"], "restock": refund["restock"],
             "invoice": number, "items": refund["items"], "saleId": sale["id"]}
            for refund, sale, number in ((json.loads(r), json.loads(p), n) for r, p, n in refunds)
            if sale["time"] >= since and refund["id"] not in settled
        ]
        return report

    def zoho_action(self, body):
        sync = self.shop.zoho
        if not sync:
            raise ClientError(400, "Zoho is not connected.")
        action = body.get("action")
        if sync.paused and action in ("refresh", "retry"):
            raise ClientError(400, "Zoho sync is paused. Resume it under Zoho sync first.")
        if action in ("pause", "resume"):
            sync.set_paused(action == "pause")
        elif action == "refresh":
            sync.full_refresh.set()
            sync.wake.set()
        elif action in ("retry", "checked"):
            sale_id = uuid(body.get("saleId"))
            (sync.retry if action == "retry" else sync.mark_checked)(sale_id)
        elif action == "refund-entered":
            refund_id = uuid(body.get("refundId"))
            with self.shop.ledger.connect() as db:
                db.execute("CREATE TABLE IF NOT EXISTS zoho_refunds_entered (refund_id TEXT PRIMARY KEY)")
                db.execute("INSERT OR IGNORE INTO zoho_refunds_entered VALUES (?)", (refund_id,))
        elif action == "barcode":
            item_id, barcode = body.get("itemId"), body.get("barcode")
            require(isinstance(item_id, str) and isinstance(barcode, str) and len(barcode.strip()) <= 80)
            try:
                sync.set_barcode(item_id, barcode.strip())
            except zoho.ZohoError as error:
                raise ClientError(400, str(error))
        else:
            raise ClientError(400, "Unknown Zoho action.")
        self.reply({})

    def stall_report(self, user):
        sync = self.shop.zoho
        try:
            names = sync.location_names()
        except zoho.ZohoError:
            names = sync.saved_location_names()
        stall = str(sync.config["location_id"])
        lists = [{**sync.lists.report(entry), "devices": self.shop.ledger.devices(entry["id"]) if entry["state"] == "open" else []}
                 for entry in sync.lists.all("making", "open", "closing") + sync.lists.all("closed", limit=30)]
        held = sync.lists.held()
        money = {"held": {"bills": len(held), "amount": sum(sale["total"] for sale in held)}}
        if user["role"] != "admin":
            money = {}
            for entry in lists:
                # Sales figures are for the admin. The cash, UPI and card totals stay, so anyone closing can check the box.
                entry.pop("amount")
                for day in entry["days"]:
                    day.pop("amount")
        self.reply({
            "stall": stall, "locations": [{"id": key, "name": name} for key, name in names.items()] or [{"id": stall, "name": "Stall"}],
            "items": [{key: item[key] for key in ("zoho", "name", "sku", "price", "locations")} for item in sync.catalog(everything=True)],
            "stockRead": sync.status["catalog"], "paused": sync.paused, "lists": lists, **money,
        })

    def stall_action(self, body, user):
        sync = self.shop.zoho
        action, list_id = body.get("action"), body.get("id")
        # Cashiers can take stock to a stall, add to it and close it. Lowering or removing a list stays with the admin.
        if user["role"] != "admin" and action not in ("orders", "create", "adopt", "make", "change", "close", "retry"):
            raise ClientError(403, "Sign in as admin to do this.")

        def name():
            value = " ".join(body["name"].split()) if isinstance(body.get("name"), str) else ""
            require(0 < len(value) <= 60, "Give the stall a name of up to 60 characters.")
            return value

        def quantities(key, least):
            lines = body.get(key)
            require(isinstance(lines, dict) and len(lines) <= 200, "Add at least one product.")
            for item, quantity in lines.items():
                require(item.isdigit() and len(item) <= 30, "Invalid product.")
                require(integer(quantity, 100_000) and quantity >= least, "Enter whole numbers.")
            return lines
        try:
            if action == "orders":
                return self.reply({"orders": sync.lists.zoho_orders()})
            if action == "end-day":
                sync.lists.end_day()
                return self.reply({})
            uuid(list_id)
            if action == "create":
                location, wanted = body.get("location"), quantities("lines", 1)
                require(isinstance(location, str) and location.isdigit() and len(location) <= 30, "Choose where the stock comes from.")
                require(wanted, "Add at least one product.")
                sync.lists.create(list_id, name(), location, wanted, user["name"])
            elif action == "adopt":
                require(isinstance(body.get("order"), str) and body["order"].isdigit(), "Choose an order.")
                sync.lists.adopt(list_id, body["order"], name(), user["name"])
            elif action == "make":
                with sync.transfer_lock:
                    sync.lists.make(list_id)
            elif action == "remove":
                sync.lists.remove(list_id)
            elif action == "change":
                wanted = quantities("lines", 0)
                # No sale may slip in between the check and the change.
                with self.shop.selling:
                    sync.lists.change(list_id, wanted, only_more=user["role"] != "admin")
            elif action == "close":
                counted, tomorrow = quantities("counted", 0), None
                if body.get("tomorrow"):
                    tomorrow = (uuid(body["tomorrow"]), name())
                    require(not sync.lists.get(tomorrow[0]), "That list exists already.")
                with self.shop.selling:
                    sync.lists.close(list_id, counted, user["name"], tomorrow)
            elif action == "retry":
                sync.lists.retry(list_id)
            else:
                raise ClientError(400, "Unknown action.")
        except zoho.ZohoError as error:
            raise ClientError(502 if error.retry else 400, str(error))
        self.reply({})

    def transfer_options(self):
        sync = self.shop.zoho
        if not sync:
            raise ClientError(400, "Zoho is not connected.")
        if not sync.can_transfer:
            raise ClientError(400, "Move stock inside Zoho Books, then press Refresh all from Zoho under Stall stock.")
        try:
            locations = sync.locations()
        except zoho.ZohoError as error:
            raise ClientError(502, str(error))
        stall = str(sync.config["location_id"])
        self.reply({
            "stall": next((loc for loc in locations if loc["id"] == stall), {"id": stall, "name": "Stall"}),
            "locations": [loc for loc in locations if loc["id"] != stall],
            "items": [{key: item[key] for key in ("zoho", "name", "sku", "stock", "locations")} for item in sync.catalog(everything=True)],
            "stockRead": sync.status["catalog"],
            "transfers": sync.transfers(),
        })

    def make_transfer(self, body):
        sync = self.shop.zoho
        if not sync:
            raise ClientError(400, "Zoho is not connected.")
        if not sync.can_transfer:
            raise ClientError(400, "Move stock inside Zoho Books, then press Refresh all from Zoho under Stall stock.")
        transfer_id = uuid(body.get("id"))
        direction, other, lines = body.get("direction"), body.get("otherLocation"), body.get("lines")
        require(direction in ("to-stall", "from-stall"), "Choose whether stock goes to or from the stall.")
        require(isinstance(other, str) and other.isdigit() and len(other) <= 30, "Choose the other Zoho location.")
        require(isinstance(lines, list) and 0 < len(lines) <= 200, "Add at least one product to move.")
        clean, seen = [], set()
        for line in lines:
            require(isinstance(line, dict), "Invalid product line.")
            item_id, quantity = line.get("itemId"), line.get("quantity")
            require(isinstance(item_id, str) and item_id.isdigit() and len(item_id) <= 30, "Invalid product.")
            require(item_id not in seen, "Each product can appear only once in a transfer.")
            require(type(quantity) is int and 0 < quantity <= 100_000, "Enter a whole number of units, at least 1.")
            seen.add(item_id)
            clean.append({"itemId": item_id, "quantity": quantity})
        try:
            result = sync.transfer(transfer_id, direction, other, clean)
        except zoho.ZohoError as error:
            raise ClientError(502 if error.retry else 400, str(error))
        self.reply(result)

    def help_chat(self, path, user):
        """The Ask button on every page. See helpchat/chat.py."""
        try:
            self.reply(Chat(self, user).answer(path.removeprefix("/api/ask").strip("/"), self.read_body() if self.command == "POST" else None))
        except Problem as problem:
            raise ClientError(problem.status, str(problem)) from None

    def ask_support(self, user, subject, text, page="", trouble=""):
        """Our own shop has no Help page, so its questions go by mail."""
        import tickets  # it needs this file first
        if not all(os.environ.get(name) for name in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS")):
            raise ClientError(503, "This server cannot send mail. Write to support@zoftiq.com; you can copy the text above.")
        shop = self.shop.ledger.business()["business"] or "StallMate"
        tickets.send_mail(os.environ.get("SUPPORT_MAIL", "support@zoftiq.com"), f"StallMate: {' '.join(subject.split())}",
                          f"{text}\n\nFrom: {user['name']}, {shop}\nPage: {page or '-'}\n" + (f"What went wrong: {trouble}\n" if trouble else ""))
        return None

    def route(self):
        self.answer(urlsplit(self.path))

    def answer(self, url):
        if self.command == "GET" and url.path in STATIC:
            path = ROOT / STATIC[url.path]
            if not path.is_file():
                raise ClientError(404, "File unavailable.")
            self.send_bytes(200, path.read_bytes(), MIME[path.suffix] + ("" if path.suffix in (".gz", ".woff2") else "; charset=utf-8"))
            return
        token, user = self.session()
        role = user and user["role"]
        action = self.command, url.path
        if action == ("GET", "/api/session"):
            return self.reply({**(user or {"role": None, **({"setup": True} if self.needs_setup() else {})}), **self.shop.ledger.business(), **(plans.describe(self.shop.plan) if user else {}), **self.standing()})
        if action == ("POST", "/api/setup"):
            return self.first_setup(self.read_body())
        if action == ("POST", "/api/login"):
            return self.login(self.read_body(), token)
        if action == ("POST", "/api/logout"):
            self.read_body()
            with self.shop.lock:
                self.shop.sessions.pop(token, None)
            return self.reply({}, cookie=self.cookie("", 0))
        if not url.path.startswith("/api/"):
            raise ClientError(404, "Page unavailable.")
        if role is None:
            raise ClientError(401, "Sign in to continue.")
        if url.path == "/api/ask" or url.path.startswith("/api/ask/"):
            return self.help_chat(url.path, user)
        protected = (("GET", "/api/sales"), ("GET", "/api/items-sold"), ("POST", "/api/refunds"), ("POST", "/api/passwords"),
                     ("GET", "/api/cashiers"), ("POST", "/api/cashiers"), ("GET", "/api/zoho"), ("POST", "/api/zoho"),
                     ("GET", "/api/transfers"), ("POST", "/api/transfers"),
                     ("GET", "/api/zoho/connection"), ("POST", "/api/zoho/connection"),
                     ("GET", "/api/backup"), ("POST", "/api/settings"), ("POST", "/api/products"),
                     ("GET", "/api/threadline"), ("POST", "/api/threadline"))
        if action in protected and role != "admin":
            raise ClientError(403, "Admin access required.")
        if url.path == "/api/items-sold":
            self.needs_plan("items-sold")
        if action == ("POST", "/api/threadline"):
            self.needs_plan("threadline")
        if action == ("POST", "/api/zoho/connection"):
            self.needs_plan("zoho")
        if action == ("POST", "/api/passwords"):
            return self.change_admin_password(self.read_body(), token)
        if action == ("GET", "/api/cashiers"):
            return self.reply([{k: c[k] for k in ("id", "name", "active")} for c in self.shop.ledger.cashiers()])
        if action == ("POST", "/api/cashiers"):
            return self.save_cashier(self.read_body())
        if action == ("GET", "/api/my-sales"):
            # Today's sales by the signed-in person, so anyone can look back at what was sold.
            today = datetime.now(INDIA).strftime("%Y-%m-%d")
            return self.reply([sale for sale in self.shop.ledger.history(today)
                               if (sale.get("cashier") or {}).get("id") == user.get("id")
                               and datetime.fromisoformat(sale["time"]).astimezone(INDIA).strftime("%Y-%m-%d") == today])
        if action == ("GET", "/api/sales"):
            day = parse_qs(url.query).get("day", [""])[0]
            require(re.fullmatch(r"\d{4}-\d{2}-\d{2}", day))
            sales = self.shop.ledger.history(day)
            if self.shop.zoho:
                statuses = self.shop.zoho.statuses([sale["id"] for sale in sales])
                with self.shop.ledger.connect() as db:
                    listed = {row[0] for row in db.execute("SELECT sale_id FROM stall_sales WHERE late=0")}
                held = {sale["id"] for sale in self.shop.zoho.lists.held()}
                for sale in sales:
                    sale["zoho"] = statuses.get(sale["id"]) or ({"state": "listed"} if sale["id"] in listed else None)
                    if sale["id"] in held and (sale["zoho"] or {}).get("state") in (None, "pending"):
                        sale["zoho"] = {"state": "day"}
            return self.reply(sales)
        if action == ("POST", "/api/sales"):
            return self.record_sale(self.read_body(), user)
        if action == ("GET", "/api/backup"):
            return self.send_backup()
        if action == ("POST", "/api/settings"):
            body = self.read_body()
            if "business" in body:
                name = body["business"]
                require(isinstance(name, str) and 0 < len(" ".join(name.split())) <= 60, "Enter the shop's name, up to 60 letters.")
                self.shop.ledger.set_business(" ".join(name.split()))
                return self.reply({})
            if "invoicePer" in body:
                require(body["invoicePer"] in ("day", "bill"))
                self.shop.ledger.set_invoice_per(body["invoicePer"])
                if self.shop.zoho:
                    self.shop.zoho.wake.set()
                return self.reply({})
            percent = body.get("maxDiscount")
            require(integer(percent, 100), "Enter a whole number from 0 to 100.")
            self.shop.ledger.set_max_discount(percent)
            return self.reply({})
        if action == ("GET", "/api/invoice"):
            sale_id = uuid(parse_qs(url.query).get("sale", [""])[0])
            found = self.shop.zoho.statuses([sale_id]).get(sale_id, {}) if self.shop.zoho else {}
            return self.reply({"state": found.get("state"), "invoice": found.get("invoice"), "paused": bool(self.shop.zoho and self.shop.zoho.paused)})
        if action == ("GET", "/api/catalog"):
            limit = {"maxDiscount": self.shop.ledger.max_discount(), **self.shop.ledger.business()}
            if not self.shop.zoho:
                # Until the admin lists the first product here, each device keeps the products typed into it.
                own = self.shop.ledger.products()
                return self.reply({"source": "shared", "products": own, **limit} if own or self.shop.ledger.listed() else {"source": "manual", **limit})
            health = self.shop.zoho.health()
            query = {key: values[0] for key, values in parse_qs(url.query).items()}
            if query.get("device"):
                waiting = query.get("waiting", "0")
                require(waiting.isdigit() and len(waiting) <= 6)
                self.shop.ledger.seen(uuid(query["device"]), user["name"], query.get("list") and uuid(query["list"]), int(waiting))
            if role == "admin":
                limit["attention"] = health["attention"]
                limit["invoicePer"] = self.shop.ledger.invoice_per()
            # "products" is what the stall can sell now; "everything" lets a device recognise the rest offline.
            return self.reply({"source": "zoho", "transfers": self.shop.zoho.can_transfer, "products": self.shop.zoho.catalog(),
                               "everything": self.shop.zoho.offline_catalog(), "zoho": health,
                               "lists": self.shop.zoho.lists.for_sale(), **limit})
        if action == ("GET", "/api/threadline"):
            return self.reply(self.shop.threadline.status())
        if action == ("POST", "/api/threadline"):
            address = self.read_body().get("address")
            if address is None:
                self.shop.threadline.disconnect()
            else:
                address = threadline.clean_address(address)
                require(address, "That is not an address from Threadline. In Threadline, open Other data, add a source and copy its address.")
                self.shop.threadline.connect(address)
            return self.reply(self.shop.threadline.status())
        if action == ("POST", "/api/products"):
            return self.change_products(self.read_body(), user)
        if action == ("GET", "/api/zoho/search"):
            if not self.shop.zoho:
                raise ClientError(400, "Zoho is not connected.")
            query = parse_qs(url.query).get("q", [""])[0]
            require(len(query) <= 200)
            return self.reply(self.shop.zoho.search(query))
        if action == ("GET", "/api/zoho/products"):
            if not self.shop.zoho:
                raise ClientError(400, "Zoho is not connected.")
            return self.reply({"items": self.shop.zoho.all_products()})
        if action == ("GET", "/api/zoho"):
            return self.reply(self.zoho_report())
        if action == ("POST", "/api/zoho"):
            return self.zoho_action(self.read_body())
        if action == ("GET", "/api/zoho/connection"):
            connector = self.shop.connector
            return self.reply({**(connector.describe() if connector else {"connected": bool(self.shop.zoho)}), "available": bool(connector)})
        if action == ("POST", "/api/zoho/connection"):
            return self.zoho_connection(self.read_body())
        if url.path == "/api/stalls" and self.command in ("GET", "POST"):
            if not self.shop.zoho:
                raise ClientError(400, "Zoho is not connected.")
            return self.stall_report(user) if self.command == "GET" else self.stall_action(self.read_body(), user)
        if action == ("GET", "/api/transfers"):
            return self.transfer_options()
        if action == ("POST", "/api/transfers"):
            return self.make_transfer(self.read_body())
        if action == ("GET", "/api/items-sold"):
            query = parse_qs(url.query)
            try:
                first, last = (date.fromisoformat(query.get(key, [""])[0]) for key in ("from", "to"))
            except ValueError:
                raise ClientError(400, "Choose both dates.") from None
            require(first <= last, "The first date is after the last date.")
            require((last - first).days <= 366, "Choose at most one year.")
            return self.reply(self.shop.ledger.items_sold(first.isoformat(), last.isoformat()))
        if action == ("POST", "/api/refunds"):
            body = self.read_body()
            with self.shop.selling:  # a stall list is closed with the returns given until then
                self.shop.ledger.refund(body, own_stock=not self.shop.zoho)
            return self.reply({})
        if action == ("GET", "/api/restocks"):
            device = uuid(parse_qs(url.query).get("device", [""])[0])
            return self.reply(self.shop.ledger.restocks(device))
        raise ClientError(404, "Page unavailable.")

    def handle_request(self):
        try:
            self.route()
        except ClientError as error:
            self.reply({"error": str(error), **({"code": error.code} if error.code else {})}, error.status)
        except (ValueError, KeyError, TypeError, OverflowError, AttributeError):
            self.reply({"error": "Invalid request."}, 400)
        except sqlite3.IntegrityError:
            self.reply({"error": "Transaction ID already exists."}, 409)

    do_GET = handle_request
    do_POST = handle_request

    def log_message(self, _format, *args):
        # Avoid logging query parameters, device IDs, or credentials.
        return


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--port", type=int, default=8765)
    cli.add_argument("--host", default="127.0.0.1", help="address to listen on; use 0.0.0.0 only behind an HTTPS proxy")
    cli.add_argument("--backup-dir", type=Path, help="keep a dated copy of the ledger here for each of the last 30 days")
    cli.add_argument("--trust-proxy", action="store_true", help="take the caller's address from the HTTPS proxy in front of the POS")
    cli.add_argument("--db", type=Path, default=Path.home() / ".slowlife-pos" / "ledger.sqlite3")
    cli.add_argument("--zoho-config", type=Path, default=Path.home() / ".slowlife-pos" / "zoho.json")
    cli.add_argument("--zoho-setup", action="store_true", help="connect the POS to Zoho Books, then exit")
    args = cli.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.zoho_setup:
        zoho.setup(args.zoho_config)
        return
    args.db.parent.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(args.db)
    # Hosted, there is no console to ask on: the owner opens the site and uses this code once.
    setup_code = os.environ.get("POS_SETUP_CODE", "").strip()
    if "admin" not in ledger.credentials() and not setup_code:
        admin = os.environ.get("POS_ADMIN_PASSWORD") or getpass.getpass("Set admin password: ")
        if not admin.strip():
            cli.error("Enter a nonblank admin password.")
        ledger.save_passwords({"admin": admin}, initialize=True)
    if not ledger.cashiers() and not setup_code:
        name = os.environ.get("POS_CASHIER_NAME") or input("First cashier's name: ")
        cashier = os.environ.get("POS_CASHIER_PASSWORD") or getpass.getpass(f"Set password for {name.strip()}: ")
        if verify_password(cashier, ledger.credentials()["admin"]):
            cli.error("Use a cashier password that is different from the admin password.")
        try:
            ledger.add_cashier(clean_name(name), clean_password(cashier))
        except ClientError as error:
            cli.error(str(error))
    plan = plans.current()
    config = None if plans.missing(plan, "zoho") else zoho.load_config(args.zoho_config)
    sync = zoho.ZohoSync(config, ledger) if config else None
    if args.backup_dir:
        threading.Thread(target=back_up_daily, args=(ledger, args.backup_dir), daemon=True, name="backup").start()
    with POSServer(args.port, ledger, sync, host=args.host, setup_code=setup_code, zoho_config=args.zoho_config,
                   trust_proxy=args.trust_proxy) as server:
        if sync:
            sync.start()
            if sync.can_transfer:
                print("This connection still uses Zoho Inventory. To use Zoho Books only, run with --zoho-setup.", flush=True)
            print(f"Connected through {zoho.APPS[config['app']][0]}. Stall stock and invoices sync in the background.", flush=True)
        else:
            print("Zoho not connected (stock is managed in the POS). Connect it under Settings > Zoho Books.", flush=True)
        if not plans.missing(plan, "threadline"):
            server.threadline.start()
        print(f"StallMate is running at http://{args.host}:{args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
