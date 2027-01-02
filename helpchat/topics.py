"""The written help. The chat searches it, and it is the only thing about StallMate that a person's own AI is given.

A line belongs here only if the screen really works that way: change a screen, change its topic in the same commit. Keep it
general, with no shop, person or figure in it, because every topic can be sent to someone's AI. test_helpchat.py fails when a page
has no topic."""
import re

# who: who it is for. "admin": only the admin. zoho: only with (True) or without (False) Zoho Books. many: only where shops have a Help page.


def topic(id, title, words, steps, label, view, **who):
    return {"id": id, "title": title, "words": words, "steps": steps, "open": {"label": label, "view": view}, "who": who}


TOPICS = [
    # selling
    topic("sell", "Record a sale", "bill billing checkout sell customer cart make new order",
          ["Open Checkout and tap the products the customer takes. Tap again, or press +, for one more.", "Choose Cash, UPI or Card. For UPI and Card, tick that you confirmed the payment.",
           "Press Record sale. The receipt opens."], "Open Checkout", "checkout"),
    topic("payment", "Ways to pay", "payment methods cash upi card qr gateway credit split add change",
          ["A sale is paid by Cash, UPI or Card. These three are fixed; you cannot add or rename one.",
           "To pay one bill two ways, choose Split, type the cash part, and choose UPI or Card for the rest.",
           "StallMate does not take the money itself. Take it with your own UPI or card machine, then record it here."], "Open Checkout", "checkout"),
    topic("discount", "Give a discount", "offer reduce price percent rupees off less item whole bill",
          ["In the bill, choose Discount on: Whole bill or Each item.", "Choose ₹ or %, and type the discount.", "A cashier can give only up to the limit that the admin has set. Admins have no limit."], "Open Checkout", "checkout"),
    topic("scan", "Scan a barcode or a label", "scanner camera barcode label does not open read permission allow",
          ["On Checkout press Scan barcode or Scan label, and allow the camera.", "A barcode adds one unit. After a label, tap the right product.",
           "If the camera does not open, allow it for this site in the browser's settings. You can also type the name, SKU or barcode in the search box."], "Open Checkout", "checkout"),
    topic("receipt", "See a receipt again", "receipt show see again old sale what was sold print printer reprint today's sales",
          ["The receipt opens on the screen after each sale. StallMate has no print button for receipts.",
           "To see one again, press Today's sales above Current sale and press Show receipt at the sale. It shows your own sales of today, also without internet for those not yet uploaded.",
           "For another day, the admin opens Admin dashboard, chooses the date and presses Show receipt at the sale."], "Open Checkout", "checkout"),
    topic("hold", "Keep a bill aside and serve the next customer", "hold bill park pause wait later next customer save cart",
          ["In the bill press Hold bill. The bill is kept on this phone and the screen is free for the next customer.",
           "Press Bills on hold to bring it back. Stock comes off only when the sale is recorded."], "Open Checkout", "checkout"),
    topic("receipt-text", "What is on the receipt", "receipt text footer header logo address thank you message wording customise format number",
          ["It shows the shop's name, date, receipt number, products, discount, how it was paid, who served and the customer if you typed one.",
           "Only the shop's name can be changed: Settings, Shop name. A logo, address or own text cannot be added."], "Open Shop name", "business-settings", admin=True),
    topic("customer", "Add the customer's name and number", "customer details phone contact name mobile whatsapp",
          ["In the bill, above Record sale, type the customer name and contact number. Both are optional.", "They show on the receipt and in the admin's list of sales. StallMate sends the customer nothing."], "Open Checkout", "checkout"),
    topic("refused", "Sales that could not be uploaded", "stuck waiting upload failed pending sales not sent needs attention",
          ["Sales made without internet are sent by themselves when the internet is back. The line above the products says how many wait.",
           "If some are listed under These sales could not be uploaded on Checkout, read the reason and try again there, or show it to the admin. They are kept on this device only, so do not clear the browser."], "Open Checkout", "checkout"),
    topic("office", "Sell to someone at the office", "office sale invoice at once customer counter walk in",
          ["Open Office sale in the menu and add the products. They do not come off a stall list.", "Record the sale. Zoho makes an invoice for that customer at once, and its number shows on the receipt."], "Open Office sale", "office", zoho=True),
    topic("offline", "Bill without internet", "offline no network signal internet prepare download",
          ["With internet, open Prepare for offline and press Download everything now. Do this on each phone.", "When it says Ready, you can sell without internet for up to 12 hours after signing in.",
           "Sales are kept on the phone and sent when the internet is back. Signing in, the Admin dashboard and this chat need internet."], "Open Prepare for offline", "offline"),
    # products and stock
    topic("add-product", "Add a product", "new item create products list stock sku price first",
          ["Open Stall stock and press Add a product.", "Type the name, a SKU (your own short code), the price and the starting quantity. A barcode is optional.", "Press Add product. Every device shows it."],
          "Open Stall stock", "inventory", admin=True, zoho=False),
    topic("import", "Add many products from a spreadsheet", "upload csv excel import file bulk sheet sample",
          ["Open Stall stock and press Upload a spreadsheet. Download a sample file shows the columns.", "In Excel, save your list as CSV, choose the file and press Upload.", "A SKU that is already there is updated."],
          "Open Stall stock", "inventory", admin=True, zoho=False),
    topic("change-product", "Change a price, name or barcode, or remove a product", "edit price increase rate mrp rename delete remove item",
          ["Open Stall stock and press Edit at the product. The SKU cannot be changed.", "Remove takes it off the list. Past sales stay in the reports."], "Open Stall stock", "inventory", admin=True, zoho=False),
    topic("stock", "Add or take away stock", "units quantity restock refill more stock inventory move count correct",
          ["Open Stall stock. At the product, type how many units came in, or a minus number to take away, and press Move units.", "Each sale takes its units off by itself."], "Open Stall stock", "inventory", admin=True, zoho=False),
    topic("low-stock", "See what is running low", "low stock left out of stock alert warning reorder finished few",
          ["Open Stall stock. It shows how many are left; fewer than 3 is shown in red.", "This number is fixed, and StallMate sends no message when stock is low."], "Open Stall stock", "inventory"),
    topic("zoho-stock", "Products and prices from Zoho", "product price stock change add zoho refresh items",
          ["With Zoho Books connected, products, prices and stock come from Zoho. Add or change them in Zoho.", "StallMate reads Zoho every 30 minutes. The admin can press Refresh all from Zoho under Stall stock to see a change sooner."],
          "Open Stall stock", "inventory", zoho=True),
    topic("barcode-zoho", "Add a barcode to a product from Zoho", "barcode missing not registered scan set",
          ["Open Stall stock and find the product. The admin can type its barcode there and save it. It works on every device."], "Open Stall stock", "inventory", admin=True, zoho=True),
    # stalls
    topic("one-stall", "Stalls without Zoho", "stall add new second another location branch shop list event",
          ["Without Zoho Books a shop has one list of products and one stock, which every device shares. You cannot add a second stall.",
           "Stall lists, each with its own stock, need the Zoho Books connection."], "Open Stall stock", "inventory", zoho=False),
    topic("new-stall", "Add a stall", "new stall list event take stock mall exhibition where create location",
          ["Open Stall lists and press New stall list.", "Type the stall's name, choose where the stock comes from, and how many of each product you take.", "Press Make the Sales Order. Then choose this stall above the products on Checkout."],
          "Open Stall lists", "stall-lists", zoho=True),
    topic("adopt-stall", "Use a Sales Order that is already in Zoho", "sales order existing zoho stall",
          ["Open Stall lists and press Use a Sales Order from Zoho.", "Press Use this order and give the stall a name."], "Open Stall lists", "stall-lists", zoho=True),
    topic("stall-stock", "Bring more stock to an open stall", "add products to stall list more stock refill change",
          ["Open Stall lists and choose the stall.", "Press Add stock (the admin sees Add or change stock), type the units and save. Only the admin can lower them."], "Open Stall lists", "stall-lists", zoho=True),
    topic("close-stall", "Close a stall, or go on tomorrow", "end day close count leftover tomorrow continue finish",
          ["Open Stall lists and choose the stall. Press Close stall, or Close today and continue tomorrow.", "Nothing has to be typed: the units left are filled in. Change a number only if the table shows something else.",
           "The money taken by cash, UPI and card is shown only so you can check the cash box. What was sold is invoiced in Zoho, and the rest is free again or moves to tomorrow's list."],
          "Open Stall lists", "stall-lists", zoho=True),
    topic("stall-report", "See how a stall went", "stall report day by day best selling slow moving products worst sold",
          ["Open Stall lists and choose the stall. Below the products it shows each day's bills and units, the best sellers and the slowest.",
           "A stall continued on the next day counts as one stall. Only the admin sees the rupee amounts."], "Open Stall lists", "stall-lists", zoho=True),
    topic("stall-print", "Print or save the list of a stall", "print stall list products taking sales order pdf download offline",
          ["Open Prepare for offline, or the stall on Stall lists, and press Print list. The print window can also save it as a PDF.",
           "In Prepare for offline, Download again saves the latest stall list on this phone so it can sell without internet."], "Open Prepare for offline", "offline", zoho=True),
    topic("move-stock", "Move stock between Zoho locations", "transfer order send return leftovers location warehouse",
          ["If Move stock is in the menu, open it, choose the direction and the units, and press Create transfer in Zoho.", "If it is not there, move the stock inside Zoho Books."], "Open Stall stock", "inventory", admin=True, zoho=True),
    # money and reports
    topic("sales-today", "See how much you sold", "sales today total amount revenue money earned turnover day dashboard report yesterday month",
          ["Open Admin dashboard. It shows today's net sales, and Cash, UPI and Card.", "Choose another date or one cashier at the top. Net sales are after returns.", "For several days together, open Items sold by cashier."], "Open Admin dashboard", "sales", admin=True),
    topic("export", "Download the day's sales", "export csv excel daily report accountant download",
          ["Open Admin dashboard, choose the date and press Export daily CSV. It opens in Excel."], "Open Admin dashboard", "sales", admin=True),
    topic("items-sold", "See which products were sold", "items report best selling product cashier month week compare",
          ["Open Admin dashboard, then Items sold by cashier.", "Choose the dates: today, yesterday, last 7 days, this month or your own.", "Choose Day by day or Total for the period. Download CSV saves it. Not every plan has it."], "Open Items sold by cashier", "items-report", admin=True),
    topic("return", "Record a return", "refund return customer money back exchange damaged wrong item cancel sale",
          ["Give the money back first. StallMate does not do that.", "Open Admin dashboard, choose the date of the sale, press Receipt and then Record a return.", "Type how many came back. Tick Restock if they can be sold again. A sale cannot be deleted."], "Open Admin dashboard", "sales", admin=True),
    topic("return-cashier", "Returns and sales totals", "refund return money back today sales total report how much",
          ["Returns and sales totals are for the admin. Ask your admin."], "Open Checkout", "checkout", admin=False),
    topic("check-notes", "Sales marked Check", "check note flag warning wrong price stock beyond clock",
          ["On the Admin dashboard, Check at a sale means something did not fit: it went beyond the stock, had another price, or the phone's clock was wrong.", "The sale is kept. Look at it and correct the stock if needed."], "Open Admin dashboard", "sales", admin=True),
    topic("gst", "GST and tax", "gst tax rate cgst sgst igst hsn gstin tax invoice percent include",
          ["StallMate has no tax setting. The price you enter is what the customer pays, and the receipt is a payment receipt, not a GST tax invoice.",
           "With Zoho Books connected, the tax rate comes from each item in Zoho, and Zoho makes the invoices. Whether your Zoho prices include GST is asked when you connect; connect again to change it.", "For what tax to charge, ask your accountant."],
          "Open Zoho Books", "zoho-connect", admin=True),
    # people
    topic("roles", "What a cashier and an admin can do", "staff rights permission access role cashier admin manager see allowed",
          ["There are two kinds of login, and their rights are fixed. A cashier sells, sees stock and prepares a phone for offline.", "Only the admin sees sales totals, records returns, changes products and prices, and opens Settings.",
           "The one thing to set is the largest discount a cashier can give: Settings, Cashier discount limit."], "Open Cashier discount limit", "discount-settings", admin=True),
    topic("discount-limit", "Limit the discount of cashiers", "maximum discount largest cashier limit percent staff",
          ["Open Settings, then Cashier discount limit.", "Type the largest percentage and press Save. 100 means no limit, 0 means no discount."], "Open Cashier discount limit", "discount-settings", admin=True),
    topic("cashiers", "Add a cashier, or turn one off", "staff user login employee new add person reset password remove leave disable",
          ["Open Settings, then Cashiers. Type a name and a password, and press Add cashier.", "There you can also reset a cashier's password, or turn the login off. Their past sales stay."], "Open Cashiers", "cashiers", admin=True),
    topic("own-password", "Forgot or change your password", "password forgot reset login sign in cannot locked",
          ["A cashier's password is set by the admin. Ask your admin to reset it under Settings, Cashiers."], "Open Checkout", "checkout", admin=False),
    topic("admin-password", "Change the admin password", "password change forgot security login",
          ["Open Settings, then Admin password. Type the current one and the new one of at least 8 characters.", "Other devices signed in as admin must sign in again.", "If you forgot it, write to support@zoftiq.com."], "Open Admin password", "password-settings", admin=True),
    # settings
    topic("shop-name", "Change the shop's name", "business company store name title rename heading",
          ["Open Settings, then Shop name. Type the name and press Save.", "It shows on the screens and receipts."], "Open Shop name", "business-settings", admin=True),
    topic("settings", "Where the settings are", "setting configure options setup where menu find",
          ["Open Settings in the menu. Each button there opens one setting.", "On a phone, press the menu button at the top left first."], "Open Settings", "settings", admin=True),
    topic("backup", "Save a copy of your sales", "backup download copy data safe ledger restore",
          ["Open Settings and press Download a backup.", "Keep the file private: it holds your sales and customers' details."], "Open Settings", "settings", admin=True),
    topic("threadline", "Send customers to Threadline", "threadline connect customers crm marketing contacts",
          ["Open Settings, then Threadline, and paste the address of an Other data source from Threadline.", "Customers whose phone number is typed at checkout then show there. Nobody is marked as agreeing to marketing.", "Not every plan has it. If it is closed, the button says which plan opens it."],
          "Open Threadline", "threadline-connect", admin=True),
    # Zoho
    topic("zoho-connect", "Connect Zoho Books", "zoho connect books accounting link setup location customer",
          ["Open Settings, then Zoho Books, and press Connect Zoho Books. Four short steps follow.", "Products, prices and stock then come from Zoho, and sales become paid invoices there.", "Not every plan has it. If it is closed, the button says which plan opens it."],
          "Open Zoho Books", "zoho-connect", admin=True),
    topic("zoho-invoices", "One invoice for the day, or for each bill", "invoice per bill day zoho customer name",
          ["Open Settings, then Zoho invoices, and choose one.", "One for the day is made when the stall is closed, or after midnight for sales without a stall list."], "Open Zoho invoices", "invoice-settings", admin=True, zoho=True),
    topic("zoho-sync", "Sales that Zoho did not take", "zoho error attention failed waiting sync not sent try again refund enter",
          ["Open Zoho sync. Needs attention shows each sale and the reason. Correct it in Zoho, then press Try again.", "Refunds are not sent to Zoho. Enter them there, then press Entered in Zoho.", "Pause Zoho sync stops sending on every device until you press Resume."], "Open Zoho sync", "zoho-sync", admin=True, zoho=True),
    # help
    topic("own-ai", "Use your own AI in this chat", "ai key groq claude chatgpt gemini grok connect remove chat assistant",
          ["The admin opens Settings, AI for your team, and presses Add or change the AI key. Choose the AI, get a key on its site and paste it. Groq and Gemini have free keys.", "A key the admin connects works for everyone in the shop, and for no other shop. A cashier's own key works only for them.", "The key is kept locked on the server, and nobody can see it again. Remove it in the same place.", "Without a key, Ask finds the steps by search."], "Open Checkout", "checkout"),
    topic("chat-settings", "What the chat may do and see", "ai records data privacy allow switch off chat answers company",
          ["Open Settings, then AI.", "There you can switch AI answers off, and choose if the chat may answer from the shop's records. That is off until you switch it on."], "Open AI", "chat-settings", admin=True),
    topic("plan", "Your plan and the free days", "plan price upgrade trial free days subscription billing expire renew pay",
          ["When billing stops at the end of the free days or the plan, your sales and products are kept and you can still read them.", "To choose or change a plan, write to support@zoftiq.com or use Help."], "Open Help", "help", admin=True, many=True),
    topic("ask-us", "Ask the StallMate team", "support contact help problem broken not working bug call human person",
          ["Press Ask and choose Not solved? Send to support, or open Help and send a question there.", "Read our answer under Help."], "Open Help", "help", many=True),
    topic("ask-us-mail", "Ask the StallMate team", "support contact help problem broken not working bug call human person",
          ["Press Ask and choose Not solved? Send to support, or write to support@zoftiq.com."], "Open Checkout", "checkout", many=False),
]

# Pages that open from another page, with the topic that speaks of them.
PART_OF = {"stall-form": "new-stall", "stall-orders": "adopt-stall", "stall-detail": "close-stall", "move-stock": "move-stock"}


def topics_for(viewer):
    """viewer: admin, zoho, many as True or False. Only topics whose pages this person can open."""
    return [t for t in TOPICS if all(viewer[key] == wanted for key, wanted in t["who"].items())]


STOP = set("a an the to of in on for from with is are do does did how what where when can i my me we our you your it this that and or if want need "
           "please get see use using way about be into at by".split())


def words_of(text):
    return [word for word in re.split(r"[^\w]+", re.sub(r"[’']", "", str(text).lower())) if word]


def stem(word):
    return re.sub(r"(ing|ed|es|s)$", "", word) if len(word) > 4 else word


def search(topics, question, most=6):
    """Best matches first. A word counts most in the title, then in the other words, then in the steps. The same as search() in chat.js."""
    asked = list(dict.fromkeys(stem(w) for w in words_of(question) if w not in STOP))[:12]

    def hit(text, word):
        return any(s == word or (len(word) >= 3 and s.startswith(word)) or (len(s) >= 4 and word.startswith(s)) for s in map(stem, words_of(text)))

    scored = [(sum(5 if hit(t["title"], w) else 3 if hit(t["words"], w) else 1 if hit(" ".join(t["steps"]), w) else 0 for w in asked), t) for t in topics]
    top = max((score for score, _ in scored), default=0)
    # One stray word in the steps is not an answer when something else matches properly.
    found = [(score, t) for score, t in scored if score and score >= top * 0.4]
    return [t for _, t in sorted(found, key=lambda pair: -pair[0])][:most]


def as_text(t):
    steps = "\n".join(f"{number}. {step}" for number, step in enumerate(t["steps"], 1))
    return f"[{t['id']}] {t['title']}\n{steps}\nPage: {t['open']['label']}"
