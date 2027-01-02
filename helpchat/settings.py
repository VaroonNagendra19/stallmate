"""Every setting the help chat can change, once.

The chat's AI reads `label` and `words` from here, so a new setting is known to the chat as soon as it has a line here.
test_helpchat.py fails when a screen gets a field, or the server a way to save, that is neither here nor in LEFT_OUT or NOT_SAVED:
add it in the same commit as the setting itself. Saving always goes through the page's own address, so its checks and rights apply."""

# id: what the AI calls it. key: where its value is in GET ./api/catalog. field: the field on the screen, as form.field.
# save: (address, name) the value is sent to. zoho: only there when Zoho Books is connected.
SETTINGS = [
    {"id": "shop_name", "key": "business", "field": "business-form.business", "save": ("settings", "business"), "label": "Shop name",
     "words": "business company store name title heading top of receipt bill screen", "kind": "text", "most": 60, "view": "business-settings",
     "effect": "On the screens and receipts of every device."},
    {"id": "cashier_discount_limit", "key": "maxDiscount", "field": "discount-form.maxDiscount", "save": ("settings", "maxDiscount"),
     "label": "Cashier discount limit", "words": "largest highest maximum discount percent staff rights offer reduction", "kind": "percent", "view": "discount-settings",
     "effect": "For every cashier, on the whole bill and on each item. Admins have no limit."},
    {"id": "zoho_invoices", "key": "invoicePer", "field": "invoice-form.invoicePer", "save": ("settings", "invoicePer"), "label": "Zoho invoices",
     "words": "invoice per bill each customer one for the day", "kind": "choice", "choices": {"day": "One invoice for the day", "bill": "One invoice for each bill"},
     "zoho": True, "view": "invoice-settings", "effect": "For sales that are not invoiced yet."},
    {"id": "pause_zoho", "key": "zohoPaused", "field": "zoho-sync.pause-zoho", "save": ("zoho", "action"), "label": "Pause Zoho sync",
     "words": "stop hold resume start zoho sync sending", "kind": "yesno", "as": {True: "pause", False: "resume"}, "zoho": True, "view": "zoho-sync",
     "effect": "On every device. While it is paused you can go on selling, and sales wait. When it is on again, they are sent to Zoho."},
]

# The product list is changed with its own tool (changes.py, change_product). These are its fields.
PRODUCT_FIELDS = {"add-product.name", "add-product.sku", "add-product.barcode", "add-product.price", "add-product.stock"}

# Fields and buttons that save something, but not in the chat, each with the reason.
LEFT_OUT = {
    "password-form.currentPassword": "passwords are never in the chat", "password-form.newPassword": "passwords are never in the chat",
    "password-form.confirmPassword": "passwords are never in the chat",
    "add-cashier.name": "a login needs a password", "add-cashier.password": "a login needs a password",
    "chat-settings.chat-key": "a key is never typed in the chat",
    "threadline-form.address": "the address works like a password", "threadline-connect.threadline-off": "ending a connection stays on its page",
    "connect-sign-in.clientId": "sign-in to Zoho", "connect-sign-in.clientSecret": "sign-in to Zoho", "connect-sign-in.code": "sign-in to Zoho",
    "connect-organization.id": "part of connecting Zoho", "connect-location.id": "part of connecting Zoho",
    "connect-customer.search": "part of connecting Zoho", "connect-customer.customer": "part of connecting Zoho", "connect-customer.gst": "part of connecting Zoho",
    "import-products.file": "a file is chosen on the page",
    "chat-form.ownAi": "the admin reads what it means first", "chat-form.records": "the admin reads what is sent first",
}
# Fields that are work at the stall or only choose what is shown: selling, counting, moving stock, looking at a day.
NOT_SAVED = {
    "checkout", "bill", "stall-lists", "stall-form", "stall-orders", "stall-detail", "offline", "inventory", "move-stock", "transfer-form",
    "sales", "items-report", "items-dates",
}
# Every address that saves something. "settings": changed from the list above. Anything else is the reason why the chat does not use it.
SAVES = {
    "/api/settings": "settings", "/api/products": "products", "/api/zoho": "settings",
    "/api/sales": "selling", "/api/refunds": "money goes back to a customer", "/api/passwords": "a password", "/api/cashiers": "a login and its password",
    "/api/transfers": "moves stock in Zoho", "/api/stalls": "makes and closes orders and invoices in Zoho", "/api/threadline": "works like a password",
    "/api/zoho/connection": "a sign-in", "/api/login": "a sign-in", "/api/logout": "a sign-in", "/api/setup": "a password",
}


def line(setting):
    """One setting for the AI: its id, name and what it takes."""
    takes = {"text": f"a name of up to {setting.get('most')} letters", "percent": "0 to 100 percent; 100 = no limit", "yesno": "yes or no"}
    choices = "; ".join(f"{key} = {name}" for key, name in setting.get("choices", {}).items())
    return f"{setting['id']}: {setting['label']} ({choices or takes[setting['kind']]}). Also called: {setting['words']}"
