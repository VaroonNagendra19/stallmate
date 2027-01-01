"""Setting things up from the help chat.

The AI only names the change. This file finds the shop's own setting or product and makes a card: what it is now, what it will be,
and who it affects. Nothing is saved until the person presses Save. Saving calls the same address as the page, with the person's own
sign-in, so the page's checks and rights apply. The card goes to the person, not to the AI.

Not here on purpose: deleting, paying, plans, passwords and logins, returns, closing a stall, and anything sent to customers."""
import re
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from .settings import SETTINGS, line

NO = "Only the admin can change this. Ask your admin."
STOCK_PAGE = {"label": "Open Stall stock", "view": "inventory"}
# Each function gets `me`: admin, zoho, local (products typed into this device only) and get(path), which reads as this person.
# It gives one of: {"card", "plan"}; {"question", "choices"} when more than one fits; {"say", "page"}, said to the person as it is;
# or {"wrong"}, told to the AI so that it can put its request right. "wrong" never holds anything of the shop's.


def mine(me):
    return [s for s in SETTINGS if me["admin"] and (me["zoho"] or not s.get("zoho"))]


def page_of(setting):
    return {"label": f"Open {'Zoho sync' if setting['view'] == 'zoho-sync' else setting['label']}", "view": setting["view"]}


def catalog(me):
    """The shop as its screens see it, or None."""
    status, data = me["get"]("catalog")
    if status != 200:
        return None
    return {**data, "zohoPaused": (data.get("zoho") or {}).get("state") == "paused"}


def read(s, value):
    """What the person meant, in the form the page saves, or None."""
    text = " ".join(str(value).split())
    if s["kind"] == "text":
        return text if 0 < len(text) <= s["most"] else None
    if s["kind"] == "percent":
        found = re.fullmatch(r"(\d{1,3})(?:\.0+)?\s*(?:%|percent)?", text, re.I)
        return int(found[1]) if found and int(found[1]) <= 100 else 100 if re.fullmatch(r"no limit|none|unlimited", text, re.I) else None
    if s["kind"] == "yesno":
        word = text.lower()
        return True if word in ("yes", "on", "true", "pause", "paused") else False if word in ("no", "off", "false", "resume", "start") else None
    return next((key for key, name in s["choices"].items() if text.lower() in (key, name.lower())), None)


def show(s, value):
    if value in (None, ""):
        return "not set"
    if s["kind"] == "percent":
        return "No limit" if value == 100 else "No discount" if value == 0 else f"Up to {value}%"
    return ("Yes" if value else "No") if s["kind"] == "yesno" else s.get("choices", {}).get(value, str(value))


def save_step(s, value):
    address, name = s["save"]
    return [address, {name: s["as"][value] if "as" in s else value}]


def change_settings(args, me):
    asked = [x for x in args.get("changes") or [] if isinstance(x, dict)][:len(SETTINGS)] if isinstance(args.get("changes"), list) else []
    if not asked:
        return {"wrong": "Give at least one change: a setting id and its value."}
    if not me["admin"]:
        return {"say": NO}
    known, can = {s["id"]: s for s in SETTINGS}, [s["id"] for s in mine(me)]
    for x in asked:
        if x.get("setting") not in known:
            return {"wrong": "There is no such setting. There are: " + ", ".join(can) + ". For anything else use search_help."}
        if x["setting"] not in can:
            return {"say": f"{known[x['setting']]['label']} is only there when Zoho Books is connected.", "page": {"label": "Open Zoho Books", "view": "zoho-connect"}}
    now = catalog(me)
    if now is None:
        return {"say": "The settings could not be read just now. Try again in a moment."}
    rows, notes, steps, undo, seen, blank = [], [], [], [], {}, False
    for x in {x["setting"]: x for x in asked}.values():
        s = known[x["setting"]]
        value, old = read(s, x.get("value")), now.get(s["key"])
        if value is None:
            return {"wrong": f"That value does not fit. {line(s)}. If the person did not say it, ask."}
        if value == old:
            continue
        rows.append({"label": s["label"], "now": show(s, old), "next": show(s, value)})
        notes.append(s["effect"])
        steps.append(save_step(s, value))
        blank = blank or old in (None, "")
        undo.append(None if blank else save_step(s, old))
        seen[s["key"]] = old
    first = known[asked[0]["setting"]]
    if not rows:
        return {"say": f"{first['label']}: {show(first, now.get(first['key']))}. It is already set that way, so there is nothing to change.", "page": page_of(first)}
    return {"card": {"title": first["label"] if len(rows) == 1 else "Your settings", "rows": rows, "notes": notes, "page": page_of(first)},
            "plan": {"steps": steps, "undo": [] if blank else undo[::-1], "seen": {"keys": seen}}}


def show_settings(args, me):
    """How something is set now. It goes straight to the person; the AI is not told."""
    wanted = [s for s in mine(me) if s["id"] in (args.get("settings") or [])] if isinstance(args.get("settings"), list) else []
    if not wanted:
        return {"say": NO} if not me["admin"] else {"wrong": "Use the ids: " + ", ".join(s["id"] for s in mine(me)) + "."}
    now = catalog(me)
    if now is None:
        return {"say": "The settings could not be read just now. Try again in a moment."}
    return {"say": "\n".join(f"{s['label']}: {show(s, now.get(s['key']))}" for s in wanted), "page": page_of(wanted[0])}


def rupees(paise):
    whole, part = divmod(abs(paise), 100)
    text = str(whole)
    if len(text) > 3:  # 12,34,567
        head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", text[:-3])
        text = f"{head},{text[-3:]}"
    return f"{'−' if paise < 0 else ''}₹{text}" + (f".{part:02}" if part else "")


def paise(value):
    try:
        amount = Decimal(re.sub(r"(?i)[₹,\s]|rs\.?|rupees?|/-", "", str(value))) * 100
        return int(amount) if amount == amount.to_integral_value() and 0 <= amount <= 999_999_999 else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


def plain(text):
    return " ".join(re.split(r"[^\w]+", str(text).lower())).strip()


def find_product(products, words):
    asked = plain(words)
    if not asked:
        return []
    exact = [p for p in products if asked in (plain(p["sku"]), plain(p["name"])) or p.get("barcode") == str(words).strip()]
    return exact or [p for p in products if all(any(x.startswith(w) for x in plain(p["name"] + " " + p["sku"]).split()) for w in asked.split())]


def given(args, key):
    return args.get(key) is not None and str(args[key]).strip() != ""


def whole(value):
    text = re.sub(r"[,\s]", "", str(value)).replace("−", "-")
    return int(float(text)) if re.fullmatch(r"[+-]?\d{1,7}(\.0+)?", text) else None


def clean(value, most):
    return " ".join(str(value).split())[:most]


def change_product(args, me):
    if not me["admin"]:
        return {"say": "Only the admin can change products. Ask your admin.", "page": STOCK_PAGE}
    for key, most in (("new_name", 120), ("sku", 80), ("barcode", 80)):
        if given(args, key):
            args = {**args, key: clean(args[key], most)}
    price = paise(args["price"]) if given(args, "price") else None
    if given(args, "price") and price is None:
        return {"wrong": "price takes rupees, such as 120 or 99.50."}
    units = {key: whole(args[key]) for key in ("add_units", "set_stock") if given(args, key)}
    if None in units.values() or units.get("set_stock", 0) < 0:
        return {"wrong": "add_units and set_stock take whole numbers. add_units is minus to take away."}
    now = catalog(me)
    if now is None:
        return {"say": "The products could not be read just now. Try again in a moment."}
    if now["source"] == "zoho":
        return zoho_barcode(args, now, set(units) or price is not None or given(args, "new_name") or args.get("make_new") is True)
    if me["local"] and now["source"] == "manual":
        return {"say": "Your products are only on this device so far. Add or upload one on the Stall stock page first, so that every device shares the whole list. After that it also works here.", "page": STOCK_PAGE}
    products = now.get("products") or []
    if args.get("make_new") is True:
        return add_product(args, price, units, products)
    hit = [p for p in products if p["sku"] == args.get("_sku")] if given(args, "_sku") else find_product(products, args.get("product") or "")
    if not hit:
        return {"say": f"There is no product called “{clean(args.get('product') or '', 80)}” on your list." if given(args, "product") else "Say which product you mean.", "page": STOCK_PAGE}
    if len(hit) > 1:
        return choose(hit, args)
    p, rows, steps, undo, seen = hit[0], [], [], [], {}
    entry = {"sku": p["sku"], "name": p["name"], "barcode": p["barcode"], "price": p["price"], "stock": None}
    fresh = {**entry, **({"name": args["new_name"]} if given(args, "new_name") else {}), **({"barcode": args["barcode"]} if given(args, "barcode") else {}),
             **({"price": price} if price is not None else {})}
    for key, label in (("name", "Name"), ("price", "Price"), ("barcode", "Barcode")):
        if fresh[key] != entry[key]:
            rows.append({"label": label, "now": rupees(entry[key]) if key == "price" else entry[key] or "not set", "next": rupees(fresh[key]) if key == "price" else fresh[key]})
    if rows:
        steps.append(["products", {"action": "import", "products": [fresh]}])
        undo.append(["products", {"action": "import", "products": [entry]}])
        seen = {key: p[key] for key in ("name", "price", "barcode")}
    delta = units["set_stock"] - p["stock"] if "set_stock" in units else units.get("add_units", 0)
    if delta:
        if not 0 <= p["stock"] + delta <= 1_000_000:
            return {"say": f"{p['name']} has {p['stock']} left, so that is not possible.", "page": STOCK_PAGE}
        rows.append({"label": "Stock", "now": f"{p['stock']} left", "next": f"{p['stock'] + delta} left"})
        steps.append(["products", {"action": "move", "id": str(uuid4()), "sku": p["sku"], "delta": delta}])
        undo.insert(0, ["products", {"action": "move", "id": str(uuid4()), "sku": p["sku"], "delta": -delta}])
        seen["stock"] = p["stock"]
    if not rows:
        if not units and not any(given(args, key) for key in ("price", "new_name", "barcode")):
            return {"wrong": "Say what should change: price, new_name, barcode, add_units or set_stock. Ask the person if they did not say."}
        return {"say": f"{p['name']} is already set that way, so there is nothing to change.", "page": STOCK_PAGE}
    return {"card": {"title": p["name"], "rows": rows, "notes": ["On every device. Sales already made stay as they are."], "page": STOCK_PAGE},
            "plan": {"steps": steps, "undo": undo, "seen": {"sku": p["sku"], "fields": seen}}}


def choose(hit, args):
    more = " There are more. If yours is not here, type more of its name." if len(hit) > 8 else ""
    return {"question": "Which product do you mean?" + more,
            "choices": [{"label": f"{p['name']} ({p['sku']})", "tool": "change_product", "args": {**args, "_sku": p["sku"]}} for p in hit[:8]]}


def add_product(args, price, units, products):
    name, sku = args.get("new_name") or clean(args.get("product") or "", 120), args.get("sku") or ""
    missing = [what for what, there in (("its name", name), ("its price", price is not None), ("a SKU (a short code of their own, such as NEEM-100)", sku)) if not there]
    if missing:
        return {"wrong": "A new product needs " + ", ".join(missing) + ". Ask the person for it in one short question. Don't make it up."}
    there = next((p for p in products if p["sku"].lower() == sku.lower()), None)
    if there:
        return {"say": f"The SKU {sku} is already used by {there['name']}. Choose another one.", "page": STOCK_PAGE}
    stock, barcode = units.get("set_stock", units.get("add_units", 0)), args.get("barcode") or ""
    if stock < 0:
        return {"wrong": "The starting stock cannot be below 0."}
    rows = [{"label": label, "now": "-", "next": value} for label, value in
            (("New product", name), ("SKU", sku), ("Price", rupees(price)), ("Stock", f"{stock} units"), *((("Barcode", barcode),) if barcode else ()))]
    return {"card": {"title": "Add a product", "rows": rows, "notes": ["On every device. The SKU cannot be changed later."], "page": STOCK_PAGE},
            "plan": {"steps": [["products", {"action": "add", "products": [{"name": name, "sku": sku, "barcode": barcode, "price": price, "stock": stock}]}]],
                     "undo": [["products", {"action": "remove", "sku": sku}]], "seen": {"sku": sku, "fields": None}}}


def zoho_barcode(args, now, other):
    """With Zoho connected, the barcode is the only thing of a product that is kept here."""
    if other or not given(args, "barcode"):
        return {"say": "Your products, prices and stock come from Zoho Books. Change them there; StallMate then follows.", "page": STOCK_PAGE}
    products = now.get("everything") or []
    hit = [p for p in products if p["sku"] == args.get("_sku")] if given(args, "_sku") else find_product(products, args.get("product") or "")
    if not hit:
        return {"say": "No product from Zoho has that name.", "page": STOCK_PAGE}
    if len(hit) > 1:
        return choose(hit, args)
    p = hit[0]
    if p["barcode"] == args["barcode"]:
        return {"say": f"{p['name']} already has that barcode.", "page": STOCK_PAGE}
    step = lambda code: ["zoho", {"action": "barcode", "itemId": p["zoho"], "barcode": code}]
    return {"card": {"title": p["name"], "rows": [{"label": "Barcode", "now": p["barcode"] or "not set", "next": args["barcode"]}],
                     "notes": ["On every device. Zoho itself is not changed."], "page": STOCK_PAGE},
            "plan": {"steps": [step(args["barcode"])], "undo": [step(p["barcode"])], "seen": {"sku": p["sku"], "fields": {"barcode": p["barcode"]}}}}


MAKE = {"change_settings": change_settings, "show_settings": show_settings, "change_product": change_product}


def prepare(tool, args, me):
    return MAKE[tool](args, me)


def as_seen(now, seen):
    """What is there now, in the same form as what was there when the card was made."""
    if "keys" in seen:
        return {"keys": {key: now.get(key) for key in seen["keys"]}}
    p = next((p for p in (now.get("everything") or now.get("products") or []) if p["sku"].lower() == seen["sku"].lower()), None)
    return {"sku": seen["sku"], "fields": p and {key: p[key] for key in seen["fields"] or ("name", "price", "barcode", "stock")}}


def save(plan, me, post):
    """Saves a card, each step at the page's own address as this person. Gives {"undo": plan or None}, {"stale"} or {"failed", "partly"}."""
    now = catalog(me)
    if now is None:
        return {"failed": "The shop could not be read just now.", "partly": False}
    if as_seen(now, plan["seen"]) != plan["seen"]:
        return {"stale": True}
    for number, (address, body) in enumerate(plan["steps"]):
        status, data = post(address, body)
        if status != 200:
            # undo runs backwards, so its last entries take back the first steps.
            back = plan["undo"][len(plan["undo"]) - number:] if number else []
            took_back = bool(back) and all(post(*step)[0] == 200 for step in back)
            return {"failed": str((data or {}).get("error") or "StallMate could not save it."), "partly": number > 0 and not took_back}
    after = catalog(me)
    if not plan["undo"] or after is None:
        return {"undo": None}
    return {"undo": {"steps": plan["undo"], "undo": [], "seen": as_seen(after, plan["seen"])}}


def tools(me):
    """What this person's AI may ask for. Nothing is offered that their login cannot change."""
    if not me["admin"]:
        return []
    text = lambda what: {"type": "string", "description": what}
    number = lambda what: {"type": "number", "description": what}
    shape = lambda properties, *needed: {"type": "object", "properties": properties, **({"required": list(needed)} if needed else {}), "additionalProperties": False}
    there = "\n".join(line(s) for s in mine(me))
    ids = [s["id"] for s in mine(me)]
    return [
        {"name": "change_settings", "description": "Prepares a change of one or more settings of the shop. Put everything the person asked for in one call. "
         "The person sees a card and presses Save; nothing changes before that. The settings:\n" + there,
         "parameters": shape({"changes": {"type": "array", "items": shape({"setting": {"type": "string", "enum": ids}, "value": text("the new value, as text")}, "setting", "value")}}, "changes")},
        {"name": "show_settings", "description": "Shows the person how settings are set now. For a question or a check, not for a change. You are not told what they are.",
         "parameters": shape({"settings": {"type": "array", "items": {"type": "string", "enum": ids}}}, "settings")},
        {"name": "change_product", "description": "Prepares a change to one product (its price, name, barcode or stock), or a new product. Give only what the person said. "
         "The person sees a card and presses Save. To remove a product, point to the page instead.",
         "parameters": shape({"product": text("which product, in the person's words"), "price": text("new price in rupees"), "new_name": text("a new name, or the name of a new product"),
                              "barcode": text("its barcode"), "add_units": number("units that came in; minus to take away"), "set_stock": number("the stock it should have"),
                              "sku": text("only for a new product: its short code"), "make_new": {"type": "boolean", "description": "true only to add a product that is not on the list"}})},
    ]
