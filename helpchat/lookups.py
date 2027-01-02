"""What a person's own AI may look up, when the admin has allowed it. Read-only, and never more than the person could open:
each look-up asks StallMate's own addresses with that person's own sign-in, so the same checks decide.

Only the fields named here are handed over: products, prices, stock, sales totals, cashiers' names and stall names. Never customers'
names, phone numbers or emails, receipts one by one, passwords or connections. Totals are added up here, not by the AI.
What is sent is also written in pages/terms.html and index.html (#chat-settings): change all three together."""
from datetime import date, datetime, timedelta, timezone

from .changes import find_product, rupees

INDIA = timezone(timedelta(hours=5, minutes=30))
LONGEST = 92  # days of sales in one look-up
LOW = 3       # the stock page shows fewer than this in red


def today():
    return datetime.now(INDIA).date()


def day_name(day):
    return f"{day.day} {day:%b %Y}"


def dates(args):
    """From and to. Without them, today."""
    def one(key):
        try:
            return date.fromisoformat(str(args.get(key) or "")[:10])
        except ValueError:
            return None
    first, last = one("from"), one("to")
    first, last = first or last or today(), last or (today() if first and first <= today() else first) or today()
    first, last = min(first, last), max(first, last)
    return first, last, day_name(first) if first == last else f"{day_name(first)} to {day_name(last)}"


def rows_text(rows, most):
    """One line a row, as many as fit. What matters most comes first."""
    kept, used = [], 0
    for row in rows:
        if used + len(row) > most:
            kept.append(f"… and {len(rows) - len(kept)} more, not shown.")
            break
        kept.append(row)
        used += len(row) + 1
    return "\n".join(kept)


def quiet(text, most=80):
    """Names come from people. They stay on one line and short."""
    return " ".join(str(text or "").split())[:most]


def is_person(name, asked):
    return not asked or str(asked).strip().lower() in name.lower()


def sales_totals(args, me):
    """The same sums as the Admin dashboard: net is after returns, and a return counts on its own day."""
    first, last, label = dates(args)
    if (last - first).days >= LONGEST:
        return f"At most {LONGEST} days at a time. Ask for a shorter time, or use items_sold."
    total = {"count": 0, "gross": 0, "refunds": 0, "Cash": 0, "UPI": 0, "Card": 0, "check": 0}
    people, days = {}, []
    india = lambda time: datetime.fromisoformat(time).astimezone(INDIA).date()
    for number in range((last - first).days + 1):
        day = first + timedelta(number)
        if day > today():
            break
        status, sales = me["get"](f"sales?day={day.isoformat()}")
        if status != 200:
            return "This login may not see that. Tell the person to ask their admin."
        net = count = 0
        for sale in sales:
            name = quiet((sale.get("cashier") or {}).get("name") or sale.get("cashierName") or "Unassigned", 40)
            if not is_person(name, args.get("cashier")):
                continue
            own = people.setdefault(name, {"count": 0, "net": 0})
            if india(sale["time"]) == day:
                count += 1
                own["count"] += 1
                total["gross"] += sale["total"]
                total["check"] += bool(sale.get("flags"))
                amount = sale["total"]
            else:
                amount = 0
            returned = sum(refund["total"] for refund in sale["returns"] if india(refund["time"]) == day)
            total["refunds"] += returned
            total[sale["payment"]] += amount - returned
            own["net"] += amount - returned
            net += amount - returned
        total["count"] += count
        days.append((day, count, net))
    lines = [f"{label}{' (so far)' if last >= today() else ''}: {total['count']} sales, {rupees(total['gross'])} sold, {rupees(total['refunds'])} returned, net {rupees(total['gross'] - total['refunds'])}.",
             f"Net by payment: Cash {rupees(total['Cash'])}, UPI {rupees(total['UPI'])}, Card {rupees(total['Card'])}."]
    if total["check"]:
        lines.append(f"{total['check']} of these sales have a Check note.")
    if people:
        lines.append("By cashier: " + "; ".join(f"{name}: {x['count']} sales, net {rupees(x['net'])}" for name, x in sorted(people.items(), key=lambda p: -p[1]["net"])[:20]))
    if 1 < len(days) <= 31:
        lines += [f"{day_name(day)}: {count} sales, net {rupees(net)}" for day, count, net in days if count or net]
    return rows_text(lines, me["most"]), {"label": f"Admin dashboard, {label}", "page": {"label": "Open Admin dashboard", "view": "sales"}}


def items_sold(args, me):
    first, last, label = dates(args)
    if (last - first).days > 366:
        return "At most one year at a time."
    status, rows = me["get"](f"items-sold?from={first.isoformat()}&to={last.isoformat()}")
    if status != 200:
        return "This part is not in the shop's plan, or this login may not see it."
    sums = {}
    for row in rows:
        if is_person(row["cashierName"], args.get("cashier")):
            own = sums.setdefault(row["sku"], {"name": row["name"], "sku": row["sku"], "sold": 0, "returned": 0, "amount": 0})
            for key in ("sold", "returned", "amount"):
                own[key] += row[key]
    found = find_product(list(sums.values()), args["product"]) if args.get("product") else list(sums.values())
    if not found:
        return f"Nothing sold that fits, {label}.", {"label": f"Items sold, {label}", "page": {"label": "Open Items sold by cashier", "view": "items-report"}}
    found.sort(key=lambda x: (-(x["sold"] - x["returned"]), -x["amount"]))
    head = f"{label}: {sum(x['sold'] for x in found)} units sold, {sum(x['returned'] for x in found)} returned, net {rupees(sum(x['amount'] for x in found))}. Most units first:"
    return (rows_text([head, *(f"{quiet(x['name'])}: {x['sold']} sold, {x['returned']} returned, net {rupees(x['amount'])}" for x in found)], me["most"]),
            {"label": f"Items sold, {label}", "page": {"label": "Open Items sold by cashier", "view": "items-report"}})


def stock(args, me):
    status, data = me["get"]("catalog")
    if status != 200:
        return "The stock could not be read just now."
    if data["source"] == "manual":
        return "The products are only on the device where they were typed in, so they cannot be looked up here."
    products = data["products"] if data["source"] == "shared" else data.get("everything") or []
    source = {"label": "Stall stock", "page": {"label": "Open Stall stock", "view": "inventory"}}
    found = find_product(products, args["product"]) if args.get("product") else products
    if args.get("fewer_than") is not None:
        try:
            found = [p for p in found if p["stock"] < float(args["fewer_than"])]
        except (TypeError, ValueError):
            return "fewer_than takes a number."
    found = sorted(found, key=lambda p: (p["stock"], p["name"]))
    if not found:
        return f"No product fits. There are {len(products)} products.", source
    head = f"{len(found)} of {len(products)} products, fewest first" + (", stock at the stall location in Zoho" if data["source"] == "zoho" else "") + ":"
    return rows_text([head, *(f"{quiet(p['name'])}: {p['stock']} left, {rupees(p['price'])}" for p in found)], me["most"]), source


def stall_lists(_, me):
    status, data = me["get"]("stalls")
    if status != 200:
        return "The stall lists could not be read just now."
    lines = []
    for entry in [x for x in data["lists"] if x["state"] != "closed"] + [x for x in data["lists"] if x["state"] == "closed"][:5]:
        add = lambda key: sum(row[key] for row in entry["lines"])
        money = f", net {rupees(entry['amount'])}" if "amount" in entry else ""
        lines.append(f"{quiet(entry['name'], 60)} ({entry['state']}): taken {add('taken')}, sold {add('sold')}, left {add('left')}, {entry['bills']} bills{money}")
    return rows_text(lines, me["most"]) or "No stall lists yet.", {"label": "Stall lists", "page": {"label": "Open Stall lists", "view": "stall-lists"}}


def zoho_state(_, me):
    status, data = me["get"]("zoho")
    if status != 200 or not data.get("connected"):
        return "Zoho is not connected, or this login may not see it."
    return (f"Sync is {'paused' if data['paused'] else 'on'}. Sent to Zoho: {data['posted']} sales. Waiting: {data['waiting']}. Need attention: {data['attention']}. "
            f"Kept for the end of the day: {data['held']}. Refunds to enter in Zoho by hand: {len(data['refunds'])}.",
            {"label": "Zoho sync", "page": {"label": "Open Zoho sync", "view": "zoho-sync"}})


DATES = {"from": {"type": "string", "description": "YYYY-MM-DD; leave out for today"}, "to": {"type": "string", "description": "YYYY-MM-DD; leave out for today"}}
TEXT = lambda what: {"type": "string", "description": what}
LOOKS = [
    ("sales_totals", "How much was sold on a day or between two days (at most 92): number of sales, returns, net, cash, UPI, card, by cashier and by day.",
     {**DATES, "cashier": TEXT("only this cashier")}, lambda me: me["admin"], sales_totals),
    ("items_sold", "Which products were sold between two days, with units and money. For best sellers, or how many of one product.",
     {**DATES, "product": TEXT("only this product"), "cashier": TEXT("only this cashier")}, lambda me: me["admin"] and me["items"], items_sold),
    ("stock", f"Products with what is left and the price, fewest first. For low stock use fewer_than {LOW}, as the stock page does, or the number the person says.",
     {"product": TEXT("only products with these words"), "fewer_than": {"type": "number"}}, lambda me: True, stock),
    ("stall_lists", "The open stalls and the last closed ones: units taken, sold and left, and bills.", {}, lambda me: me["zoho"], stall_lists),
    ("zoho_state", "Whether sales reach Zoho: how many are sent, wait or need attention.", {}, lambda me: me["admin"] and me["zoho"], zoho_state),
]


def tools(me):
    return [{"name": name, "description": what, "parameters": {"type": "object", "properties": takes, "additionalProperties": False}}
            for name, what, takes, may, _ in LOOKS if may(me)]


def run(name, args, me, used):
    """The text for the AI. `used` gets where it came from, for the buttons under the answer."""
    found = next((work for known, _, _, may, work in LOOKS if known == name and may(me)), None)
    if not found:
        return "There is no such look-up."
    try:
        answer = found(args, me)
    except (KeyError, TypeError, ValueError, AttributeError, OSError):
        return "That could not be read just now."
    if isinstance(answer, str):
        return answer
    used.append(answer[1])
    return answer[0]
