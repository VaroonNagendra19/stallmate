"""Stall lists: the stock taken to one stall, kept in Zoho as a Sales Order.

making  -> the Sales Order is not in Zoho yet (Zoho was busy); nothing can be sold from it
open    -> confirmed in Zoho, which reserves the stock; sales only lower the list in the POS
closing -> selling has stopped; the order is cut down to what was sold, then the sales are invoiced against it
closed  -> every sale is invoiced; stock that was not sold is free again
"""
import json
import time
from datetime import datetime

import zoho

SMALL_BILL = 200_00  # paise: smaller bills of a day share one invoice (CGST section 31(3)(b), rule 46)
DONE = ("paid", "review", "skipped")
COLUMNS = ("id", "name", "location", "lines", "state", "order_id", "order_number", "own", "created", "created_by", "closing", "closed",
           "closed_by", "counted", "netted", "released", "combined", "message", "attempts", "next_try")
JSON_COLUMNS = ("lines", "counted", "netted", "combined")


def problem(message, retry=False):
    return zoho.ZohoError(message, retry=retry)


class StallLists:
    def __init__(self, sync):
        self.sync, self.ledger = sync, sync.ledger
        with self.ledger.connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS stall_lists (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, location TEXT NOT NULL, lines TEXT NOT NULL, state TEXT NOT NULL,
                    order_id TEXT, order_number TEXT, own INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL, created_by TEXT NOT NULL,
                    closing TEXT, closed TEXT, closed_by TEXT, counted TEXT NOT NULL DEFAULT '{}', netted TEXT NOT NULL DEFAULT '[]',
                    released INTEGER NOT NULL DEFAULT 0, combined TEXT NOT NULL DEFAULT '{}', message TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0
                )""")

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
        opened = self.all("open")
        if not opened:
            return []
        known = {product["zoho"]: product for product in self.sync.catalog(everything=True)}
        names = self.sync.saved_location_names()
        return [{"id": entry["id"], "name": entry["name"], "order": entry["order_number"], "location": entry["location"],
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
        """Refunds given before the stall closed: that stock is simply not invoiced, so nothing needs entering in Zoho."""
        refunds = {refund for entry in self.all("closing", "closed") for refund in entry["netted"]}
        for entry in self.all("open"):
            refunds |= {refund["id"] for sale in self.sales(entry["id"]) for refund in sale["returns"]}
        return refunds

    def report(self, entry):
        sales = self.sales(entry["id"])
        states = self.sync.statuses([sale["id"] for sale in sales])
        names = self.sync.saved_location_names()
        money = sum(sale["total"] - sum(refund["total"] for refund in sale["returns"]) for sale in sales)
        return {**{key: entry[key] for key in ("id", "name", "state", "created", "closing", "closed", "message", "counted")},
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

    def change(self, list_id, wanted):
        """Sets how much is taken of each product: more stock fetched during the stall, or some sent back."""
        with self.sync.transfer_lock:
            entry = self.need(list_id, "open")
            current = {line["zoho"]: line["taken"] for line in entry["lines"]}
            out = {row["zoho"]: row["taken"] - row["left"] for row in self.figures(entry)}
            for row in entry["lines"]:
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

    def close(self, list_id, counted, by):
        """Stops selling from the list. The background worker does the rest, so a slow Zoho holds nobody up."""
        entry = self.need(list_id, "open")
        netted = [refund["id"] for sale in self.sales(list_id) for refund in sale["returns"]]
        self.save(list_id, state="closing", closing=zoho.now(), closed_by=by, counted=counted, netted=netted, message=None, attempts=0, next_try=0)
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

    def finish(self, entry):
        bills = [self.billed(sale, entry["netted"]) for sale in self.sales(entry["id"])]
        links = self.release(entry, bills)
        small = {}
        for bill in bills:
            state = self.sync.record(bill["id"])["state"]
            if state in DONE:
                continue
            if not bill["items"]:
                self.sync.record(bill["id"], state="skipped", message="Returned before the stall closed.", posted=zoho.now())
            elif bill["total"] >= SMALL_BILL or bill.get("customer"):
                if state != "error" and not self.waits(bill["id"]) and not self.sync.try_sale(bill, links):
                    return
            else:
                small.setdefault(self.ledger.day(bill["time"]), []).append(bill)
        for day, group in small.items():
            # Bills already on the day's shared invoice must be counted again, or a second try would make a different one.
            whole = [bill for bill in bills if bill["items"] and bill["total"] < SMALL_BILL and not bill.get("customer") and self.ledger.day(bill["time"]) == day]
            self.share_invoice(entry, day, whole, links)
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

    def share_invoice(self, entry, day, bills, links):
        """One invoice for the day's bills under ₹200, with a payment for each way they were paid."""
        reference = f"{self.reference(entry)}-{day.replace('-', '')}"
        lines = {}
        for bill in bills:
            for line in bill["items"]:
                row = lines.setdefault((line["zoho"], line["price"]), {**line, "quantity": 0, "net": 0})
                row["quantity"] += line["quantity"]
                row["net"] += line["net"]
        done = entry["combined"].setdefault(day, {"payments": {}})
        paid = {}
        for bill in bills:
            paid[bill["payment"]] = paid.get(bill["payment"], 0) + bill["total"]
        invoice = self.sync.make_invoice(reference, day, list(lines.values()), links, f"Stall sales under ₹200 on {day}: {entry['name']}. {len(bills)} bills.",
                                         done.get("invoice"))
        done["invoice"] = str(invoice["invoice_id"])
        self.save(entry["id"], combined=entry["combined"])
        for method, amount in paid.items():
            if amount and method not in done["payments"] and zoho.paise(invoice.get("balance")) > 0:
                balance = zoho.paise(invoice["balance"])
                done["payments"][method] = self.sync.pay_invoice(done["invoice"], method, min(amount, balance), day, f"{reference}-{method}")
                invoice["balance"] = zoho.rupees(balance - min(amount, balance))
                self.save(entry["id"], combined=entry["combined"])
        total = zoho.paise(invoice.get("total"))
        same = total == sum(paid.values())
        for bill in bills:
            self.sync.record(bill["id"], state="paid" if same else "review", invoice_id=done["invoice"], invoice_number=invoice.get("invoice_number"),
                             invoice_total=total, posted=zoho.now(), message=None if same else (
                                 f"The shared invoice is ₹{total / 100:.2f}, but ₹{sum(paid.values()) / 100:.2f} was collected. Check it in Zoho, then mark it as checked."))
