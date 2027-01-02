"""What each plan of StallMate opens. Our own shop has no plan, and everything is open there.

For one shop on its own server, POS_PLAN names the plan. With many shops on one server (shops.py), the admin page does.
The website's plan list must say the same as this table."""
import os

PLANS = {
    "starter": {"name": "Starter", "price": 299, "cashiers": 2, "open": ()},
    "growth": {"name": "Growth", "price": 599, "cashiers": 5, "open": ("items-sold", "threadline", "ask")},
    "business": {"name": "Business", "price": 999, "cashiers": 15, "open": ("items-sold", "threadline", "ask", "zoho")},
    "custom": {"name": "Custom", "cashiers": None, "open": ("items-sold", "threadline", "ask", "zoho")},
}
NAMES = {"items-sold": "Items sold by cashier", "threadline": "The Threadline connection", "ask": "Full Ask, which answers from your records and sets things up",
         "zoho": "The Zoho Books connection"}


def price(row):
    """What a shop pays a month, in paise and before GST. Custom has its own."""
    plan = PLANS.get(row["plan"]) or {}
    return plan["price"] * 100 if "price" in plan else row["price"]


def current():
    key = os.environ.get("POS_PLAN", "").strip().lower()
    if not key:
        return None
    if key not in PLANS:
        raise SystemExit("POS_PLAN must be starter, growth, business or custom.")
    return PLANS[key]


def with_extras(plan, extras):
    """The plan of one shop, with the parts that were opened (add-ons) or blocked for it alone: {part: {"on", "price"}}."""
    extras = {part: x for part, x in (extras or {}).items() if part in NAMES}
    if not extras:
        return plan
    plan = plan or {"name": "Free days", "cashiers": None, "open": tuple(NAMES)}
    off = tuple(part for part, x in extras.items() if not x["on"])
    opened = tuple(part for part in NAMES if part not in off and (part in plan["open"] or part in extras))
    return {**plan, "open": opened, "off": off, "addons": [{"name": NAMES[part], "price": x["price"]} for part, x in extras.items() if x["on"] and part not in plan["open"]]}


def features(key, extras):
    """For the admin page: every part, whether the plan has it, and what was set for this shop alone."""
    return [{"id": part, "name": NAMES[part], "from": first(part), "inPlan": not key or part in PLANS[key]["open"], "own": (extras or {}).get(part)} for part in NAMES]


def first(part):
    return next(p["name"] for p in PLANS.values() if part in p["open"])


def missing(plan, part):
    """Why this part is closed, or nothing when it is open."""
    if plan is None or part in plan["open"]:
        return None
    if part in plan.get("off", ()):
        return f"{NAMES[part]}: this is switched off for this shop. To have it, write to support@zoftiq.com."
    return f"{NAMES[part]} is part of the {first(part)} plan. This shop has the {plan['name']} plan."


def describe(plan):
    """For the screens: the plan's name and the parts it does not have, each with the plan that does."""
    if plan is None:
        return {}
    closed = {part: first(part) for part in NAMES if part not in plan["open"]}
    return {"plan": {"name": plan["name"], "cashiers": plan["cashiers"], "closed": closed, "off": list(plan.get("off", ())), "addons": plan.get("addons", [])}}
