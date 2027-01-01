"""Our team's one sign-in (admin.zoftiq.com). It says who a person is and what they may do.

Nothing is kept here but the grant in the person's cookie."""
import http.client
import json
import os
import threading
import time
from urllib.request import HTTPRedirectHandler, Request, build_opener

HUB = os.environ.get("HUB", "https://admin.zoftiq.com")
EVERYTHING = ("approve", "money", "support", "contacts", "tech")
seen, lock = {}, threading.Lock()


class Stay(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def ask(what, **body):
    request = Request(f"{HUB}/apps/{what}", json.dumps({"app": "stallmate", **body}).encode(), {"Content-Type": "application/json"})
    try:
        with build_opener(Stay).open(request, timeout=8) as answer:
            person = json.loads(answer.read(20_000))
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return person if isinstance(person, dict) and isinstance(person.get("parts"), list) else None


def redeem(one_time):
    """Change the one-time pass for the person and their grant, or None."""
    return ask("redeem", **{"pass": one_time[:100]})


def who(grant):
    """Who a grant belongs to. Asked again after a minute, so a change or a sign-out counts here by then."""
    now = time.monotonic()
    with lock:
        known = seen.get(grant)
    if known and known[0] > now - 60:
        return known[1]
    person = ask("who", grant=grant)
    with lock:
        if len(seen) > 500:
            seen.clear()
        if person:
            seen[grant] = (now, person)
        else:
            seen.pop(grant, None)
    return person
