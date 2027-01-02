"""What each plan of StallMate opens. Our own shop has no plan, and everything is open there.

For one shop on its own server, POS_PLAN names the plan. With many shops on one server (shops.py), the admin page does.
The website's plan list must say the same as this table."""
import os

PLANS = {
    "starter": {"name": "Starter", "price": 299, "cashiers": 2, "open": ()},
    "growth": {"name": "Growth", "price": 599, "cashiers": 5, "open": ("items-sold", "threadline")},
    "business": {"name": "Business", "price": 999, "cashiers": 15, "open": ("items-sold", "threadline", "zoho")},
    "custom": {"name": "Custom", "cashiers": None, "open": ("items-sold", "threadline", "zoho")},
}
NAMES = {"items-sold": "Items sold by cashier", "threadline": "The Threadline connection", "zoho": "The Zoho Books connection"}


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


def missing(plan, part):
    """Why this part is closed, or nothing when it is open."""
    if plan is None or part in plan["open"]:
        return None
    first = next(p["name"] for p in PLANS.values() if part in p["open"])
    return f"{NAMES[part]} is part of the {first} plan. This shop has the {plan['name']} plan."


def describe(plan):
    """For the screens: the plan's name and the parts it does not have, each with the plan that does."""
    if plan is None:
        return {}
    closed = {part: next(p["name"] for p in PLANS.values() if part in p["open"]) for part in NAMES if part not in plan["open"]}
    return {"plan": {"name": plan["name"], "cashiers": plan["cashiers"], "closed": closed}}
