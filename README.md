# StallMate

A point of sale for stalls and small shops. It works on its own; Zoho Books is an optional connection.

## Without Zoho

The admin opens **Stall stock** and adds products, or uploads a CSV with Name, SKU, Price and, if wanted, Barcode and
Stock. The list, prices and stock are on the POS server and every device shares them. A sale takes its units off once,
even if it is sent twice; a return that is restocked puts them back. Online, a sale of more than is left is refused; a
sale made offline is always kept, with a note for the admin. Under **Settings → Shop name** the admin sets the name
shown on screens and receipts. Receipt numbers start with `SM`. A POS that was already in use keeps its name, The Slow
Life Co., and its `TSLC` numbers, which match its invoices in Zoho.

Connecting Zoho Books later (**Settings → Zoho Books**) brings products, prices and stock from Zoho instead, and turns
each sale into a paid invoice.

## Run the shared POS on Windows

1. Run `git pull` and `npm ci` in the POS folder. The browser scanner uses the
   installed decoder where native scanning is unavailable.
2. Stop the old `py -m http.server` with Ctrl+C. Run `py server.py` instead.
   On macOS or Linux use `python3 server.py`.
3. On the first run with a new ledger, enter an admin password, then the
   first cashier's name and password when prompted. Passwords are not
   echoed. The server can also read `POS_ADMIN_PASSWORD`,
   `POS_CASHIER_NAME` and `POS_CASHIER_PASSWORD` from its environment
   for this first setup. An existing ledger with the old shared cashier
   password keeps working: that login becomes a cashier named **Cashier**.
4. Open `http://127.0.0.1:8765/`. For phone access, point your protected HTTPS
   tunnel at port 8765 and keep the POS server running. Use the same running
   server on both devices. After an upgrade, close old POS tabs and reopen
   the app. A reload may be needed for the new offline cache.

Choose **Admin** at sign-in to see the **Admin dashboard**, daily payment
totals, receipts, refunds and CSV export. Choose **Cashier**, then type your
own name and password, for checkout, camera scanning, and local stall stock.
Cashier accounts cannot read sales history or submit refunds on the server.

## Threadline

**Settings → Threadline** is optional. With the address of an Other data source in Threadline, customers whose phone
number is typed at checkout appear there as contacts with their last stall purchase and total. Nothing is sent for sales
without a phone number, and nobody is marked as having agreed to marketing.

## Multiple cashiers

Each cashier has their own name and password. Admins add cashiers under
**Cashiers**, and can reset a cashier's password or turn the account off
(their past sales are kept). Several cashiers can be signed in at once on
different phones or computers using the same server; on a shared device,
sign out between shifts.

Every sale is stamped with the cashier who rang it up, and the receipt shows
"Served by". A sale queued offline stays credited to that cashier even if it
uploads after someone else signs in. The **Admin dashboard** has a
**By cashier** table (sales count, gross, refunds, net and payment split)
and a cashier filter for the totals, transaction list and CSV export. A return
counts against the cashier who made the original sale. Sales recorded before
this update show as **Unassigned**.

Admins can open **Admin password** to change the admin password. The server
saves salted password hashes in the ledger. Keep the SQLite file when
restarting the server to retain your configured passwords and cashiers.

New sales are queued on the billing device and sent to the shared ledger.
Keep the app open after reconnecting and sign in again if the session expired.
Someone who is signed in can close and reopen the app and keep selling with no
connection, for up to 12 hours after signing in. Signing in and the admin
dashboard need the server. A sale the server refuses is set aside on the
device under **These sales could not be uploaded**; the others go through. Refunds are recorded
online. When the admin chooses to restock, the original selling device updates
its local stock when it syncs. The app records refunds after you issue them
in your payment service.

Sales are linked across devices when both use the same server. Catalog and
stall quantities are shared once the admin adds the first product on the server, or Zoho is connected. Before that they are per browser. Sales stored by older versions remain
in their original browser and are not automatically uploaded to the shared ledger.
Changing the address also changes which browser data is available.

The SQLite ledger defaults to `~/.slowlife-pos/ledger.sqlite3` and persists
across server restarts. Sessions are in memory and restart requires sign-in.
The local server binds to 127.0.0.1 for testing behind the protected tunnel.
Deployment on Hostinger and live Zoho syncing require additional setup. Use
sample data and keep the ledger file and passwords private.

Run the billing and scanner checks with `npm test`, and the server and Zoho
checks with `py -m unittest test_server test_zoho test_transfers test_search test_prefix test_hosting test_safety test_browser test_offline` on Windows.

## Host it on a server

`deploy/compose.yml` runs StallMate on a server with Docker behind a Traefik HTTPS proxy. Set `POS_REF` to the
commit to run and `POS_SETUP_CODE` to a random code. The first visitor with that code sets the admin password and
the first cashier; it does nothing afterwards. The ledger, Zoho settings and backups are in the `home` volume under
`data/`, which survives updates. To update, change `POS_REF` and deploy again.

`--backup-dir` keeps a dated copy of the ledger for each of the last 30 days, on the same disk. Keep copies
elsewhere too. Listen on `--host 0.0.0.0` only behind an HTTPS proxy.

## Settings

Admins open **Settings** for **Zoho Books** (connect, or change the location or customer), **Cashiers** and
**Admin password**. The Zoho screen does the same as `--zoho-setup` below, without a console.

At checkout a discount is given on the **Whole bill** or on **Each item**, in rupees or, with **%**, as a percentage. In
**Each item** every product has its own box, and an amount in rupees is off that line, not off each piece. Receipts and
Zoho get the rupee amounts. The cashier limit counts for the bill or, in **Each item**, for every product. **Cashier discount limit** sets the largest discount a cashier can give, and **Download a backup** saves a copy
of the whole ledger. To restore one, stop the POS, put the file in place of the ledger and start it again.

New admin passwords need at least 8 characters and cashier passwords at least 6. Wrong guesses are limited for
each internet address, so a stranger cannot lock the admin out. Behind an HTTPS proxy, start with `--trust-proxy`.

## Items sold by cashier

**Admin dashboard → Items sold by cashier** shows which products each cashier sold, returned and for how much, for
today, yesterday, the last 7 days, this month or any dates up to a year. **Day by day** lists every date with sales on
its own, and **Date** picks one of them. **Total for the period** adds all the days together. Both can be shown per
cashier or as one table that compares cashiers, and downloaded as CSV.

## Billing without internet

Cashiers and admins both have **Prepare for offline** in the menu and at the top of the checkout. With internet, press
**Download everything now** on each phone. It downloads every product with its price and stall stock, the app and both
scanners (about 7 MB the first time), then tests on that phone that each part works. It says **Ready** only when every
check passes. Sales still waiting on the phone are not touched.

- Search, barcode scanning and label scanning use the products saved on the phone, including those out of stock, which
  are recognised but cannot be sold. While there is internet the saved products are renewed every 15 seconds.
- The label scanner finds a product when only part of its name shows, and lists the choices if the visible part fits
  several. Nothing goes on the bill until the cashier taps the product.
- The line above the products shows the POS server, Zoho, sales waiting on the phone, sales waiting for Zoho, and
  sales that need attention, each on its own.

## How stock and prices are checked

- Online, the server checks stock, price and discount before it records a sale. If another device sold the last
  units, the sale is not recorded and the bill stays open to be changed.
- Offline, a sale has already happened, so it is always kept. If it went beyond the stock, used another price or
  came from a device with a wrong clock, the **Admin dashboard** shows a **Check** note on it.
- Stock is what Zoho has on hand less units promised to other orders.

## Connect Zoho Books (optional)

Without Zoho, the POS works as before: stock is typed in under **Stall stock**
on each device. When Zoho is connected:

- Products, prices and stock come from one **stall location** in Zoho Books
  and are shared by every device. Sales lower stock in the POS straight away,
  and the POS re-reads Zoho every 30 minutes.
  Up to 50 products are read per API call. If the organisation's daily Zoho
  API limit is used up (other Zoho integrations share it), the POS keeps
  selling from the last stock it read, holds sales, and tries again every
  30 minutes.
- Each stall sale becomes a **paid Zoho invoice** for the stall location, under
  one walk-in customer. The invoice reference is the POS receipt number
  (`TSLC-…`), the note names the cashier, and the payment uses the sale's
  payment method. A sale is never invoiced twice, even if the connection drops.
- Sales made offline are sent when the POS is back online.
- The admin's **Zoho sync** tab shows what was sent, what is waiting, and
  anything that needs attention (for example a Zoho total that differs from
  what was collected, or a product missing from Zoho), with **Try again**.
- **Pause Zoho sync** on that tab stops every call to Zoho on all devices, and
  stays on after a restart. Selling continues from the shared stock last read;
  sales wait and are sent after **Resume Zoho sync**, which also re-reads
  stock. **Move stock** is unavailable while paused.
- **Invoices** are made once for the day, not for each customer. A stall list is invoiced when it is closed, one
  invoice per day of sales with a payment for each payment method. Sales without a list are invoiced after midnight or with
  **Invoice them now**. Under **Settings > Zoho invoices** the admin can choose an invoice for each bill instead. Customer
  names and numbers stay in StallMate and never show on a shared invoice. Returns given before the invoice are left out of it.
- **Split** payment takes part of a bill in cash and the rest by UPI or card; Zoho gets a payment for each.
- **Hold bill** parks a bill on the device while the next customer is served; **Bills on hold** brings it back.
  Stock is taken off only when the bill is recorded.
- When a stall is closed, the cashier can enter the change they started with and the cash in the box. The admin sees
  what the box should hold and any gap; the cashier does not. Each stall page has a simple report over all its days:
  sales by day, best sellers and slowest products.
- **Prepare for offline** lists the stall lists saved on the device, with **Download again** and **Print list**. The
  printed list (or a PDF saved from the print window) has empty columns for counting by hand.
- **Office sale** is for customers who come to the office. It sells what is not on a stall list and makes an invoice for that
  customer at once; the invoice number shows on the receipt.
- **Stall lists** hold the stock taken to one stall as a **Sales Order** under the stall customer, from any Zoho location.
  Admins and cashiers can make one, by typing or by scanning product labels, or use an open Sales Order made in Zoho.
  Making a list reserves the stock; sales come off the list at once. **Close stall** cuts the order down to what
  was sold, so the rest is free again, and invoices it. **Close today and continue tomorrow** does the same and makes the next day's list from what was
  counted, from the same location; it can be sold from at once and more stock can be added. Sellers choose the list above the products; it also works
  offline. A sale that arrives after closing is kept, marked and invoiced separately. Batch numbers are not sent to Zoho.
- Refunds are **not** sent to Zoho automatically. They are listed under
  **Zoho sync → Refunds to enter in Zoho**: create the sales return and credit
  note in Zoho, then click **Entered in Zoho**.
- **Only TSLC products.** The POS uses only Zoho items whose name starts with
  `TSLC` (for example `TSLC Peppermint Oil 10ml`, `TSLC - Lavender`), and shows
  them without the prefix (`Peppermint Oil 10ml`) at checkout, in the bill, on
  receipts and in stock lists. Other items are never fetched, sold or moved.
  Renaming an item in Zoho adds it to or removes it from the POS at the next
  stock read. The full name stays in Zoho and on Zoho invoices. To change the
  prefix, set `item_name_prefix` in `zoho.json` (`""` uses every item).
- **Searching at checkout** (two or more letters) looks up every Zoho product
  by name, SKU or barcode and shows its stock at each location, for example
  `Stall 5 · Head Office 40`. Tapping a result adds it to the bill. It sells
  from the stall if the stall has it, otherwise from the location with the most
  stock ("Sells from Head Office"); that line's invoice then reduces stock at
  that location, and the receipt shows "(from Head Office)". Results come from
  the POS's copy of Zoho at once; figures older than ten minutes are re-read in
  the background, and Zoho itself is searched when nothing matches. Without
  internet, search shows stall stock only. Products without a SKU in Zoho are
  not shown.
- **Move stock** (admin only, older Zoho Inventory connections) creates Zoho transfer orders without opening Zoho:
  **Send stock to the stall** from another location before an event, and
  **Return leftovers from the stall** afterwards (**Fill in all leftovers**
  enters everything still at the stall). Each transfer is marked as received
  straight away, so stock moves at once. Stock is checked with Zoho before
  anything is created, sales not yet sent to Zoho cannot be returned, and
  pressing the button again after a failure finishes the same transfer instead
  of creating a second one. Transfers are numbered `POS-TO-…` in Zoho.
- Barcodes are read from the Zoho item's EAN/UPC/ISBN field. The admin can also
  set a barcode under **Stall stock**; it applies on every device.

### Zoho Books only

Setup connects the POS to Zoho Books and the POS then makes no Zoho Inventory
calls. Zoho has no documented Books API for transfer orders, so **Move stock**
is hidden: create the transfer order inside Zoho Books. With up to 1,000
products, each 30-minute check covers every product, so moved stock shows up by
itself; **Stall stock → Refresh all from Zoho** shows it sooner.

A connection made before this change stays on Zoho Inventory, with **Move
stock**, until `py server.py --zoho-setup` is run again.

### Before connecting (needs a Zoho admin)

1. Check GST: gear icon → Taxes → GST Settings (GSTIN and state), and that each
   stall product has its HSN code and GST rate.
2. Create a location for the stall: gear icon → Locations → New, for example
   **Stall**. Before each event, move stock to it under **Move stock** in the
   POS (or with a transfer order in Zoho).
3. Create a customer for stall sales, for example **Stall walk-in customer**,
   with GST treatment **Consumer** and place of supply = the stall's state.
4. Check whether your item selling prices include GST. Setup asks this.

### Connect

1. Stop the POS server (Ctrl+C), then run `py server.py --zoho-setup`.
2. Follow the prompts. In short: open https://api-console.zoho.in, choose
   **Add Client → Self Client → Create**, copy the Client ID and Client Secret,
   then on **Generate Code** enter the scope that setup shows,
   choose 10 minutes, and paste the code into the prompt. Choose your
   organisation, the stall location and the walk-in customer.
3. Start the POS again with `py server.py`. It prints
   "Connected through Zoho Books". The first stock read checks every item, which can
   take a few minutes for a large catalogue (Zoho allows about 100 requests a
   minute).
4. Sign in as admin and open **Zoho sync** and **Stall stock** to check.

The settings, including the Zoho key, are saved in
`~/.slowlife-pos/zoho.json` on the server computer only. Keep it private; it is
never sent to phones. Only sales made after connecting are sent to Zoho. After
moving stock in Zoho, click **Stall stock → Refresh all from Zoho** to see it
before the next 30-minute check. To change how payment methods appear in Zoho
(default Cash → Cash, UPI → Bank Transfer, Card → Credit Card) or which account
they are deposited to, edit `payment_modes` and `payment_accounts`
(Zoho account IDs) in `zoho.json`. To disconnect, rename `zoho.json` and restart.

Test the connection with a few sales in a Zoho test organisation or with
low-value items, and compare the invoices with the receipts, before using it at
a real event.

## Customer details (optional)

The bill has boxes above **Record sale** for the customer's name and contact number. They
appear on the receipt, in the admin's sales list and CSV export, and, with an
invoice for each bill, in the notes of the Zoho invoice. The invoice stays under the walk-in customer, and nothing is
sent to the customer.

## Scan a barcode at checkout

1. Save the barcode printed on the product under **Stall stock**. Include any leading zeros.
2. On your phone, open the POS over HTTPS, choose **Scan barcode**, and allow camera access.
3. Aim at one barcode. A match adds one unit and closes the camera. Tap **Scan barcode**
   again to add another unit, up to the quantity available.
4. Review the cart and total. Record the payment. Past receipts are under Today's sales.

The scanner supports EAN-13, EAN-8, UPC-A, UPC-E, Code 128 and Code 39.
If the camera is unavailable, type the barcode into Search and press Enter or
tap the matching item. The camera processing stays in the browser.

A Python server bound to `127.0.0.1` is accessible on that computer only.
A phone needs an HTTPS test site for camera permission. A plain HTTP address for
the computer on Wi-Fi does not enable the phone camera. For an HTTPS deployment,
include the installed decoder at `node_modules/@zxing/library/umd/index.min.js`
alongside the app and use sample data until staff authentication is in place.

## Scan a product label at checkout

**Scan label** reads the product name printed on the front label and shows the
matching product; tap it to add one unit. If the label fits more than one
product (French and Indian Lavender), it asks which. No photos or training are
needed: a new product works as soon as its name is in the POS, provided the name
on the label matches the name in Zoho.

- Run `npm ci` in the POS folder after updating; it installs the reader.
- Like the barcode scanner, it needs HTTPS on a phone.
- The first use downloads about 7 MB from the POS server and keeps it on the
  phone; later uses also work offline. Pictures never leave the phone.
- Hold the **front** label close and steady. Back labels do not show the name.

## Integration boundary

Before a Hostinger deployment, configure HTTPS, backups, and server-side credentials.
For the future Zoho integration, the server will import
Zoho item IDs, SKU mappings and stock for the event allocation. It should store
an incoming transaction once by POS receipt UUID before attempting Zoho writes.
After a timeout with an uncertain write outcome, reconcile with Zoho using the
receipt reference before retrying. Verify that the chosen Zoho transaction and
warehouse actually change stock exactly once in a test organization. Apply the
same controls to returns with and without restocking.

Zoho Inventory owns stock. The existing Zoho sync updates the Master Sheet and
Shopify. Verify Shopify receives online-available stock only before issuing
offline stall allocations. Keep walk-away stall receipts out of Shiprocket.
Add backups, approved GST settings, and a tested
multi-device allocation model before live use.

## Help chat
**Ask** at the top of every page finds the steps in the written help. With the person's own AI key (Groq, Claude, ChatGPT, Grok or Gemini) it
answers in their words and sets things up: it shows a card, and only **Save** changes anything. Under **Settings > Help chat** the admin decides
whether people may ask with an AI key (the admin's serves everyone in that shop, never another shop; anyone else's only them), and whether the chat may answer from the shop's records (off at first). The code is in `helpchat/` and
`chat.js`; `CLAUDE.md` says what to add with a new setting or page. Keys are kept locked in `own-ai.sqlite3` beside the ledger, and the key that
opens them in `own-ai.key`. Neither is in a backup: after a restore people add their AI key again.

## Plans
For a shop that buys StallMate, set `POS_PLAN` to `starter`, `growth` or `business`. What each opens is in `plans.py`. Without `POS_PLAN` everything is open.

## Many shops on one server
`python3 shops.py --folder <where>` runs StallMate for other businesses. New shops sign up at `/signup` and get their own address, `/s/<code>/`.
Each has its own folder with its own ledger, Zoho connection and backups. A new shop waits until it is approved on the admin page, which answers
only at the address in `STALLMATE_ADMIN_HOST`; `STALLMATE_SETUP_CODE` is asked once, to choose its password. Approving starts 15 free days with
everything open. After them billing stops until a plan is set there, but sales already made on a phone still arrive and everything can be read.
`plans.py` holds the plans. `deploy/shops.yml` runs it on the server.
