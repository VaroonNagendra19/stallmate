"""Stall lists: the stock taken to one stall, kept in Zoho as a Sales Order.

making  -> the Sales Order is not in Zoho yet (Zoho was busy); nothing can be sold from it, unless it goes on from
           yesterday's list ("follows"): that stock is on the table already
open    -> confirmed in Zoho, which reserves the stock; sales only lower the list in the POS
closing -> selling has stopped; the order is cut down to what was sold, then the sales are invoiced against it:
           one invoice for each day, or one for each bill if the admin chose that
closed  -> every sale is invoiced; stock that was not sold is free again
"""
import json
import time
from datetime import datetime, timezone

import zoho

SMALL_BILL = 200_00  # paise: with an invoice for each bill, smaller ones still share one (CGST section 31(3)(b), rule 46)
DONE = ("paid", "review", "skipped")
COLUMNS = ("id", "name", "location", "lines", "state", "order_id", "order_number", "own", "created", "created_by", "closing", "closed",
           "closed_by", "counted", "netted", "released", "message", "attempts", "next_try", "follows", "cash")
JSON_COLUMNS = ("lines", "counted", "netted", "cash")


def problem(message, retry=False):
    return zoho.ZohoError(message, retry=retry)


class StallLists:
    def __init__(self, sync):
        self.sync, self.ledger = sync, sync.ledger
        with self.ledger.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS group_invoices (
                    reference TEXT PRIMARY KEY, day TEXT NOT NULL, list_id TEXT, netted TEXT NOT NULL DEFAULT '[]', invoice_id TEXT,
                    payments TEXT NOT NULL DEFAULT '{}', done INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS group_sales (sale_id TEXT PRIMARY KEY, reference TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS group_sales_reference ON group_sales(reference);
                CREATE TABLE IF NOT EXISTS stall_lists (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, location TEXT NOT NULL, lines TEXT NOT NULL, state TEXT NOT NULL,
                    order_id TEXT, order_number TEXT, own INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL, created_by TEXT NOT NULL,
                    closing TEXT, closed TEXT, closed_by TEXT, counted TEXT NOT NULL DEFAULT '{}', netted TEXT NOT NULL DEFAULT '[]',
                    released INTEGER NOT NULL DEFAULT 0, message TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0
                )""")
            have = {row[1] for row in db.execute("PRAGMA table_info(stall_lists)")}
            if "follows" not in have:
                db.execute("ALTER TABLE stall_lists ADD COLUMN follows TEXT")
            if "cash" not in have:  # what was counted in the cash box at closing
                db.execute("ALTER TABLE stall_lists ADD COLUMN cash TEXT NOT NULL DEFAULT '{}'")

    # ---- reading ---------------------------------------------------------------------------

    def all(self, *states, limit=10_000):
        where = f"WHERE state IN ({','.join('?' * len(states))})" if states else ""
        with self.ledger.connect() as db:
            rows = db.execute(f"SELECT {', '.join(COLUMNS)} FROM stall_lists {where} ORDER BY created DESC LIMIT ?", (*states, limit)).fetchall()
        return [{key: json.loads(value) if key in JSON_COLUMNS else value for key, value in zip(COLUMNS, row)} for row in rows]

    def get(self, list_id):
        return next((entry for entry in self.all() if entry["id"] == list_id), None)

    def need(self, list_id, *states):
        entry = self.get(list_id)
        if not entry:
            raise problem("That stall list no longer exists.")
        if entry["state"] not in states:
            raise problem("That stall list is " + {"making": "not in Zoho yet", "open": "still open"}.get(entry["state"], "already closed") + ".")
        return entry

    def save(self, list_id, **fields):
        fields = {key: json.dumps(value) if key in JSON_COLUMNS else value for key, value in fields.items()}
        with self.ledger.connect() as db:
            db.execute(f"UPDATE stall_lists SET {', '.join(key + '=?' for key in fields)} WHERE id=?", (*fields.values(), list_id))

    def sales(self, list_id):
        """The sales made from a list, each with its returns. Sales that came in after it was closed are not among them."""
        with self.ledger.connect() as db:
            sales = [json.loads(row[0]) for row in db.execute("""
                SELECT s.payload FROM stall_sales l JOIN sales s ON s.id = l.sale_id WHERE l.list_id=? AND l.late=0 ORDER BY s.rowid
            """, (list_id,))]
            for sale in sales:
                sale["returns"] = self.ledger.refunds(db, sale["id"])
        return sales

    def figures(self, entry, sales=None):
        """Each product of the list with what was taken, sold, brought back and is left."""
        moved = {}
        for sale in self.sales(entry["id"]) if sales is None else sales:
            zoho_ids = {line["sku"]: line.get("zoho") for line in sale["items"]}
            for line in sale["items"]:
                moved.setdefault(line.get("zoho"), {"sku": line["sku"], "name": line["name"], "sold": 0, "returned": 0, "damaged": 0})["sold"] += line["quantity"]
            for refund in sale["returns"]:
                for line in refund["items"]:
                    moved[zoho_ids[line["sku"]]]["returned" if refund["restock"] else "damaged"] += line["quantity"]
        rows = [{key: line[key] for key in ("zoho", "sku", "name", "price", "taken")} for line in entry["lines"]]
        listed = {row["zoho"] for row in rows}
        rows += [{"zoho": item, "sku": seen["sku"], "name": seen["name"], "price": 0, "taken": 0} for item, seen in moved.items() if item not in listed]
        for row in rows:
            seen = moved.get(row["zoho"], {"sold": 0, "returned": 0, "damaged": 0})
            row.update(sold=seen["sold"] - seen["returned"] - seen["damaged"], damaged=seen["damaged"])
            row["left"] = max(row["taken"] - seen["sold"] + seen["returned"], 0)
        return rows

    def for_sale(self):
        """The open lists as a device needs them: the products taken, at today's price, with what is left."""
        opened = [entry for entry in self.all("open", "making") if entry["state"] == "open" or entry["follows"]]
        if not opened:
            return []
        known = {product["zoho"]: product for product in self.sync.catalog(everything=True)}
        names = self.sync.saved_location_names()
        return [{"id": entry["id"], "name": entry["name"], "follows": entry["follows"], "order": entry["order_number"], "location": entry["location"],
                 "locationName": names.get(entry["location"], ""),
                 "products": [{"sku": row["sku"], "name": row["name"], "zoho": row["zoho"], "stock": row["left"], "taken": row["taken"],
                               "price": known.get(row["zoho"], row)["price"], "barcode": known.get(row["zoho"], {}).get("barcode", "")}
                              for row in self.figures(entry) if row["taken"]]} for entry in reversed(opened)]

    def reserved(self):
        """Stock on lists that a stock reading may not show yet, by (item id, location) -> [(when Zoho reserved it, quantity)]."""
        result = {}
        for entry in self.all():
            for line in entry["lines"]:
                result.setdefault((line["zoho"], entry["location"]), []).extend((when, quantity) for when, quantity in line["reserved"])
        return result

    def settled_refunds(self):
        """Refunds given before the invoice was made: that stock is simply not invoiced, so nothing needs entering in Zoho."""
        refunds = {refund for entry in self.all("closing", "closed") for refund in entry["netted"]}
        for entry in self.all("open", "making"):
            refunds |= {refund["id"] for sale in self.sales(entry["id"]) for refund in sale["returns"]}
        refunds |= {refund for group in self.groups("g.list_id IS NULL AND g.netted != '[]'") for refund in group["netted"]}
        held = self.held()
        with self.ledger.connect() as db:
            refunds |= {refund["id"] for sale in held for refund in self.ledger.refunds(db, sale["id"])}
        return refunds

    def report(self, entry):
        sales = self.sales(entry["id"])
        states = self.sync.statuses([sale["id"] for sale in sales])
        names = self.sync.saved_location_names()
        money = sum(sale["total"] - sum(refund["total"] for refund in sale["returns"]) for sale in sales)
        takings = {method: 0 for method in zoho.METHODS}
        for sale in sales:  # money in, less what was handed back, by way of payment
            for method, amount in zoho.paid_by(sale, sale["total"] - sum(refund["total"] for refund in sale["returns"])).items():
                takings[method] += amount
        cash = dict(entry["cash"])
        if cash:
            cash["expected"] = cash.get("start", 0) + takings["Cash"]
        return {**{key: entry[key] for key in ("id", "name", "state", "created", "closing", "closed", "message", "counted", "follows")},
                "takings": takings, "cash": cash, **self.event(entry),
                "order": entry["order_number"], "location": entry["location"], "locationName": names.get(entry["location"], ""),
                "lines": self.figures(entry, sales), "bills": len(sales), "amount": money,
                "invoices": len({states[sale["id"]]["invoice"] for sale in sales if sale["id"] in states and states[sale["id"]]["invoice"]}),
                "waiting": sum(states.get(sale["id"], {}).get("state") not in DONE for sale in sales),
                "attention": [states[sale["id"]]["message"] for sale in sales if states.get(sale["id"], {}).get("state") == "error"]}

    # ---- making and changing a list (admin) ------------------------------------------------

    def products(self, location, wanted, current=None):
        """Checks the quantities against Zoho's latest stock. "current" is what the list already holds."""
        current = current or {}
        try:
            for item in self.sync.client.items([item for item in wanted if wanted[item] > current.get(item, 0)]):
                self.sync.save_item(item)
        except zoho.ZohoError as error:
            if error.retry:
                raise
            raise problem("A product was not found in Zoho. Refresh the stock, then try again.") from None
        known = {product["zoho"]: product for product in self.sync.catalog(everything=True)}
        for item, quantity in wanted.items():
            more = quantity - current.get(item, 0)
            if more <= 0:
                continue
            if item not in known:
                raise problem("A chosen product is not one the POS sells. Refresh the stock, then try again.")
            available = known[item]["locations"].get(location, 0)
            if more > available:
                raise problem(f"Only {available} of {known[item]['name']} free there; you asked for {more}.")
        return known

    def create(self, list_id, name, location, wanted, by):
        """Makes the Sales Order that reserves the stock. Safe to repeat with the same id."""
        with self.sync.transfer_lock:
            entry = self.get(list_id)
            if not entry:
                if location not in {loc["id"] for loc in self.sync.locations()}:
                    raise problem("That Zoho location was not found or is inactive.")
                known = self.products(location, wanted)
                lines = [{"zoho": item, "sku": known[item]["sku"], "name": known[item]["name"], "price": known[item]["price"],
                          "taken": quantity, "reserved": [[None, quantity]]} for item, quantity in wanted.items()]
                with self.ledger.connect() as db:
                    db.execute("INSERT INTO stall_lists (id, name, location, lines, state, created, created_by) VALUES (?, ?, ?, ?, 'making', ?, ?)",
                               (list_id, name, location, json.dumps(lines), zoho.now(), by))
            return self.make(list_id)

    def reference(self, entry):
        return "STALL-" + entry["id"][:8].upper()

    def find_order(self, entry):
        found = self.sync.client.call("GET", "/salesorders", {"reference_number": self.reference(entry)}).get("salesorders", [])
        return next((order for order in found if order.get("reference_number") == self.reference(entry)), None)

    def order(self, order_id):
        return self.sync.client.call("GET", f"/salesorders/{order_id}")["salesorder"]

    def order_line(self, item, quantity, price, location, line_id=None):
        return {**({"line_item_id": line_id} if line_id else {}), "item_id": item, "quantity": quantity, "rate": zoho.rupees(price), "location_id": location}

    def make(self, list_id):
        """Puts a list in Zoho, looking first whether an earlier try got through."""
        entry = self.need(list_id, "making", "open")
        if entry["state"] == "open":
            return entry
        before = entry["follows"] and self.get(entry["follows"])
        if before and not before["released"]:
            raise problem(f"{before['name']} is still being closed in Zoho. This list follows by itself.", retry=True)
        call = self.sync.client.call
        try:
            order = self.find_order(entry)
            if not order:
                order = call("POST", "/salesorders", body={
                    "customer_id": self.sync.config["customer_id"], "date": datetime.now(zoho.INDIA).date().isoformat(),
                    "reference_number": self.reference(entry), "is_inclusive_tax": True, "notes": f"Stock taken for the stall: {entry['name']}.",
                    "line_items": [self.order_line(line["zoho"], line["taken"], line["price"], entry["location"]) for line in entry["lines"]],
                })["salesorder"]
            self.confirm(order)
            order = self.order(order["salesorder_id"])
            if order.get("status") in ("draft", "pending_approval"):
                raise problem("The Sales Order is waiting for approval in Zoho. Approve it there, then try again.", retry=True)
            self.link(entry, order)
        except zoho.ZohoError as error:
            self.save(list_id, message=str(error))
            raise
        self.read_stock(entry)
        return self.get(list_id)

    def confirm(self, order):
        if order.get("status") == "draft":
            # The same step has a different name in the two Zoho apps.
            step = "open" if self.sync.config["app"] == "books" else "confirmed"
            self.sync.client.call("POST", f"/salesorders/{order['salesorder_id']}/status/{step}")

    def link(self, entry, order):
        when = zoho.now()
        for line in entry["lines"]:
            line["reserved"] = [[when if since is None else since, quantity] for since, quantity in line["reserved"]]
        self.save(entry["id"], state="open", order_id=str(order["salesorder_id"]), order_number=order.get("salesorder_number"),
                  lines=entry["lines"], message=None)

    def read_stock(self, entry):
        """Shows the new stock straight away; if that fails, the next regular reading does."""
        try:
            for item in self.sync.client.items([line["zoho"] for line in entry["lines"]]):
                self.sync.save_item(item)
        except zoho.ZohoError:
            pass

    def change(self, list_id, wanted, only_more=False):
        """Sets how much is taken of each product: more stock fetched during the stall, or some sent back."""
        with self.sync.transfer_lock:
            entry = self.need(list_id, "open")
            current = {line["zoho"]: line["taken"] for line in entry["lines"]}
            out = {row["zoho"]: row["taken"] - row["left"] for row in self.figures(entry)}
            for row in entry["lines"]:
                if only_more and wanted.get(row["zoho"], row["taken"]) < row["taken"]:
                    raise problem(f"You can only add stock. The list has {row['taken']} of {row['name']}; the admin can lower that.")
                if wanted.get(row["zoho"], row["taken"]) < out[row["zoho"]]:
                    raise problem(f"{out[row['zoho']]} of {row['name']} are already sold, so the list cannot hold fewer.")
            known = self.products(entry["location"], wanted, current)
            placed = {str(line["item_id"]): line for line in self.order(entry["order_id"])["line_items"]}
            lines = entry["lines"] + [{"zoho": item, "sku": known[item]["sku"], "name": known[item]["name"], "price": known[item]["price"],
                                       "taken": 0, "reserved": []} for item in wanted if item not in current and wanted[item]]
            self.rewrite(entry["order_id"], [
                self.order_line(line["zoho"], wanted.get(line["zoho"], line["taken"]), line["price"], entry["location"], placed.get(line["zoho"], {}).get("line_item_id"))
                for line in lines if wanted.get(line["zoho"], line["taken"])])
            when = zoho.now()
            for line in lines:
                more = wanted.get(line["zoho"], line["taken"]) - line["taken"]
                if more:
                    line["taken"] += more
                    line["reserved"].append([when, more])
            self.save(list_id, lines=[line for line in lines if line["taken"]])
            self.read_stock({"lines": lines})
            return self.get(list_id)

    def rewrite(self, order_id, lines):
        self.sync.client.call("PUT", f"/salesorders/{order_id}", body={
            "customer_id": self.sync.config["customer_id"], "is_inclusive_tax": True, "line_items": lines})
        order = self.order(order_id)
        if {str(line["item_id"]): float(line["quantity"]) for line in order["line_items"]} != {line["item_id"]: line["quantity"] for line in lines}:
            raise problem("Zoho did not take over the new quantities of the Sales Order. Check the order in Zoho, then try again.")
        return order

    def remove(self, list_id):
        """Drops a list that never became usable, with its order if Zoho did receive it."""
        with self.sync.transfer_lock:
            entry = self.need(list_id, "making")
            if self.sales(list_id):
                raise problem("Something was already sold from this list, so it cannot be removed.")
            order = self.find_order(entry)
            if order:
                self.sync.client.call("POST", f"/salesorders/{order['salesorder_id']}/status/void")
            with self.ledger.connect() as db:
                db.execute("DELETE FROM stall_lists WHERE id=?", (list_id,))

    # ---- orders made in Zoho ------------------------------------------------------------------

    def zoho_orders(self):
        """Open orders of the stall customer that are not on a list yet."""
        used = {entry["order_id"] for entry in self.all()}
        found = self.sync.client.call("GET", "/salesorders", {"customer_id": self.sync.config["customer_id"], "filter_by": "Status.Open", "per_page": 50})
        return [{"id": str(order["salesorder_id"]), "number": order.get("salesorder_number"), "date": order.get("date"),
                 "units": order.get("quantity"), "total": zoho.paise(order.get("total"))}
                for order in found.get("salesorders", []) if str(order["salesorder_id"]) not in used and not float(order.get("quantity_invoiced") or 0)]

    def adopt(self, list_id, order_id, name, by):
        """Uses a Sales Order that was made in Zoho as a stall list."""
        with self.sync.transfer_lock:
            if self.get(list_id):
                return self.get(list_id)
            if any(entry["order_id"] == order_id for entry in self.all()):
                raise problem("That order is already a stall list.")
            order = self.order(order_id)
            if str(order.get("customer_id")) != str(self.sync.config["customer_id"]):
                raise problem("That order is for another customer.")
            for item in self.sync.client.items([line["item_id"] for line in order["line_items"]]):
                if not self.sync.save_item(item):
                    raise problem(f"{item['name']} is not a {self.sync.config['item_name_prefix']} product, so this order cannot be a stall list.")
            known = {product["zoho"]: product for product in self.sync.catalog(everything=True)}
            places, lines = set(), []
            for line in order["line_items"]:
                item, quantity = str(line["item_id"]), float(line["quantity"])
                if quantity != int(quantity) or quantity < 1:
                    raise problem(f"{known[item]['name']} has {line['quantity']} units; a stall list needs whole units.")
                if float(line.get("quantity_invoiced") or 0):
                    raise problem("Part of that order is already invoiced.")
                if any(other["zoho"] == item for other in lines):
                    raise problem(f"{known[item]['name']} is on that order twice. Put it on one line in Zoho.")
                places.add(str(line.get("location_id") or order.get("location_id") or self.sync.config["location_id"]))
                lines.append({"zoho": item, "sku": known[item]["sku"], "name": known[item]["name"], "price": known[item]["price"],
                              "taken": int(quantity), "reserved": [[zoho.stamp(0), int(quantity)]]})
            if len(places) != 1:
                raise problem("That order takes stock from more than one location. Make one order for each.")
            self.confirm(order)
            with self.ledger.connect() as db:
                db.execute("""INSERT INTO stall_lists (id, name, location, lines, state, order_id, order_number, own, created, created_by)
                              VALUES (?, ?, ?, ?, 'open', ?, ?, 0, ?, ?)""",
                           (list_id, name, places.pop(), json.dumps(lines), order_id, order.get("salesorder_number"), zoho.now(), by))
            return self.get(list_id)

    # ---- closing -----------------------------------------------------------------------------

    def chain(self, entry):
        """Every day of the same stall: the lists that went on from one another, in order."""
        everything = {other["id"]: other for other in self.all()}
        first, seen = entry, {entry["id"]}
        while first["follows"] in everything and first["follows"] not in seen:
            first = everything[first["follows"]]
            seen.add(first["id"])
        days, current = [first], first
        while True:
            after = next((other for other in everything.values() if other["follows"] == current["id"]), None)
            if not after or after["id"] in {day["id"] for day in days}:
                return days
            days.append(after)
            current = after

    def event(self, entry):
        """A simple stall report over every day of the stall: sales for each day, and which products sold most and least."""
        days, moved, taken = {}, {}, {}
        for part in self.chain(entry):
            sales = self.sales(part["id"])
            for sale in sales:
                day = days.setdefault(self.ledger.day(sale["time"]), {"bills": 0, "units": 0, "amount": 0})
                back = sum(refund["total"] for refund in sale["returns"])
                returned = sum(line["quantity"] for refund in sale["returns"] for line in refund["items"])
                day["bills"] += 1
                day["units"] += sum(line["quantity"] for line in sale["items"]) - returned
                day["amount"] += sale["total"] - back
            for row in self.figures(part, sales):
                taken.setdefault(row["zoho"], row["name"])
                moved[row["zoho"]] = moved.get(row["zoho"], 0) + row["sold"]
        ranked = sorted(({"name": taken[item], "sold": sold} for item, sold in moved.items()), key=lambda row: (-row["sold"], row["name"]))
        best = [row for row in ranked if row["sold"] > 0][:3]
        # A product is never both a best seller and a slow one.
        return {"days": [{"day": day, **figures} for day, figures in sorted(days.items())],
                "best": best, "slow": [row for row in ranked[::-1] if row not in best][:3]}

    def close(self, list_id, counted, by, tomorrow=None, cash=None):
        """Stops selling from the list. The background worker does the rest, so a slow Zoho holds nobody up.

        "tomorrow" is the id and name of a list that goes on with what was counted. It can be sold from at once; its
        Sales Order is made as soon as this list has let go of the stock.
        """
        entry = self.need(list_id, "open")
        if tomorrow:
            # More than expected cannot be kept aside: Zoho does not have it.
            rest = [(line, min(counted.get(line["zoho"], line["left"]), line["left"])) for line in self.figures(entry) if line["taken"]]
            lines = [{**{key: line[key] for key in ("zoho", "sku", "name", "price")}, "taken": units, "reserved": [[None, units]]} for line, units in rest if units]
            if not lines:
                raise problem("Nothing is left for tomorrow. Close the stall, then make a new list.")
            with self.ledger.connect() as db:
                db.execute("""INSERT INTO stall_lists (id, name, location, lines, state, created, created_by, follows)
                              VALUES (?, ?, ?, ?, 'making', ?, ?, ?)""", (*tomorrow, entry["location"], json.dumps(lines), zoho.now(), by, list_id))
        netted = [refund["id"] for sale in self.sales(list_id) for refund in sale["returns"]]
        self.save(list_id, state="closing", closing=zoho.now(), closed_by=by, counted=counted, netted=netted, message=None, attempts=0, next_try=0,
                  cash=cash or {})
        self.sync.wake.set()
        return entry

    def retry(self, list_id):
        self.need(list_id, "closing")
        self.save(list_id, next_try=0, attempts=0)
        for sale in self.sales(list_id):
            if self.sync.statuses([sale["id"]]).get(sale["id"], {}).get("state") in ("error", "retrying"):
                self.sync.record(sale["id"], state="pending", attempts=0, next_try=0, message=None)
        self.sync.client.resume()
        self.sync.wake.set()

    def billed(self, sale, netted):
        """The sale as it is invoiced: without what was returned before the stall closed."""
        returns = [line for refund in sale["returns"] if refund["id"] in netted for line in refund["items"]]
        items = []
        for line in sale["items"]:
            back = [entry for entry in returns if entry["sku"] == line["sku"]]
            quantity = line["quantity"] - sum(entry["quantity"] for entry in back)
            if quantity:
                items.append({**line, "quantity": quantity, "net": line["net"] - sum(entry["amount"] for entry in back)})
        return {**sale, "items": items, "total": sum(line["net"] for line in items)}

    def work(self):
        """One round of closing. Every step looks first at what is already done, so it can stop and start anywhere."""
        for entry in self.all("closing"):
            if self.sync.stop.is_set() or entry["next_try"] > time.time():
                continue
            try:
                self.finish(entry)
            except zoho.ZohoPausedError:
                return
            except zoho.ZohoLimitError as error:
                self.save(entry["id"], message=str(error), next_try=error.until)
            except zoho.ZohoError as error:
                attempts = entry["attempts"] + 1
                self.save(entry["id"], message=str(error), attempts=attempts,
                          next_try=time.time() + min(60 * 2 ** min(attempts, 10), zoho.RETRY_LIMIT) if error.retry else float("inf"))
                if error.unreachable:
                    self.sync.outage = True
                    return
            except (KeyError, ValueError, TypeError) as error:
                self.save(entry["id"], message=f"Unexpected Zoho reply ({error}).", next_try=float("inf"))
        for entry in self.all("making"):
            before = entry["follows"] and self.get(entry["follows"])
            # Until yesterday's order is cut down, Zoho would count the same stock twice.
            if not before or not before["released"] or entry["next_try"] > time.time() or self.sync.stop.is_set():
                continue
            try:
                with self.sync.transfer_lock:
                    self.make(entry["id"])
            except zoho.ZohoPausedError:
                return
            except zoho.ZohoError as error:
                attempts = entry["attempts"] + 1
                self.save(entry["id"], attempts=attempts, next_try=(
                    time.time() + min(60 * 2 ** min(attempts, 10), zoho.RETRY_LIMIT) if error.retry else float("inf")))
                if error.unreachable:
                    self.sync.outage = True
                    return

    def finish(self, entry):
        bills = [self.billed(sale, entry["netted"]) for sale in self.sales(entry["id"])]
        links = self.release(entry, bills)
        per_day = self.ledger.invoice_per() == "day"
        grouped = self.grouped()
        together = {}
        for bill in bills:
            state = self.sync.record(bill["id"])["state"]
            if state in DONE or bill["id"] in grouped:
                continue
            if not bill["items"]:
                self.sync.record(bill["id"], state="skipped", message="Returned before the stall closed.", posted=zoho.now())
            elif per_day or bill["total"] < SMALL_BILL and not bill.get("customer"):
                together.setdefault(self.ledger.day(bill["time"]), []).append(bill["id"])
            elif state != "error" and not self.waits(bill["id"]) and not self.sync.try_sale(bill, links):
                return
        for day, sales in together.items():
            self.new_group(self.reference(entry), day, sales, entry["netted"], entry["id"])
        for group in self.groups("g.done=0 AND g.list_id=?", entry["id"]):
            self.send_group(group, links, entry["name"])
        states = self.sync.statuses([bill["id"] for bill in bills])
        if all(states.get(bill["id"], {}).get("state") in DONE for bill in bills):
            self.save(entry["id"], state="closed", closed=zoho.now(), message=None)
            self.read_stock(entry)

    def waits(self, sale_id):
        with self.ledger.connect() as db:
            return db.execute("SELECT next_try FROM zoho_sales WHERE sale_id=?", (sale_id,)).fetchone()[0] > time.time()

    def release(self, entry, bills):
        """Cuts the order down to what was sold, which frees the rest. Returns the order line of each product."""
        sold = {}
        for bill in bills:
            for line in bill["items"]:
                sold[line["zoho"]] = sold.get(line["zoho"], 0) + line["quantity"]
        order = self.order(entry["order_id"])
        if not entry["released"]:
            if not sold:
                if order.get("status") != "void":
                    self.sync.client.call("POST", f"/salesorders/{entry['order_id']}/status/void")
            else:
                placed = {str(line["item_id"]): line for line in order["line_items"]}
                prices = {line["zoho"]: line["price"] for bill in bills for line in bill["items"]}
                order = self.rewrite(entry["order_id"], [
                    {**self.order_line(item, quantity, prices[item], entry["location"], placed.get(item, {}).get("line_item_id")),
                     **({"rate": placed[item]["rate"]} if item in placed else {})} for item, quantity in sold.items()])
            self.save(entry["id"], released=1)
        return {str(line["item_id"]): str(line["line_item_id"]) for line in order["line_items"]} if sold else {}

    # ---- one invoice for several bills ---------------------------------------------------------

    def grouped(self):
        with self.ledger.connect() as db:
            return {row[0] for row in db.execute("SELECT sale_id FROM group_sales")}

    def groups(self, where="1", *values):
        """The shared invoices. Which bills are on one is fixed when it is made, so a second try sends the same invoice."""
        columns = ("reference", "day", "list_id", "netted", "invoice_id", "payments", "attempts")
        with self.ledger.connect() as db:
            rows = db.execute(f"SELECT {', '.join('g.' + column for column in columns)} FROM group_invoices g WHERE {where} ORDER BY g.day", values).fetchall()
            found = [dict(zip(columns, row)) for row in rows]
            for group in found:
                group["netted"], group["payments"] = json.loads(group["netted"]), json.loads(group["payments"])
                group["sales"] = []
                for payload, in db.execute("SELECT s.payload FROM group_sales g JOIN sales s ON s.id = g.sale_id WHERE g.reference=? ORDER BY g.rowid", (group["reference"],)):
                    sale = json.loads(payload)
                    sale["returns"] = self.ledger.refunds(db, sale["id"])
                    group["sales"].append(sale)
        return found

    def new_group(self, name, day, sale_ids, netted, list_id=None):
        base = f"{name}-{day.replace('-', '')}"
        with self.ledger.connect() as db:
            # Bills that arrive after the day's invoice was made get one of their own.
            used = {row[0] for row in db.execute("SELECT reference FROM group_invoices")}
            reference = next(name for name in (base, *(f"{base}-{n}" for n in range(2, 10_000))) if name not in used)
            db.execute("INSERT INTO group_invoices (reference, day, list_id, netted) VALUES (?, ?, ?, ?)", (reference, day, list_id, json.dumps(netted)))
            db.executemany("INSERT INTO group_sales VALUES (?, ?)", [(sale_id, reference) for sale_id in sale_ids])

    def save_group(self, reference, **fields):
        with self.ledger.connect() as db:
            db.execute(f"UPDATE group_invoices SET {', '.join(key + '=?' for key in fields)} WHERE reference=?", (*fields.values(), reference))

    def send_group(self, group, links, place):
        """Creates, sends and pays one invoice for all bills of the group, with a payment for each way they were paid."""
        reference, day = group["reference"], group["day"]
        bills = [self.billed(sale, group["netted"]) for sale in group["sales"]]
        lines, paid = {}, {}
        for bill in bills:
            for method, amount in zoho.paid_by(bill, bill["total"]).items():
                paid[method] = paid.get(method, 0) + amount
            for line in bill["items"]:
                row = lines.setdefault((line.get("zoho") or line["sku"], line["price"], line.get("location")), {**line, "quantity": 0, "net": 0})
                row["quantity"] += line["quantity"]
                row["net"] += line["net"]
        notes = f"Stall sales on {day}: {place}. {len(bills)} bill{'s' if len(bills) > 1 else ''}. " + ", ".join(
            f"{method} ₹{amount / 100:.2f}" for method, amount in paid.items()) + "."
        invoice = self.sync.make_invoice(reference, day, list(lines.values()), links, notes, group["invoice_id"])
        invoice_id = str(invoice["invoice_id"])
        self.save_group(reference, invoice_id=invoice_id)
        balance = zoho.paise(invoice.get("balance"))
        for method, amount in paid.items():
            amount = min(amount, balance)
            if amount > 0 and method not in group["payments"]:
                group["payments"][method] = self.sync.pay_invoice(invoice_id, method, amount, day, f"{reference}-{method}")
                self.save_group(reference, payments=json.dumps(group["payments"]))
                balance -= amount
        total, collected = zoho.paise(invoice.get("total")), sum(paid.values())
        for index, bill in enumerate(bills):
            wrong = total != collected and not index  # shown once, on the first bill
            self.sync.record(bill["id"], state="review" if wrong else "paid", invoice_id=invoice_id, invoice_number=invoice.get("invoice_number"),
                             invoice_total=total, posted=zoho.now(), attempts=0, message=(
                                 f"The invoice for {len(bills)} bills is ₹{total / 100:.2f} in Zoho, but ₹{collected / 100:.2f} was collected. "
                                 "Check the invoice in Zoho, then mark it as checked.") if wrong else None)
        self.save_group(reference, done=1)

    # ---- sales made without a stall list ------------------------------------------------------

    def held(self):
        """Sales without a list that wait for the end of their day. Office sales never do."""
        if self.ledger.invoice_per() != "day":
            return []
        return [sale for sale in self.sync.queue(unsent=True) if not sale.get("office")]

    def end_day(self):
        """Invoices today's sales now instead of after midnight."""
        with self.ledger.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('day_ended', ?)", (datetime.now(timezone.utc).isoformat(timespec="milliseconds"),))
        self.sync.wake.set()

    def work_days(self):
        with self.ledger.connect() as db:
            ended = (db.execute("SELECT value FROM meta WHERE key='day_ended'").fetchone() or ("",))[0]
        today = datetime.now(zoho.INDIA).date().isoformat()
        together, netted = {}, {}
        for sale in self.held():
            day = self.ledger.day(sale["time"])
            if day >= today and not (ended and datetime.fromisoformat(sale["time"]) <= datetime.fromisoformat(ended)):
                continue
            with self.ledger.connect() as db:
                sale["returns"] = self.ledger.refunds(db, sale["id"])
            returned = [refund["id"] for refund in sale["returns"]]
            if self.billed(sale, returned)["items"]:
                together.setdefault(day, []).append(sale["id"])
                netted.setdefault(day, []).extend(returned)
            else:
                self.sync.record(sale["id"], state="skipped", message="Returned before it was invoiced.", posted=zoho.now())
                # Its refunds are settled too: keep them with the day so they are not listed for entering by hand.
                with self.ledger.connect() as db:
                    db.execute("CREATE TABLE IF NOT EXISTS zoho_refunds_entered (refund_id TEXT PRIMARY KEY)")
                    db.executemany("INSERT OR IGNORE INTO zoho_refunds_entered VALUES (?)", [(refund,) for refund in returned])
        for day, sales in together.items():
            self.new_group("TSLC-DAY", day, sales, netted[day])
        for group in self.groups("g.done=0 AND g.list_id IS NULL AND g.next_try<=?", time.time()):
            if self.sync.stop.is_set():
                return
            first = group["sales"][0]["id"]
            attempts = group["attempts"] + 1
            try:
                self.send_group(group, {}, "without a stall list")
            except zoho.ZohoPausedError:
                return
            except zoho.ZohoLimitError as error:
                self.save_group(group["reference"], next_try=error.until)
                self.sync.record(first, state="retrying", message=str(error), next_try=error.until)
            except (zoho.ZohoError, KeyError, ValueError, TypeError) as error:
                known = isinstance(error, zoho.ZohoError)
                again = known and error.retry
                when = time.time() + min(60 * 2 ** min(attempts, 10), zoho.RETRY_LIMIT) if again else float("inf")
                self.save_group(group["reference"], next_try=when, attempts=attempts)
                self.sync.record(first, state="retrying" if again else "error", attempts=attempts, next_try=when, message=(
                    f"Invoice for {len(group['sales'])} bills of {group['day']}: {error if known else f'Unexpected Zoho reply ({error}).'}"))
                if known and error.unreachable:
                    self.sync.outage = True
                    return

    def group_of(self, sale_id):
        with self.ledger.connect() as db:
            row = db.execute("SELECT g.reference, g.done FROM group_sales s JOIN group_invoices g ON g.reference = s.reference WHERE s.sale_id=?", (sale_id,)).fetchone()
        return row or (None, None)

    def drop_groups(self):
        """After a change of organisation, what was not invoiced has to be entered by hand."""
        with self.ledger.connect() as db:
            db.execute("DELETE FROM group_sales WHERE reference IN (SELECT reference FROM group_invoices WHERE done=0)")
            db.execute("UPDATE group_invoices SET done=1")
