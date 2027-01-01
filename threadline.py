"""Optional: customers who leave a phone number at the stall also appear as contacts in Threadline.

Sends the name, phone and email typed at checkout, when they last bought and how much in all. Nothing is sent for a sale
without a phone number, and nobody is marked as having agreed to marketing. Billing never waits for this.
"""
import json
import logging
import os
import re
import threading
import urllib.error
import urllib.request
from datetime import datetime

HOST = os.environ.get("POS_THREADLINE_HOST", "threadline.zoftiq.com")
ADDRESS = re.compile(r"^(https?)://([^/?#@\s]+)/api/inbound/([\w-]{20,64})/?$")
BATCH = 20
log = logging.getLogger("stallmate")


def clean_address(value):
    """The address copied from Threadline, or None if it is not one."""
    match = ADDRESS.match(value.strip()) if isinstance(value, str) else None
    local = HOST.startswith("127.0.0.1")
    return match and match[2] == HOST and (match[1] == "https" or local) and match[0].rstrip("/") or None


def digits(phone):
    """One form for one number: 98765 43210 and +91 98765-43210 are the same person."""
    number = re.sub(r"\D", "", phone).lstrip("0")
    return number[2:] if len(number) == 12 and number.startswith("91") else number


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class ThreadlineSync:
    def __init__(self, ledger):
        self.ledger = ledger
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = None

    def setting(self, db, key):
        row = db.execute("SELECT value FROM meta WHERE key=?", ("threadline_" + key,)).fetchone()
        return row[0] if row else None

    def save(self, db, **values):
        for key, value in values.items():
            if value is None:
                db.execute("DELETE FROM meta WHERE key=?", ("threadline_" + key,))
            else:
                db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", ("threadline_" + key, str(value)))

    def status(self):
        with self.ledger.connect() as db:
            return {"connected": self.setting(db, "address") is not None, "sent": int(self.setting(db, "sent") or 0),
                    "problem": self.setting(db, "problem")}

    def connect(self, address):
        """Customers of sales from now on are sent. Earlier ones are not."""
        with self.lock, self.ledger.connect() as db:
            last, = db.execute("SELECT COALESCE(MAX(rowid), 0) FROM sales").fetchone()
            self.save(db, address=address, after=last, sent=0, problem=None)
        self.wake.set()

    def disconnect(self):
        with self.lock, self.ledger.connect() as db:
            self.save(db, address=None, after=None, sent=None, problem=None)

    def person(self, db, sale):
        """The customer of this sale with everything they bought so far, less returns."""
        customer, key = sale["customer"], digits(sale["customer"]["phone"])
        spent, times = 0, []
        for sale_id, payload in db.execute("SELECT id, payload FROM sales WHERE payload LIKE '%\"phone\"%'"):
            other = json.loads(payload)
            if digits((other.get("customer") or {}).get("phone", "")) == key:
                spent += other["total"] - sum(refund["total"] for refund in self.ledger.refunds(db, sale_id))
                times.append(other["time"])
        return {"app": "stallmate", "name": customer.get("name", ""), "phone": customer["phone"], "email": customer.get("email", ""),
                "last_stall_purchase": self.ledger.day(max(times, key=datetime.fromisoformat)), "stall_purchases": len(times), "stall_total": f"{spent / 100:.2f}"}

    def send_new(self):
        """Send the next customers. Returns whether there may be more."""
        with self.lock:
            with self.ledger.connect() as db:
                address, after = self.setting(db, "address"), int(self.setting(db, "after") or 0)
                if not address:
                    return False
                rows = db.execute("SELECT rowid, payload FROM sales WHERE rowid>? ORDER BY rowid LIMIT 500", (after,)).fetchall()
                people, upto = {}, after
                for rowid, payload in rows:
                    sale = json.loads(payload)
                    phone = (sale.get("customer") or {}).get("phone")
                    if phone and digits(phone) not in people:
                        if len(people) == BATCH:
                            break
                        people[digits(phone)] = self.person(db, sale)
                    upto = rowid
            if people:
                request = urllib.request.Request(address, data=json.dumps(list(people.values())).encode(), headers={"Content-Type": "application/json"}, method="POST")
                try:
                    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
                        response.read()
                except urllib.error.HTTPError as error:
                    self.note("Threadline no longer knows this address. Copy it again from Threadline." if error.code == 404
                              else "This source is turned off in Threadline." if error.code == 403 else f"Threadline answered {error.code}. It is tried again by itself.")
                    return False
                except (urllib.error.URLError, TimeoutError, OSError):
                    self.note("Threadline could not be reached. It is tried again by itself.")
                    return False
            with self.ledger.connect() as db:
                self.save(db, after=upto, sent=int(self.setting(db, "sent") or 0) + len(people), problem=None)
            return bool(rows) and upto < rows[-1][0] or len(rows) == 500

    def note(self, problem):
        log.warning("%s", problem)
        with self.ledger.connect() as db:
            self.save(db, problem=problem)

    def run(self):
        while not self.stop.is_set():
            try:
                while self.send_new():
                    pass
            except Exception:  # never let a surprise here stop the POS from sending later
                log.exception("Threadline sync")
            self.wake.wait(300)
            self.wake.clear()

    def start(self):
        if not self.thread:
            self.thread = threading.Thread(target=self.run, daemon=True, name="threadline")
            self.thread.start()
