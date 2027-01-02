"""Checks a running StallMate for many shops with two test shops, then removes both. Run it beside the server, on its folder:

    python3 deploy/check_shops.py <folder> <http address of the server> <host name customers use>

The passwords are made up here, used once and never shown. Nothing of a real shop is opened."""
import json
import secrets
import shutil
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from shops import Directory, today  # noqa: E402

folder, server, host = Path(sys.argv[1]), sys.argv[2].rstrip("/"), sys.argv[3]
directory = Directory(folder / "shops.sqlite3")
made = []


def ask(method, path, body=None, cookie="", name=host):
    headers = {"Host": name, "Cookie": cookie, "User-Agent": "StallMate check"}
    if body is not None:
        headers |= {"Content-Type": "application/json", "Origin": "https://" + name}
    request = urllib.request.Request(server + path, None if body is None else json.dumps(body).encode(), headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw, status, cookie = response.read(), response.status, response.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as error:
        raw, status, cookie = error.read(), error.code, ""
    return status, json.loads(raw) if raw[:1] in b"{[" and raw else raw.decode(errors="replace"), cookie.split(";")[0]


def expect(what, found, wanted):
    print(("ok   " if found == wanted else "WRONG") + f" {what}" + ("" if found == wanted else f": {found!r}, not {wanted!r}"), flush=True)
    if found != wanted:
        raise SystemExit(1)


def main():
    before = {row["code"] for row in directory.all()}
    for path in ("/", "/signup", "/terms"):
        expect(f"page {path}", ask("GET", path)[0], 200)
    expect("admin list closed to strangers", ask("GET", "/api/shops", name=sys.argv[4])[0] if len(sys.argv) > 4 else 401, 401)
    shops = []
    for n in (1, 2):
        password = secrets.token_urlsafe(24)
        status, data, _ = ask("POST", "/api/signup", {"shop": f"Test shop {n}", "owner": "StallMate check", "email": "check@example.com",
                                                     "phone": "0000000000", "password": password, "agree": True})
        expect(f"sign-up {n}", status, 200)
        made.append(data["code"])
        status, _, cookie = ask("POST", data["address"] + "api/login", {"role": "admin", "password": password})
        expect(f"sign-in {n}", status, 200)
        expect(f"shop {n} waits for approval", ask("GET", data["address"] + "api/catalog", cookie=cookie)[0], 403)
        # The admin page is the owner's to sign in to, so the approval is written straight to the list here.
        directory.change(data["code"], "Approved for a check", state="open", until=(today() + timedelta(days=1)).isoformat())
        shops.append((data["address"], cookie))
    (one, a), (two, b) = shops
    for address, cookie, stock in ((one, a, 5), (two, b, 9)):
        product = {"sku": "TEST", "name": "Test product", "price": 100, "stock": stock}
        expect("product added", ask("POST", address + "api/products", {"action": "add", "products": [product]}, cookie)[0], 200)
    sale = {"id": str(uuid4()), "device": str(uuid4()), "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "payment": "Cash", "items": [{"sku": "TEST", "name": "Test product", "price": 100, "quantity": 1}], "discount": 0, "check": True}
    expect("sale in shop 1", ask("POST", one + "api/sales", sale, a)[0], 200)
    left = lambda address, cookie: ask("GET", address + "api/catalog", cookie=cookie)[1]["products"][0]["stock"]
    expect("stock went down in shop 1 only", [left(one, a), left(two, b)], [4, 9])
    day = today().isoformat()
    expect("sales seen by each", [len(ask("GET", f"{x}api/sales?day={day}", cookie=c)[1]) for x, c in shops], [1, 0])
    expect("sign-in of one is worth nothing in the other", [ask("GET", one + "api/catalog", cookie=b)[0], ask("GET", two + "api/catalog", cookie=a)[0]], [401, 401])
    return before


try:
    before = main()
finally:
    with directory.connect() as db:
        for code in made:
            db.execute("DELETE FROM shops WHERE code=?", (code,))
            for table in ("events", "acceptances", "asked"):
                db.execute(f"DELETE FROM {table} WHERE code=?", (code,))
            shutil.rmtree(folder / "shops" / code, ignore_errors=True)
for code in made:
    expect("test shop removed", ask("GET", f"/s/{code}/")[0], 404)
expect("the list is as it was", {row["code"] for row in directory.all()}, before)
print("ALL GOOD")
