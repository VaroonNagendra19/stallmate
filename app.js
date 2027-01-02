import { transaction, testStorage, place } from './store.js';
import { addSale, billDiscount, paise, productForBarcode, customerDetails, searchProducts, nextCatalogue, totalItems, productsFromCsv, listProducts, useStock, paidBy } from './register.js';
import { createScanner, testBarcodeReader } from './scanner.js';
import { labelDecoder, testLabelReader } from './label.js';
import { stallLists } from './stalls.js';
import { helpChat } from './chat.js';

// Asked for the "desktop site", a phone shows a page of about 980 pixels on its narrow screen, so everything is tiny.
const fitScreen = () => document.documentElement.classList.toggle('phone-desktop',
  matchMedia('(pointer: coarse)').matches && innerHeight > innerWidth && innerWidth >= 900 && innerWidth > 1.5 * Math.min(screen.width, screen.height));
fitScreen();
window.addEventListener('resize', fitScreen);

const byId = id => document.getElementById(id);
const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const indiaDate = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' });
const money = amount => currency.format(amount / 100);
const date = timestamp => indiaDate.format(new Date(timestamp));
const identity = () => ({ id: crypto.randomUUID(), time: new Date().toISOString() });
// The shop's own name and receipt numbers, kept for when there is no connection.
const shop = () => ({ business: state?.business ?? '', prefix: state?.receiptPrefix ?? 'SM' });
const receiptNumber = sale => shop().prefix + '-' + sale.id.toUpperCase();
function showBusiness() {
  const { business } = shop();
  byId('business-name').textContent = business || 'StallMate';
  byId('app-name').hidden = !business;
  document.title = business ? 'StallMate | ' + business : 'StallMate';
  byId('business-banner').textContent = business || 'Not set. Tap to add the name for your receipts';
}
async function keepBusiness({ business, receiptPrefix }) {
  if (business === undefined || (state?.business === business && state?.receiptPrefix === receiptPrefix)) return;
  await transaction(data => { data.business = business; data.receiptPrefix = receiptPrefix; });
  state = { ...state, business, receiptPrefix };
  showBusiness();
}
// Sales from before named cashiers have no stamp and are grouped as Unassigned.
const cashierOf = sale => ({
  id: sale.cashier?.id ?? sale.cashierId ?? 'unassigned',
  name: sale.cashier?.name ?? sale.cashierName ?? 'Unassigned',
});
const bill = byId('bill');
const cart = new Map();
// Products in the bill that are sold from a Zoho location other than the stall, by SKU.
const cartSources = new Map();
let zohoSearch = { query: '', items: null, error: '' };
let zohoSearchTimer;
let state;
let returnSaleId;
let refundId;
let role;
let user;
let cashierList = [];
let dashboardSales = [];
let reportRequest = 0;
let syncing = false;
let zohoMode = false;
let sharedMode = false; // no Zoho: the products are on this shop's own server
let zohoPaused = false;
let zohoAttention = 0;
let zohoTransfers = false;
let discountUnit = '₹'; // stays chosen for the next bill, until signing out
let discountScope = 'bill'; // or 'item'
const itemDiscounts = new Map(); // SKU to { unit, value } as typed
const billRows = new Map();
let billLines = 0;
let itemRows; // the items report, once loaded
let itemsRequest = 0;
let server = navigator.onLine ? 'checking' : 'offline'; // what the POS server last did: online, unreachable or offline
let readiness = []; // what is saved for offline billing, as last checked
let preparing = false;
const SESSION = 12 * 60 * 60 * 1000; // as long as a sign-in lasts on the server
const SYNC_TIME = 20000; // a weak connection must not hold up the next try
const CHECK_TIME = 8000; // how long to wait for the server's stock check before saving the sale on the device

async function api(path, body, wait) {
  const options = body === undefined ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
  if (wait) options.signal = AbortSignal.timeout(wait);
  let response;
  try {
    response = await fetch('./api/' + path, options);
  } catch {
    setServer('unreachable');
    throw Object.assign(new Error('The POS server cannot be reached. Check the internet connection.'), { offline: true });
  }
  // A sign-in page of the Wi-Fi, or the proxy while the POS restarts, is not an answer from the POS.
  if (!response.headers.get('Content-Type')?.includes('application/json')) {
    setServer('unreachable');
    throw Object.assign(new Error('The POS server gave no proper answer. Try again in a moment.'), { offline: true });
  }
  let data;
  try {
    data = await response.json();
  } catch {
    setServer('unreachable');
    throw Object.assign(new Error('The connection was lost. Try again in a moment.'), { offline: true });
  }
  setServer('online');
  if (!response.ok) throw Object.assign(new Error(data.error), { status: response.status, code: data.code });
  return data;
}

function selectView(view) {
  byId('password-form').reset();
  byId('password-result').textContent = '';
  // Pages opened from a Settings banner keep Settings marked in the menu.
  const menu = view === 'checkout' && state?.office ? 'office' : byId(view).dataset.parent ?? view;
  for (const tab of document.querySelectorAll('nav button')) tab.setAttribute('aria-pressed', String(tab.dataset.view === menu));
  for (const section of document.querySelectorAll('#register > section')) section.hidden = section.id !== view;
  if (view !== 'zoho-connect') showConnectStep('status');
}

function clearDashboard() {
  reportRequest++;
  dashboardSales = [];
  byId('summary').replaceChildren();
  byId('history').replaceChildren();
  byId('export').disabled = true;
  itemsRequest++;
  itemRows = undefined;
  byId('items-list').replaceChildren();
  byId('items-summary').replaceChildren();
  byId('items-export').disabled = true;
}

// The signed-in user is kept on the device, so the POS can be reopened without a connection.
const keepSession = next => transaction(data => {
  if (next?.role) {
    data.session = { role: next.role, id: next.id, name: next.name, until: Date.now() + SESSION };
    delete data.signOut;
  } else delete data.session;
});
// The server no longer accepts this sign-in.
async function signedOut() {
  setRole(null);
  await keepSession(null);
}

function setRole(next) {
  user = next?.role ? next : null;
  role = user?.role;
  clearDashboard();
  for (const id of ['receipt-dialog', 'return-dialog', 'scanner-dialog', 'label-dialog', 'cashier-password-dialog', 'held-dialog', 'today-dialog']) {
    if (byId(id).open) byId(id).close();
  }
  byId('receipt').replaceChildren();
  byId('return-lines').replaceChildren();
  byId('login').hidden = !!role;
  if (!role) byId('standing').hidden = true;
  byId('register').hidden = !role;
  byId('sidebar').hidden = byId('menu').hidden = !role;
  if (byId('register').hidden) setMenu(false);
  byId('sign-out').hidden = !role;
  chat.reset(!!role);
  byId('session-label').textContent = role === 'admin' ? 'Admin' : role === 'cashier' ? user.name : '';
  updateTabs();
  discountUnit = '₹';
  discountScope = 'bill';
  itemDiscounts.clear();
  cart.clear();
  cartSources.clear();
  bill.reset();
  byId('confirm-payment').hidden = true;
  byId('split-fields').hidden = true;
  selectView('checkout');
  if (state) renderCheckout();
}

async function loadDashboard() {
  if (role !== 'admin') return;
  clearDashboard();
  const request = reportRequest;
  const day = byId('report-date').value;
  if (!day) return;
  try {
    const [sales, cashiers] = await Promise.all([api('sales?' + new URLSearchParams({ day })), api('cashiers')]);
    if (request !== reportRequest || role !== 'admin') return;
    dashboardSales = sales;
    cashierList = cashiers;
    renderSales();
    byId('export').disabled = false;
  } catch (error) {
    if (request !== reportRequest) return;
    if (error.status === 401 || error.status === 403) await signedOut();
    throw error;
  }
}

/** Sends waiting sales and downloads the latest products. Returns whether that worked. */
async function syncRegister() {
  if (!role || !navigator.onLine || syncing) return false;
  syncing = true;
  let done = false;
  try {
    const device = await transaction(data => { data.device ??= crypto.randomUUID(); });
    for (const sale of device.pending ?? []) {
      // Refused sales wait for a person; one still being checked at the till is not sent twice.
      if (sale.refused || sale.checking > Date.now() - 2 * CHECK_TIME) continue;
      try {
        await api('sales', { ...sale, device: device.device, check: false }, SYNC_TIME);
        await transaction(data => { data.pending = data.pending.filter(item => item.id !== sale.id); });
      } catch (error) {
        if (![400, 409, 413, 422].includes(error.status)) throw error;
        // Set this sale aside so that it does not hold up the others.
        await transaction(data => { for (const item of data.pending) if (item.id === sale.id) item.refused = error.message; });
      }
    }
    // The server shows the admin which phones still hold sales before a stall is closed.
    const waiting = (await transaction()).pending?.length ?? 0;
    const catalog = await api('catalog?' + new URLSearchParams({ device: device.device, waiting, ...(device.list && !device.office ? { list: device.list } : {}) }), undefined, SYNC_TIME);
    zohoAttention = catalog.attention ?? 0;
    await transaction(data => {
      data.maxDiscount = catalog.maxDiscount;
      data.savedAt = Date.now();
      data.zohoHealth = catalog.zoho;
      data.shared = catalog.source === 'shared';
    });
    await keepBusiness(catalog);
    if (catalog.source === 'zoho') {
      // Zoho mode: every device shows the shared stall stock, less this device's sales not yet uploaded.
      await transaction(data => {
        const main = data.pending?.filter(sale => !sale.list);
        data.mainProducts = nextCatalogue(data.zoho ? data.mainProducts ?? data.products : [], catalog, main);
        data.lists = (catalog.lists ?? []).map(list => ({ ...list, products: listProducts(list, data.pending) }));
        useStock(data);
        data.zoho = true;
        data.transfers = catalog.transfers;
      });
    } else if (catalog.source === 'shared') {
      await transaction(data => {
        data.products = nextCatalogue([], catalog, data.pending);
        data.zoho = false;
      });
    } else if (device.zoho) {
      await transaction(data => { data.zoho = false; });
    }
    const restocks = catalog.source !== 'manual' ? [] : await api('restocks?' + new URLSearchParams({ device: device.device }), undefined, SYNC_TIME);
    if (restocks.length) {
      await transaction(data => {
        data.appliedRestocks ??= [];
        for (const entry of restocks) {
          if (data.appliedRestocks.includes(entry.id)) continue;
          const products = entry.items.map(line => data.products.find(item => item.sku === line.sku));
          if (products.some(product => !product)) continue;
          for (const [index, line] of entry.items.entries()) products[index].stock += line.quantity;
          data.appliedRestocks.push(entry.id);
        }
      });
    }
    updates.postMessage('changed');
    done = true;
    await refresh();
  } catch (error) {
    if (error.status === 401) await signedOut();
    // Without a connection the indicators already say so, and this is tried again every 15 seconds.
    if (!error.offline) byId('notice').textContent = error.message + ' Any unuploaded sales remain saved on this device.';
    await refresh();
  } finally {
    syncing = false;
  }
  return done;
}

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (className) node.className = className;
  return node;
}

function button(label, action) {
  const node = element('button', label);
  node.type = 'button';
  node.addEventListener('click', () => run(action));
  return node;
}

async function run(action) {
  byId('notice').textContent = '';
  byId('notice').classList.remove('error');
  try {
    await action();
  } catch (error) {
    byId('notice').textContent = error.message;
    byId('notice').classList.add('error');
  }
}

// The message floats over the page: confirmations leave by themselves, problems stay until the next action or a tap.
let noticeTimer;
new MutationObserver(() => {
  clearTimeout(noticeTimer);
  if (byId('notice').textContent && !byId('notice').classList.contains('error')) noticeTimer = setTimeout(() => { byId('notice').textContent = ''; }, 5000);
}).observe(byId('notice'), { childList: true, attributes: true });
byId('notice').addEventListener('click', () => { byId('notice').textContent = ''; });

function addToCart(item) {
  const other = cartSources.get(item.sku);
  if (other) throw new Error(item.name + ' is already in the bill from ' + other.locationName + '.');
  const next = (cart.get(item.sku) ?? 0) + 1;
  if (!item.stock) throw new Error(item.name + ' is out of stock at the stall.');
  if (next > item.stock) throw new Error('No more stall stock is available for ' + item.name + '.');
  cart.set(item.sku, next);
  renderCheckout();
  return next;
}

function addScannedBarcode(barcode) {
  run(async () => {
    state = await transaction();
    const item = productForBarcode(state.products, barcode);
    if (!item?.stock) {
      // Put it in the search box: online, another location may have it.
      byId('search').value = item ? item.name : barcode;
      searchZoho();
      renderCheckout();
      if (item) throw new Error(item.name + ' is out of stock at the stall.');
      if (!state.products.length) throw new Error(noSavedProducts());
      throw new Error('Barcode ' + barcode + ' is not registered to any product. Search by name or scan the label, and ask the admin to add this barcode under Stall stock.');
    }
    const quantity = addToCart(item);
    byId('notice').textContent = item.name + ' added. Quantity in cart: ' + quantity + '.';
  });
}

function addFromLocation(item, location) {
  const fromStall = cart.has(item.sku) && !cartSources.has(item.sku);
  if (fromStall) throw new Error(item.name + ' is already in the bill from the stall.');
  const next = (cart.get(item.sku) ?? 0) + 1;
  if (next > location.stock) throw new Error('No more stock of ' + item.name + ' at ' + location.name + '.');
  cartSources.set(item.sku, { sku: item.sku, name: item.name, price: item.price, zoho: item.zoho, barcode: item.barcode,
    stock: location.stock, location: location.id, locationName: location.name });
  cart.set(item.sku, next);
  renderCheckout();
  return next;
}

// Where a Zoho search result sells from: the stall if it has it, otherwise the location with the most stock.
function zohoSource(item) {
  const stall = state.products.find(product => product.sku === item.sku);
  const inBill = cartSources.get(item.sku);
  if (inBill) return { location: item.locations.find(loc => loc.id === inBill.location) ?? { id: inBill.location, name: inBill.locationName, stock: inBill.stock } };
  if (stall && (stall.stock > 0 || cart.has(item.sku))) return { stall };
  const best = item.locations.filter(loc => !loc.stall && loc.stock > 0).sort((a, b) => b.stock - a.stock)[0];
  return best ? { location: best } : {};
}

function addZohoResult(item) {
  const source = zohoSource(item);
  if (source.stall) return addToCart(source.stall);
  if (source.location) return addFromLocation(item, source.location);
  throw new Error('No stock of ' + item.name + ' at any location.');
}

const onList = () => !!state?.lists?.length && !state.office;
function searchZoho() {
  clearTimeout(zohoSearchTimer);
  const query = byId('search').value.trim();
  // A stall list is complete on the device: nothing outside it may be sold.
  if (!zohoMode || onList() || query.length < 2) {
    zohoSearch = { query: '', items: null, error: '' };
    return;
  }
  if (query === zohoSearch.query && zohoSearch.items) return;
  zohoSearch = { query, items: null, error: navigator.onLine ? '' : 'No internet. Searching the products ' + savedWhen() + '.' };
  if (!navigator.onLine) return;
  zohoSearchTimer = setTimeout(async function load(again = true) {
    try {
      const result = await api('zoho/search?' + new URLSearchParams({ q: query }), undefined, CHECK_TIME);
      if (byId('search').value.trim() !== query) return;
      zohoSearch = { query, items: result.items, error: '' };
      renderCheckout();
      // Some stock figures were older than ten minutes and are being re-read: show the fresh numbers.
      if (result.refreshing && again) zohoSearchTimer = setTimeout(() => load(false), 4000);
    } catch (error) {
      if (byId('search').value.trim() !== query) return;
      zohoSearch = { query, items: null, error: error.message + ' Searching the products ' + savedWhen() + '.' };
      renderCheckout();
    }
  }, 300);
}

// Coloured product types, worked out from the name; anything else simply has no type.
const productTypes = [
  [/essential oil/i, 'Essential oil', 'violet'], [/hair|shampoo/i, 'Hair care', 'brown'], [/infusion|\btea\b(?! tree)(?!.*wash)/i, 'Infusion', 'rose'],
  [/bath/i, 'Bath', 'blue'], [/face|toner|lotion|body/i, 'Skin care', 'green'], [/\boil\b/i, 'Carrier oil', 'gold'],
];

function tileTop(item, note, low) {
  const top = element('span', undefined, 'tile-top');
  const type = productTypes.find(([pattern]) => pattern.test(item.name));
  if (type) top.append(element('span', type[1], 'type ' + type[2]));
  top.append(element('small', note, low ? 'low' : undefined));
  return top;
}

function tileBottom(item) {
  const bottom = element('span', undefined, 'tile-bottom');
  bottom.append(element('span', money(item.price), 'price'));
  const inCart = cart.get(item.sku);
  if (inCart) bottom.append(element('span', inCart + ' in bill', 'in-bill'));
  return bottom;
}

function zohoTile(item) {
  const source = zohoSource(item);
  const inCart = cart.get(item.sku) ?? 0;
  const tile = button('', () => addZohoResult(item));
  tile.className = 'product zoho-product';
  const available = source.stall ? source.stall.stock : source.location?.stock ?? 0;
  tile.disabled = available <= inCart;
  const stock = item.locations.length
    ? item.locations.map(loc => loc.name + ' ' + loc.stock).join(' · ')
    : 'No stock at any location';
  const from = source.stall ? 'Sells from the stall' : source.location ? 'Sells from ' + source.location.name : 'Out of stock';
  tile.append(tileTop(item, available ? available + ' left' : 'Out of stock', available < 3), element('strong', item.name), element('small', item.sku),
    element('small', stock, 'locations'), element('small', from, source.location ? 'elsewhere' : undefined), tileBottom(item));
  return tile;
}

function renderCheckout() {
  const search = byId('search').value.trim().toLowerCase();
  if (zohoSearch.items && search.length >= 2 && zohoSearch.query.toLowerCase() === search) {
    byId('products').replaceChildren(...zohoSearch.items.map(zohoTile));
    if (!zohoSearch.items.length) byId('products').append(element('p', 'No product in Zoho matches “' + zohoSearch.query + '”.'));
    renderBill();
    return;
  }
  const products = search ? searchProducts(state.products, search) : state.products.filter(item => item.listed !== false);
  byId('products').replaceChildren(...products.map(item => {
    const tile = button('', () => addToCart(item));
    tile.className = 'product';
    tile.disabled = item.stock <= (cart.get(item.sku) ?? 0);
    tile.append(tileTop(item, item.stock > 0 ? item.stock + ' left' : 'Out of stock', item.stock < 3), element('strong', item.name), element('small', item.sku), tileBottom(item));
    return tile;
  }));
  if (!products.length) byId('products').append(element('p', onList() && !state.list ? 'Choose the stall you are selling at, above.'
    : zohoMode && !state.products.length ? noSavedProducts()
    : search ? 'No product matches “' + byId('search').value.trim() + '”' + (onList() ? ' on this stall list.' : '.') : zohoMode ? noStallStock() : 'Add products under Stall stock to start.'));
  else if (search && products.every(item => !item.stock)) byId('products').prepend(element('p', onList() ? 'Found, but none is left on this stall list.' : 'Found, but out of stock at the stall.', 'search-status low'));
  if (zohoMode && !onList() && search.length >= 2) byId('products').prepend(element('p', zohoSearch.error || 'Searching Zoho…', 'search-status'));
  renderBill();
}

/** The rows of the bill. In "Each item" every row has its own discount. */
function renderCart() {
  const box = byId('cart');
  // While a discount is being typed, the regular refresh must not take the keyboard away.
  const drawn = JSON.stringify([discountScope, ...cart]);
  if (drawn === box.dataset.drawn && box.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return;
  box.dataset.drawn = drawn;
  billRows.clear();
  box.replaceChildren(...Array.from(cart, ([sku, quantity]) => {
    const item = billItem(sku);
    const row = element('div', undefined, 'cart-line');
    const controls = element('div', undefined, 'stepper');
    const decrease = button('−', () => {
      if (quantity === 1) {
        cart.delete(sku);
        cartSources.delete(sku);
        itemDiscounts.delete(sku);
      } else cart.set(sku, quantity - 1);
      renderCheckout();
    });
    decrease.setAttribute('aria-label', 'Remove one ' + item.name);
    const increase = button('+', () => {
      cart.set(sku, quantity + 1);
      renderCheckout();
    });
    increase.setAttribute('aria-label', 'Add one ' + item.name);
    increase.disabled = quantity >= item.stock;
    controls.append(decrease, element('span', String(quantity)), increase);
    const label = element('div');
    label.append(element('strong', item.name), element('small', money(item.price) + ' each' + (item.locationName ? ' · from ' + item.locationName : '')));
    const amount = element('span', undefined, 'amount');
    row.append(label, controls, amount);
    const parts = { amount };
    if (discountScope === 'item') {
      const own = itemDiscounts.get(sku) ?? { unit: discountUnit, value: '0' };
      itemDiscounts.set(sku, own);
      const units = element('span', undefined, 'segments units');
      units.setAttribute('role', 'group');
      units.setAttribute('aria-label', 'Discount on ' + item.name + ' in');
      const input = element('input');
      input.inputMode = 'decimal';
      input.autocomplete = 'off';
      input.value = own.value;
      input.setAttribute('aria-label', 'Discount on ' + item.name);
      input.addEventListener('focus', () => input.select());
      input.addEventListener('input', () => { own.value = input.value; renderBill(); });
      for (const unit of ['₹', '%']) {
        const choice = element('button', unit);
        choice.type = 'button';
        choice.setAttribute('aria-label', unit === '%' ? 'Percent' : 'Rupees');
        choice.addEventListener('click', () => {
          own.unit = discountUnit = unit; // the next product starts with the same one
          input.focus();
          renderBill();
        });
        units.append(choice);
      }
      const off = element('span', undefined, 'off');
      const line = element('div', undefined, 'item-discount');
      const fields = element('span', undefined, 'discount');
      fields.append(units, input);
      line.append(off, fields);
      row.append(line);
      Object.assign(parts, { off, units });
    }
    billRows.set(sku, parts);
    return row;
  }));
  // A long bill scrolls: show the product that was just added.
  if (cart.size > billLines) box.scrollTop = box.scrollHeight;
  billLines = cart.size;
  if (!cart.size) box.append(element('p', 'No products yet. Tap a product or scan it to add it.', 'empty'));
}
const billItem = sku => cartSources.get(sku) ?? state.products.find(product => product.sku === sku);

/** What the bill comes to with the discounts now typed. "discount" is what addSale takes; undefined while it is not valid. */
function billFigures() {
  const limit = role === 'cashier' ? state.maxDiscount ?? 100 : 100;
  const lines = Array.from(cart, ([sku, quantity]) => ({ sku, name: billItem(sku).name, gross: billItem(sku).price * quantity }));
  const subtotal = lines.reduce((sum, line) => sum + line.gross, 0);
  const work = (value, unit, gross) => {
    let off;
    try { off = billDiscount(value, unit, gross); } catch { return { problem: unit === '%' ? 'Enter 0 to 100%' : 'Enter an amount' }; }
    if (off > gross) return { problem: 'More than the price' };
    return { off, tooMuch: off * 100 > gross * limit };
  };
  if (discountScope === 'bill') {
    const { off, problem, tooMuch } = work(bill.elements.discount.value, discountUnit, subtotal);
    return { subtotal, limit, lines, off, problem, tooMuch, discount: off };
  }
  for (const line of lines) Object.assign(line, work(itemDiscounts.get(line.sku).value, itemDiscounts.get(line.sku).unit, line.gross));
  const valid = lines.every(line => !line.problem);
  return { subtotal, limit, lines, problem: !valid, tooMuch: lines.some(line => line.tooMuch),
    off: valid ? lines.reduce((sum, line) => sum + line.off, 0) : undefined, discount: valid ? new Map(lines.map(line => [line.sku, line.off])) : undefined };
}

/** With "Split": the cash part as typed and the rest by UPI or card. */
function splitFigures(total) {
  if (bill.elements.payment.value !== 'Split' || total === undefined) return { text: '' };
  const rest = bill.elements.splitRest.value;
  let cash;
  try { cash = paise(bill.elements.splitCash.value || '0'); } catch { return { problem: true, text: 'Enter the cash part as an amount.' }; }
  if (cash <= 0 || cash >= total) return { problem: true, text: 'Enter the cash part: more than ₹0 and less than ' + money(total) + '.' };
  return { split: { Cash: cash, [rest]: total - cash }, text: money(total - cash) + ' by ' + rest + '.' };
}

function renderBill() {
  renderCart();
  const { subtotal, limit, lines, off, problem, tooMuch } = billFigures();
  const press = (group, value) => { for (const choice of group.children) choice.setAttribute('aria-pressed', String((choice.dataset.value ?? choice.textContent) === value)); };
  for (const line of lines) {
    const row = billRows.get(line.sku);
    row.amount.replaceChildren(...(line.off ? [element('s', money(line.gross)), ' '] : []), money(line.gross - (line.off ?? 0)));
    if (!row.off) continue;
    press(row.units, itemDiscounts.get(line.sku).unit);
    row.off.textContent = line.problem ?? (line.off ? money(line.off) + ' off' : 'Discount');
    row.off.classList.toggle('low', !!line.problem || !!line.tooMuch);
  }
  press(byId('discount-scope'), discountScope);
  press(byId('discount-unit'), discountUnit);
  byId('bill-discount').hidden = discountScope !== 'bill';
  byId('item-discount').hidden = discountScope !== 'item';
  byId('discount-amount').textContent = discountScope === 'bill' ? problem ?? (off ? money(off) + ' off' : '') : '';
  byId('discount-amount').classList.toggle('low', !!problem);
  byId('item-discount-total').textContent = off === undefined ? '—' : money(off) + ' off';
  byId('discount-limit').textContent = tooMuch ? 'Cashiers can give a discount of up to ' + limit + '%' + (discountScope === 'item' ? ' on an item.' : '.') : '';
  byId('subtotal').textContent = money(subtotal);
  byId('total').textContent = off === undefined ? '—' : money(subtotal - off);
  const split = splitFigures(off === undefined ? undefined : subtotal - off);
  byId('split-rest').textContent = split.text;
  byId('split-rest').classList.toggle('low', !!split.problem);
  bill.querySelector('[type=submit]').disabled = !cart.size || !!problem || tooMuch || !!split.problem;
  byId('hold-bill').disabled = !cart.size;
  const units = [...cart.values()].reduce((sum, quantity) => sum + quantity, 0);
  byId('view-bill').hidden = !units;
  byId('view-bill-count').textContent = units + (units === 1 ? ' item' : ' items');
  byId('view-bill-total').textContent = byId('total').textContent;
}
// On phones the bill is below the products: a bar leads to it while it is out of sight.
new IntersectionObserver(([entry]) => byId('view-bill').classList.toggle('away', entry.isIntersecting), { rootMargin: '0px 0px -80px' }).observe(bill);
byId('view-bill').addEventListener('click', () => bill.scrollIntoView({ block: 'start' }));

function noSavedProducts() {
  if (state.zohoHealth?.state === 'paused') return 'No products yet: Zoho sync is paused. The admin can resume it under Zoho sync.';
  if (state.zohoHealth && !state.zohoHealth.ready) return 'The products have not been read from Zoho yet. They show here as soon as they are.';
  return 'No products are saved on this device yet. Connect to the internet and use Prepare for offline.';
}
const clock = time => new Date(time).toLocaleString('en-IN', date(time) === date(Date.now()) ? { timeStyle: 'short' } : { dateStyle: 'medium', timeStyle: 'short' });
const savedWhen = () => state.savedAt ? 'saved on this device at ' + clock(state.savedAt) : 'saved on this device';

function noStallStock() {
  return zohoTransfers ? 'No stock at the stall yet. The admin can send stock under Move stock.'
    : 'No stock at the stall yet. Move stock to the stall location in Zoho Books; it shows here within 30 minutes.';
}

function updateTabs() {
  for (const tab of document.querySelectorAll('[data-admin]')) tab.hidden = role !== 'admin' || (tab.hasAttribute('data-zoho') && !zohoMode) || (tab.hasAttribute('data-transfers') && !zohoTransfers);
  for (const tab of document.querySelectorAll('nav [data-zoho]:not([data-admin])')) tab.hidden = !role || !zohoMode;
  for (const node of document.querySelectorAll('[data-admin-only]')) node.hidden = role !== 'admin';
  byId('zoho-attention').textContent = zohoAttention || '';
  const current = document.querySelector('nav button[aria-pressed=true]');
  if (current?.hidden) selectView('checkout');
}

function renderZohoStock() {
  const listed = state.products.filter(item => item.listed !== false);
  const others = state.products.filter(item => item.listed === false);
  byId('catalog-status').textContent = listed.length + (onList() ? ' products on the stall list ' + state.lists.find(list => list.id === state.list)?.name : ' products at the stall location');
  const row = item => {
    const line = element('article', undefined, 'stock-line');
    const label = element('div');
    label.append(element('strong', item.name), element('small', item.sku));
    line.append(label, element('span', money(item.price), 'amount'), element('span', item.stock + ' left', item.stock < 3 ? 'count low' : 'count'));
    if (role === 'admin') {
      const form = element('form', undefined, 'controls');
      const input = element('input');
      input.value = item.barcode ?? '';
      input.maxLength = 80;
      input.placeholder = 'Barcode';
      input.setAttribute('aria-label', 'Barcode for ' + item.name);
      form.append(input, element('button', 'Save barcode'));
      form.addEventListener('submit', event => {
        event.preventDefault();
        run(async () => {
          await api('zoho', { action: 'barcode', itemId: item.zoho, barcode: input.value });
          byId('notice').textContent = 'Barcode saved for ' + item.name + '. It applies on every device.';
          await syncRegister();
        });
      });
      line.append(form);
    } else {
      line.append(element('small', item.barcode ? 'Barcode ' + item.barcode : 'No barcode'));
    }
    return line;
  };
  // Typing a barcode must not be interrupted by the regular refresh.
  if (byId('zoho-list').contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return;
  const open = byId('zoho-list').querySelector('details')?.open;
  byId('zoho-list').replaceChildren(...listed.map(row));
  if (!listed.length) byId('zoho-list').append(element('p', state.products.length ? noStallStock() : noSavedProducts()));
  if (others.length) {
    const more = element('details');
    more.open = !!open;
    more.append(element('summary', 'Out of stock at the stall (' + others.length + ')'), ...others.map(row));
    byId('zoho-list').append(more);
  }
}

const zohoStates = {
  pending: 'Waiting to send to Zoho', retrying: 'Waiting to send to Zoho (retrying)', invoiced: 'Sending to Zoho',
  listed: 'Invoiced when the stall is closed', day: 'Invoiced at the end of the day', skipped: 'Returned before it was invoiced', paid: 'In Zoho', review: 'Zoho: check total', error: 'Zoho: needs attention',
};
function zohoLabel(sale) {
  if (!sale.zoho) return zohoMode ? 'Waiting to send to Zoho' : '';
  return sale.zoho.state === 'paid' ? 'Zoho ' + sale.zoho.invoice : zohoStates[sale.zoho.state] ?? sale.zoho.state;
}

async function loadZoho() {
  if (role !== 'admin') return;
  let report;
  try {
    report = await api('zoho');
  } catch (error) {
    if (error.status === 401 || error.status === 403) await signedOut();
    throw error;
  }
  if (!report.connected) return;
  const cards = [['Sent to Zoho', report.posted], ['Waiting to send', report.waiting], ['Needs attention', report.attention]];
  byId('zoho-summary').replaceChildren(...cards.map(([label, value]) => {
    const card = element('div');
    card.append(element('small', label), element('h3', String(value)));
    return card;
  }));
  zohoPaused = report.paused;
  byId('pause-zoho').hidden = false;
  byId('pause-zoho').textContent = zohoPaused ? 'Resume Zoho sync' : 'Pause Zoho sync';
  byId('zoho-catalog').textContent = zohoPaused ? 'Zoho sync is paused. You can keep selling; sales wait here and are sent when you resume. Changes made in Zoho do not show in the POS until then.'
    : report.catalogError ? 'Could not read Zoho stock: ' + report.catalogError
    : report.refreshing ? 'Reading stock from Zoho…'
    : report.catalog ? 'Stall stock last read from Zoho ' + new Date(report.catalog).toLocaleString('en-IN') : 'Stall stock not read yet.';
  byId('zoho-problems').replaceChildren(...report.problems.map(problem => {
    const row = element('article', undefined, 'row');
    const label = element('div');
    label.append(element('strong', money(problem.total) + ' · ' + problem.cashier + ' · ' + new Date(problem.time).toLocaleString('en-IN')),
      element('p', problem.message ?? 'Unknown problem.'), element('small', 'Receipt ' + receiptNumber({ id: problem.saleId }) + (problem.invoice ? ' · Zoho ' + problem.invoice : '')));
    const controls = element('div', undefined, 'controls');
    if (problem.state === 'review') controls.append(button('Mark as checked', async () => { await api('zoho', { action: 'checked', saleId: problem.saleId }); await loadZoho(); }));
    else controls.append(button('Entered by hand', async () => { if (!confirm('Mark this sale as entered in Zoho by hand? The POS will not send it.')) return; await api('zoho', { action: 'checked', saleId: problem.saleId }); await loadZoho(); }), button('Try again', async () => { await api('zoho', { action: 'retry', saleId: problem.saleId }); byId('notice').textContent = 'Sending again to Zoho.'; await loadZoho(); }));
    row.append(label, controls);
    return row;
  }));
  if (!report.problems.length) byId('zoho-problems').append(element('p', 'Nothing needs attention.'));
  byId('zoho-refunds').replaceChildren(...report.refunds.map(refund => {
    const row = element('article', undefined, 'row');
    const label = element('div');
    label.append(element('strong', 'Refund ' + money(refund.total) + (refund.invoice ? ' · invoice ' + refund.invoice : '')),
      element('small', refund.items.map(line => line.quantity + ' × ' + line.name).join(', ') + (refund.restock ? ' · return to stall stock' : ' · not restocked')));
    row.append(label, button('Entered in Zoho', async () => { await api('zoho', { action: 'refund-entered', refundId: refund.id }); await loadZoho(); }));
    return row;
  }));
  if (!report.refunds.length) byId('zoho-refunds').append(element('p', 'No refunds to enter.'));
}

function renderStock() {
  byId('zoho-stock').hidden = !zohoMode;
  byId('manual-stock').hidden = zohoMode;
  if (zohoMode) return renderZohoStock();
  const admin = role === 'admin';
  byId('product-banners').hidden = !admin;
  if (!admin) for (const id of ['add-product', 'import-products']) openProductForm(id, false);
  byId('stock-about').textContent = sharedMode ? 'Every device shares these products, prices and stock. Sales take units off, and a return you restock puts them back.'
    : state.products.length ? 'These products are only on this device. ' + (admin ? 'Add or upload one to share the whole list with every device.' : 'The admin can share them with every device.')
    : admin ? 'Add your products here. Every device then shows the same list and stock.' : 'The admin has not added any products yet.';
  if (byId('stock-list').contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return; // keep what is being typed
  byId('stock-list').replaceChildren(...state.products.map(item => {
    const row = element('article', undefined, 'stock-line');
    const form = element('form', undefined, 'controls');
    const quantity = element('input');
    quantity.type = 'number';
    quantity.min = '-1000000';
    quantity.max = '1000000';
    quantity.required = true;
    quantity.placeholder = '+ / −';
    quantity.setAttribute('aria-label', 'Units moved for ' + item.name);
    const submit = element('button', 'Move units');
    form.append(quantity, submit);
    form.addEventListener('submit', event => {
      event.preventDefault();
      const delta = quantity.valueAsNumber;
      run(async () => {
        if (sharedMode) {
          if (!Number.isSafeInteger(delta) || !delta) throw new Error('Enter how many units to add, or a minus number to take away.');
          await changeProducts({ action: 'move', id: crypto.randomUUID(), sku: item.sku, delta });
          quantity.value = '';
          byId('notice').textContent = item.name + ': stock updated.';
          return;
        }
        await update(data => {
          const product = data.products.find(record => record.sku === item.sku);
          if (!Number.isSafeInteger(delta) || !delta || product.stock + delta < 0 || product.stock + delta > 1000000) {
            throw new Error('Enter a nonzero transfer that keeps stock between 0 and 1,000,000 units.');
          }
          product.stock += delta;
          data.movements.push({ ...identity(), sku: product.sku, delta });
        });
        byId('notice').textContent = 'Local stall stock updated.';
      });
    });
    const label = element('div');
    label.append(element('strong', item.name), element('small', item.sku));
    row.append(label, element('span', money(item.price), 'amount'), element('span', item.stock + ' left', item.stock < 3 ? 'count low' : 'count'));
    if (!sharedMode) row.append(form);
    else if (admin) {
      const more = element('div', undefined, 'controls product-actions');
      more.append(button('Edit', () => editProduct(item)), button('Remove', async () => {
        if (!confirm('Take ' + item.name + ' off the product list? Past sales stay in the reports.')) return;
        await changeProducts({ action: 'remove', sku: item.sku });
        byId('notice').textContent = item.name + ' removed.';
      }));
      form.append(more);
      row.append(form);
    }
    return row;
  }));
}

function openProductForm(id, open) {
  byId(id).hidden = !open;
  byId(id === 'add-product' ? 'show-add-product' : 'show-import').setAttribute('aria-expanded', String(open));
}
/** Saves a change of the shared list, then shows what the server has. */
async function changeProducts(body) {
  await api('products', body);
  await syncRegister();
}
/** The first product on the server makes the list shared: what was typed into this device goes with it, so nothing is lost. */
async function addProducts(products, action) {
  const own = sharedMode ? [] : state.products.filter(item => !item.zoho && !products.some(entry => entry.sku.toLowerCase() === item.sku.toLowerCase()))
    .map(({ name, sku, barcode, price, stock }) => ({ name, sku, barcode: barcode ?? '', price, stock: Math.max(stock, 0) }));
  if (own.length && state.pending?.length) throw new Error('Some sales are still waiting on this device. Connect to the internet until they are sent, then try again.');
  await changeProducts({ action: own.length ? 'import' : action, products: [...own, ...products] });
}
let editing;
function editProduct(item) {
  editing = item.sku;
  const form = byId('add-product');
  const { name, sku, barcode, price, stock } = form.elements;
  name.value = item.name;
  sku.value = item.sku;
  sku.readOnly = true;
  barcode.value = item.barcode ?? '';
  price.value = (item.price / 100).toFixed(2);
  stock.value = '';
  stock.required = false;
  stock.closest('label').hidden = true;
  form.querySelector('[type=submit]').textContent = 'Save ' + item.name;
  openProductForm('import-products', false);
  openProductForm('add-product', true);
  form.scrollIntoView({ block: 'center' });
  name.focus();
}
function endEdit() {
  editing = undefined;
  const form = byId('add-product');
  form.reset();
  form.elements.sku.readOnly = false;
  form.elements.stock.required = true;
  form.elements.stock.closest('label').hidden = false;
  form.querySelector('[type=submit]').textContent = 'Add product';
}

function entries(cashierFilter = byId('report-cashier').value) {
  return dashboardSales.flatMap(sale => [
    { ...sale, type: 'Sale', reference: receiptNumber(sale), cashier: cashierOf(sale), paid: paidBy(sale) },
    // A return counts against the cashier who made the original sale, and against the ways it was paid.
    ...sale.returns.map(refund => ({ ...refund, total: -refund.total, type: 'Return', reference: receiptNumber(sale), payment: sale.payment, cashier: cashierOf(sale),
      paid: paidBy(sale, refund.total).map(([method, amount]) => [method, -amount]) })),
  ]).filter(entry => date(entry.time) === byId('report-date').value)
    .filter(entry => !cashierFilter || entry.cashier.id === cashierFilter)
    .sort((a, b) => b.time.localeCompare(a.time));
}

function renderCashierFilter(all) {
  const select = byId('report-cashier');
  const chosen = select.value;
  const names = new Map(cashierList.map(cashier => [cashier.id, cashier.name]));
  for (const entry of all) names.set(entry.cashier.id, entry.cashier.name);
  const options = [...names].sort((a, b) => a[1].localeCompare(b[1]));
  select.replaceChildren(new Option('All cashiers', ''), ...options.map(([id, name]) => new Option(name, id)));
  select.value = names.has(chosen) ? chosen : '';
}

function renderCashierTotals(all) {
  const groups = new Map();
  for (const entry of all) {
    const group = groups.get(entry.cashier.id) ?? { name: entry.cashier.name, count: 0, gross: 0, refunds: 0, Cash: 0, UPI: 0, Card: 0 };
    if (entry.type === 'Sale') { group.count++; group.gross += entry.total; } else group.refunds -= entry.total;
    for (const [method, amount] of entry.paid) group[method] += amount;
    groups.set(entry.cashier.id, group);
  }
  const rows = [...groups.values()].sort((a, b) => (b.gross - b.refunds) - (a.gross - a.refunds));
  byId('cashier-totals').tBodies[0].replaceChildren(...rows.map(group => {
    const row = element('tr');
    for (const value of [group.name, String(group.count), money(group.gross), money(group.refunds), money(group.gross - group.refunds), money(group.Cash), money(group.UPI), money(group.Card)]) {
      row.append(element('td', value));
    }
    return row;
  }));
  if (!rows.length) {
    const cell = element('td', 'No sales on this date.');
    cell.colSpan = 8;
    const row = element('tr');
    row.append(cell);
    byId('cashier-totals').tBodies[0].append(row);
  }
}

function renderSales() {
  const all = entries('');
  renderCashierFilter(all);
  renderCashierTotals(all);
  const daily = entries();
  const totals = ['Cash', 'UPI', 'Card'].map(method => [method, daily.flatMap(entry => entry.paid).filter(([way]) => way === method).reduce((sum, [, amount]) => sum + amount, 0)]);
  totals.unshift(['Net sales', totals.reduce((sum, [, value]) => sum + value, 0)]);
  byId('summary').replaceChildren(...totals.map(([label, value]) => {
    const card = element('div');
    card.append(element('small', label), element('h3', money(value)));
    return card;
  }));
  byId('history').replaceChildren(...daily.map(entry => {
    const row = element('article', undefined, 'sale-line');
    const zohoText = entry.type === 'Sale' ? zohoLabel(entry) : '';
    const label = element('div');
    const time = new Date(entry.time).toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit' });
    label.append(element('strong', entry.type + ' · ' + payText(entry) + ' · ' + entry.cashier.name), element('small', time + (entry.customer ? ' · ' + customerText(entry) : '') + (zohoText ? ' · ' + zohoText : '')), element('small', entry.reference, 'reference'));
    if (entry.type === 'Sale' && entry.uploadedBy) label.append(element('small', 'Uploaded by ' + entry.uploadedBy));
    if (entry.type === 'Sale' && entry.flags) label.append(element('small', 'Check: ' + entry.flags.join('. ') + '.', 'low'));
    row.append(label, element('span', money(entry.total), entry.total < 0 ? 'amount low' : 'amount'));
    if (entry.type === 'Sale') row.append(button('Show receipt', () => receipt(entry, true)));
    return row;
  }));
  if (!daily.length) byId('history').append(element('p', 'No transactions on this date.'));
}

/** "Cash", or "Split (Cash ₹100.00, UPI ₹250.00)" for a dashboard row. */
function payText(entry) {
  return entry.paid.length > 1 ? 'Split (' + entry.paid.map(([method, amount]) => method + ' ' + money(Math.abs(amount))).join(', ') + ')' : entry.payment;
}
/** "Cash", or "Cash ₹100.00 + UPI ₹250.00". */
function paidText(sale) {
  const paid = paidBy(sale);
  return paid.length > 1 ? paid.map(([method, amount]) => method + ' ' + money(amount)).join(' + ') : sale.payment;
}

function customerText(sale) {
  return ['name', 'phone', 'email'].map(key => sale.customer?.[key]).filter(Boolean).join(' · ');
}

function receipt(sale, allowReturn = false) {
  const panel = byId('receipt');
  panel.replaceChildren(element('h2', shop().business || 'StallMate'), element('p', (sale.office ? 'Payment receipt · ' : 'Stall payment receipt · ') + date(sale.time)), element('small', receiptNumber(sale)));
  const line = (label, amount, className = '') => {
    const row = element('div', undefined, 'receipt-line ' + className);
    row.append(element('span', label), element('span', money(amount)));
    return row;
  };
  const lines = element('div', undefined, 'receipt-lines');
  for (const item of sale.items) {
    lines.append(line(item.quantity + ' × ' + item.name + (item.locationName ? ' (from ' + item.locationName + ')' : ''), item.price * item.quantity));
    if (item.discount) lines.append(line('Discount', -item.discount, 'own-discount'));
  }
  panel.append(lines);
  if (sale.discount) panel.append(line(sale.items.some(item => item.discount) ? 'Total discount' : 'Discount', -sale.discount));
  panel.append(line(sale.split ? 'Total paid' : 'Paid by ' + sale.payment, sale.total, 'paid'));
  if (sale.split) for (const [method, amount] of paidBy(sale)) panel.append(line(method, amount, 'own-discount'));
  panel.append( element('p', 'Served by ' + cashierOf(sale).name));
  if (sale.customer) panel.append(element('p', 'Customer: ' + customerText(sale)));
  if (sale.returns?.length) panel.append(line('Refunded', sale.returns.reduce((sum, refund) => sum + refund.total, 0)));
  if (sale.office) {
    const invoice = element('p', 'Zoho invoice: being made…', 'invoice-number');
    panel.append(invoice);
    void showInvoice(sale.id, invoice);
  }
  panel.append(element('p', 'Payment receipt only. Tax invoice is issued separately if applicable.', 'fine'));
  if (allowReturn && role === 'admin' && sale.items.some(item => sale.returns.flatMap(refund => refund.items).filter(line => line.sku === item.sku).reduce((sum, line) => sum + line.quantity, 0) < item.quantity)) {
    const action = button('Record a return', () => startReturn(sale));
    action.className = 'no-print';
    panel.append(action);
  }
  byId('receipt-dialog').showModal();
}

/** Fills in the invoice number of an office sale on its open receipt, as soon as Zoho has given one. */
async function showInvoice(id, node) {
  for (let tries = 0; tries < 20 && node.isConnected; tries++) {
    if (tries) await new Promise(resolve => setTimeout(resolve, 1500));
    let found = {};
    try { found = await api('invoice?' + new URLSearchParams({ sale: id })); } catch { /* offline, or not uploaded yet */ }
    if (found.invoice) {
      node.textContent = 'Zoho invoice: ' + found.invoice;
      return;
    }
    if (found.paused) node.textContent = 'Zoho invoice: waiting, because Zoho sync is paused';
    else if (found.state === 'error') node.textContent = 'Zoho invoice: not accepted by Zoho. The admin can see why under Zoho sync';
    else if (tries > 5) node.textContent = 'Zoho invoice: waiting for Zoho. It is made as soon as Zoho answers';
  }
}

function startReturn(sale) {
  if (role !== 'admin') return;
  returnSaleId = sale.id;
  refundId = crypto.randomUUID();
  byId('receipt-dialog').close();
  byId('return-form').reset();
  byId('return-lines').replaceChildren(...sale.items.flatMap(item => {
    const returned = sale.returns.flatMap(refund => refund.items).filter(line => line.sku === item.sku).reduce((sum, line) => sum + line.quantity, 0);
    if (returned === item.quantity) return [];
    const label = element('label', item.name + ' · up to ' + (item.quantity - returned));
    const input = element('input');
    input.type = 'number';
    input.min = '0';
    input.max = String(item.quantity - returned);
    input.value = '0';
    input.dataset.sku = item.sku;
    label.append(input);
    return [label];
  }));
  byId('return-dialog').showModal();
}

const updates = new BroadcastChannel(place);
async function refresh() {
  state = await transaction();
  sharedMode = !!state.shared && !state.zoho;
  showBusiness();
  // A product that left the stock being sold from cannot stay in the bill.
  for (const sku of cart.keys()) if (!billItem(sku)) { cart.delete(sku); itemDiscounts.delete(sku); }
  if (zohoMode !== !!state.zoho || zohoTransfers !== !!state.transfers) {
    zohoMode = !!state.zoho;
    zohoTransfers = !!state.transfers;
    updateTabs();
  }
  updateTabs();
  renderCheckout();
  renderSellFrom();
  renderStock();
  renderRefused();
  renderHeld();
  renderConnection();
}
function renderSellFrom() {
  const box = byId('sell-from');
  const select = box.querySelector('select');
  const office = !!state.office && zohoMode;
  byId('sell-title').textContent = office ? 'Office sale' : 'Products';
  byId('office-note').hidden = !office;
  byId('record-sale').textContent = office ? 'Make invoice' : 'Record sale';
  box.hidden = !zohoMode || !onList();
  const options = [...(state.list ? [] : [['Choose a stall', '']]), ...(state.lists ?? []).map(list => [list.name + (list.locationName ? ' · ' + list.locationName + ' stock' : ''), list.id])];
  const drawn = JSON.stringify(options);
  if (drawn !== box.dataset.drawn) {
    select.replaceChildren(...options.map(([label, value]) => new Option(label, value)));
    box.dataset.drawn = drawn;
  }
  select.value = state.list ?? '';
}
/** Changes what is sold from. A bill can only hold products of one stock, so it is emptied. Returns false when the seller says no. */
async function sellFrom(change) {
  if (cart.size && !confirm('The bill on the screen is emptied when you change what you sell from. Continue?')) {
    renderSellFrom();
    return false;
  }
  cart.clear();
  cartSources.clear();
  itemDiscounts.clear();
  byId('search').value = '';
  await update(change);
  searchZoho();
  void syncRegister();
  return true;
}
byId('sell-from').querySelector('select').addEventListener('change', event => run(async () => {
  const choice = event.target.value;
  await sellFrom(data => useStock(data, choice || undefined));
}));
function renderRefused() {
  const refused = state.pending?.filter(sale => sale.refused) ?? [];
  byId('refused').hidden = !refused.length;
  byId('refused-list').replaceChildren(...refused.map(sale => {
    const row = element('article', undefined, 'row');
    const label = element('div');
    label.append(element('strong', money(sale.total) + ' · ' + paidText(sale) + ' · ' + new Date(sale.time).toLocaleString('en-IN')),
      element('small', sale.items.map(item => item.quantity + ' × ' + item.name).join(', ')), element('small', receiptNumber(sale), 'reference'), element('small', sale.refused, 'low'));
    const controls = element('div', undefined, 'controls');
    controls.append(button('Try again', async () => {
      await update(data => { for (const item of data.pending) if (item.id === sale.id) delete item.refused; });
      await syncRegister();
    }));
    if (role === 'admin') controls.append(button('Remove', async () => {
      if (!confirm('Remove this sale from the device? It will not be in the sales records. Write it down first.')) return;
      await update(data => { data.pending = data.pending.filter(item => item.id !== sale.id); });
    }));
    row.append(label, controls);
    return row;
  }));
}
async function update(change) {
  await transaction(change);
  updates.postMessage('changed');
  await refresh();
}
updates.onmessage = () => run(refresh);

// On phones the sidebar slides in from the Menu button; on wider screens it is always shown.
function setMenu(open) {
  byId('sidebar').classList.toggle('open', open);
  byId('menu-backdrop').hidden = !open;
  byId('menu').setAttribute('aria-expanded', String(open));
}
byId('menu').addEventListener('click', () => {
  setMenu(true);
  document.querySelector('nav button[aria-pressed=true]')?.focus();
});
byId('menu-backdrop').addEventListener('click', () => setMenu(false));
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || !byId('sidebar').classList.contains('open')) return;
  setMenu(false);
  byId('menu').focus();
});

for (const tab of document.querySelectorAll('nav button')) {
  tab.addEventListener('click', () => run(async () => {
    if (tab.hasAttribute('data-admin') && role !== 'admin') return;
    await openView(tab.dataset.view);
  }));
}
/** A shop of other companies: its owner is asked to accept new terms after signing in. Cashiers, and our own shop, never see it. */
async function askTerms() {
  await import('/terms.js');
  await Terms.ask({ get: () => api('terms'), send: body => api('terms', body), more: 'https://zoftiq.com/disclaimers.html#stallmate', out: () => byId('sign-out').click() });
}
/** Where the shop stands: new and waiting for approval, in its free days, or over. Our own shop has none of this. */
let standingView = null;
function showStanding(next, signedIn) {
  const { state: where, daysLeft, until } = next ?? {}, admin = role === 'admin';
  const day = until && new Date(until + 'T00:00').toLocaleDateString('en-IN', { day: 'numeric', month: 'long' });
  const left = daysLeft === 1 ? 'Today is the last day.' : daysLeft + ' days left, until ' + day + '.';
  const [title, text] = {
    waiting: ['We are checking your new shop', 'You can start as soon as we approve it. Nothing more is needed from you.'],
    trial: admin && ['Free days: ' + left, 'Everything is open. To go on after that, write to support@zoftiq.com for a plan.'],
    active: admin && daysLeft && daysLeft <= 7 && ['Your plan ends soon: ' + left, 'To go on after that, write to support@zoftiq.com.'],
    ended: ['Billing has stopped', (plan ? 'The plan has ended.' : 'The free days are over.') + ' Write to support@zoftiq.com to go on. Your sales and products are kept.'],
    paused: ['This shop is paused', 'Write to support@zoftiq.com to start it again. Your sales and products are kept.'],
  }[where] || [];
  // Early in the free days it is enough to say so under Settings; near the end it shows everywhere.
  standingView = where === 'trial' && daysLeft > 5 ? 'settings' : null;
  byId('standing').hidden = !signedIn || !title || !!standingView;
  byId('standing').className = 'panel ' + (where ?? '');
  byId('standing').querySelector('strong').textContent = title ?? '';
  byId('standing').querySelector('p').textContent = text ?? '';
  byId('standing-again').hidden = where !== 'waiting';
  byId('help-banner').hidden = !where || where === 'waiting';
  // A new shop has nothing to open yet.
  if (signedIn && where === 'waiting') byId('ask').hidden = byId('register').hidden = byId('sidebar').hidden = byId('menu').hidden = true;
  if (signedIn && admin && where && where !== 'waiting') askTerms().catch(() => {});   // without internet it is asked the next time
  return where !== 'waiting';
}
byId('standing-again').addEventListener('click', () => location.reload());
/** Parts that this shop's plan does not have stay on screen, closed, with the plan that opens them. */
let plan = null;
function showPlan(found = plan) {
  plan = found;
  const places = { 'items-sold': 'items-report', threadline: 'threadline-connect', zoho: 'zoho-connect' };
  for (const [part, view] of Object.entries(places)) {
    const needs = plan?.closed[part];
    const banner = document.querySelector('.banner[data-open="' + view + '"]');
    banner.disabled = !!needs;
    if (needs) banner.querySelector('small').textContent = 'Part of the ' + needs + ' plan';
  }
  const people = document.querySelector('.banner[data-open="cashiers"] small');
  if (plan?.cashiers) people.textContent = 'Your ' + plan.name + ' plan has ' + plan.cashiers + ' cashier logins';
}
async function openView(view) {
  setMenu(false);
  if (view === 'checkout' || view === 'office') {
    const office = view === 'office';
    if (!!state.office !== office) await sellFrom(data => { data.office = office; if (data.zoho) useStock(data); });
    view = 'checkout'; // both are the same page
  }
  selectView(view);
  if (standingView) byId('standing').hidden = role !== 'admin' || view !== standingView;
  if (view === 'offline' && !preparing) await checkOffline();
  if (view === 'sales') await loadDashboard();
  else clearDashboard();
  if (view === 'items-report') await loadItems();
  showPlan();
  if (view === 'cashiers') await loadCashiers();
  if (view === 'zoho-sync') await loadZoho();
  if (view === 'move-stock') await loadTransfers();
  if (view === 'stall-lists') await stalls.load();
  if (view === 'settings' || view === 'zoho-connect') await loadConnection();
  if (['settings', 'discount-settings', 'invoice-settings'].includes(view)) await loadDiscount();
  if (view === 'settings' || view === 'threadline-connect') await loadThreadline();
  if (view === 'settings' || view === 'chat-settings') await chat.loadSettings();
  showPlan();
  if (view === 'business-settings') byId('business-form').elements.business.value = shop().business;
}
for (const link of document.querySelectorAll('[data-open]')) {
  link.addEventListener('click', () => run(async () => { if (role === 'admin' || link.dataset.open === 'stall-lists') await openView(link.dataset.open); }));
}

byId('login-form').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  run(async () => {
    const body = { role: form.elements.role.value, password: form.elements.password.value };
    if (body.role === 'cashier') body.name = form.elements.name.value;
    const data = await api('login', body);
    sessionStorage.removeItem('terms-later');   // a new sign-in asks again
    form.reset();
    toggleLoginName();
    await keepSession(data);
    // Ask the browser not to clear sales that are still waiting to be sent.
    void navigator.storage?.persist?.();
    // The next person starts at the checkout, not in an office sale.
    if (state?.office) await update(saved => { saved.office = false; if (saved.zoho) useStock(saved); });
    setRole(data);
    showPlan(data.plan || null);
    if (!showStanding(data.standing, true)) return;
    await syncRegister();
    await checkOffline();
  });
});
byId('password-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  if (role !== 'admin' || form.dataset.saving) return;
  const status = byId('password-result');
  status.textContent = '';
  const currentPassword = form.elements.currentPassword.value;
  const newPassword = form.elements.newPassword.value;
  if (newPassword !== form.elements.confirmPassword.value) {
    status.textContent = 'The new passwords do not match.';
    return;
  }
  const submit = form.querySelector('button');
  form.dataset.saving = 'true';
  submit.disabled = true;
  try {
    await api('passwords', { currentPassword, newPassword });
    form.reset();
    status.textContent = 'Admin password saved. Other admin sessions must sign in again.';
  } catch (error) {
    if (error.status === 401 || error.status === 403) {
      await signedOut();
      byId('notice').textContent = error.message;
    } else {
      status.textContent = error.message;
    }
  } finally {
    delete form.dataset.saving;
    submit.disabled = false;
  }
});
byId('sign-out').addEventListener('click', () => run(async () => {
  try {
    await api('logout', {});
    await signedOut();
  } catch (error) {
    if (!error.offline) throw error;
    // The server is told as soon as it can be reached.
    await signedOut();
    await transaction(data => { data.signOut = true; });
    byId('notice').textContent = 'Signed out on this device. Signing in again needs a connection.';
  }
}));
byId('search').addEventListener('input', () => {
  searchZoho();
  renderCheckout();
});
byId('search').addEventListener('keydown', event => {
  if (event.key !== 'Enter' || event.isComposing || event.repeat) return;
  const typed = event.currentTarget.value.trim();
  if (productForBarcode(state.products, typed)) return addScannedBarcode(typed);
  // A barcode or SKU typed in full that is not at the stall: add it from Zoho if it is in the results.
  const match = zohoSearch.items?.find(item => [item.barcode, item.sku].some(code => code && code.toLowerCase() === typed.toLowerCase()));
  if (match) run(async () => { addZohoResult(match); byId('notice').textContent = match.name + ' added.'; });
});
byId('scan-barcode').addEventListener('click', createScanner(byId('scanner-dialog'), addScannedBarcode));

let labelProducts = [];
let labelShown = '';
let labelUse; // what to do with a recognised product; undefined: add it to the bill
function showLabelMatches(products) {
  if (labelUse) return labelUse(products);
  const key = products.map(item => item.sku).join();
  if (key === labelShown) return;
  labelShown = key;
  byId('label-matches').replaceChildren(element('p', products.length > 1 ? 'Which product is it?' : 'Tap to add it to the bill:'), ...products.map(item => {
    const choice = button('', async () => {
      byId('label-dialog').close();
      state = await transaction();
      const quantity = item.locations ? addZohoResult(item) : addToCart(state.products.find(product => product.sku === item.sku));
      byId('notice').textContent = item.name + ' added. Quantity in cart: ' + quantity + '.';
    });
    choice.className = 'product';
    const source = item.locations && zohoSource(item);
    const available = source ? source.stall?.stock ?? source.location?.stock ?? 0 : item.stock;
    choice.append(element('strong', item.name), element('span', money(item.price) + ' · ' + (available ? available + ' left' : 'Out of stock')));
    // The list changes while the camera reads: a tap meant for the earlier product must not add this one.
    choice.disabled = true;
    setTimeout(() => { choice.disabled = false; }, 400);
    return choice;
  }));
}
const labelStatus = text => { byId('label-dialog').querySelector('[role=status]').textContent = text; };
const scanLabel = createScanner(byId('label-dialog'), () => {}, {
  hint: 'Hold the front label close and steady, so the product name fills the picture.',
  prepare: () => {
    labelStatus('Preparing the label reader…');
    return labelDecoder(labelProducts, showLabelMatches, () => labelStatus('No product recognised yet. Move closer, avoid glare and show more of the name. You can also close this and search by name.'))();
  },
});
byId('label-dialog').addEventListener('close', () => { labelUse = undefined; });
/** Reads labels for another page than the bill. "show" gets the products a label may be. */
async function scanLabelsFor(products, show) {
  byId('label-matches').replaceChildren();
  labelShown = '';
  labelProducts = products;
  labelUse = show;
  await scanLabel();
}
byId('scan-label').addEventListener('click', () => run(async () => {
  byId('label-matches').replaceChildren();
  labelShown = '';
  labelProducts = state.products;
  if (zohoMode && !onList() && navigator.onLine) {
    // Compare with every product, so one that is not at the stall is not mistaken for one that is.
    try { labelProducts = (await api('zoho/products', undefined, 4000)).items; } catch { /* the saved products still work */ }
  }
  if (!labelProducts.length) throw new Error(zohoMode ? noSavedProducts() : 'Add products under Stall stock first.');
  await scanLabel();
}));
bill.elements.discount.addEventListener('input', renderCheckout);
bill.elements.splitCash.addEventListener('input', () => renderBill());
bill.elements.splitCash.addEventListener('focus', event => event.currentTarget.select());
// Tapping the box selects the 0, so typing replaces it.
bill.elements.discount.addEventListener('focus', event => event.currentTarget.select());
for (const choice of byId('discount-unit').children) {
  choice.addEventListener('click', () => {
    discountUnit = choice.dataset.value;
    renderCheckout();
    bill.elements.discount.focus();
  });
}
for (const choice of byId('discount-scope').children) {
  choice.addEventListener('click', () => {
    discountScope = choice.dataset.value;
    renderCheckout();
  });
}
// Enter on a discount only closes the keyboard. It must not record the sale.
bill.addEventListener('keydown', event => {
  if (event.key !== 'Enter' || !event.target.closest('.discount input')) return;
  event.preventDefault();
  event.target.blur();
});
bill.addEventListener('change', event => {
  if (event.target.name === 'splitRest') return renderBill();
  if (event.target.name !== 'payment') return;
  byId('confirm-payment').hidden = bill.elements.payment.value === 'Cash';
  byId('split-fields').hidden = bill.elements.payment.value !== 'Split';
  bill.elements.confirmed.checked = false;
  renderBill();
});
bill.addEventListener('submit', event => {
  event.preventDefault();
  if (!role || bill.dataset.saving) return;
  bill.dataset.saving = 'true';
  run(async () => {
    try {
      // Stamp the cashier now so a sale queued offline is still credited to them after a shift change.
      const key = { ...identity(), cashierId: user.id, cashierName: user.name };
      const payment = bill.elements.payment.value;
      const { discount } = billFigures();
      if (discount === undefined) throw new Error('Check the discount.');
      const confirmed = bill.elements.confirmed.checked;
      const customer = customerDetails({ name: bill.elements.customerName.value, phone: bill.elements.customerPhone.value });
      if (customer) key.customer = customer;
      if (payment === 'Split') {
        const { split } = splitFigures(billFigures().subtotal - billFigures().off);
        if (!split) throw new Error('Enter the cash part of the payment.');
        key.split = split;
      }
      let sale;
      // Online, the server checks the stock first, because another device may have sold the last one.
      const check = (zohoMode || sharedMode) && navigator.onLine;
      await update(data => {
        data.pending ??= [];
        data.device ??= crypto.randomUUID();
        // Products from other locations are copies, so a failed save leaves nothing half-deducted.
        const elsewhere = Array.from(cartSources.values(), product => ({ ...product }));
        addSale({ products: [...data.products, ...elsewhere], sales: data.pending }, cart, discount, payment, confirmed, key);
        sale = data.pending[0];
        if (data.zoho && data.office) sale.office = true;
        else if (data.zoho && data.list) sale.list = data.list;
        if (check) sale.checking = Date.now();
      });
      if (check) await checkSale(sale);
      clearBill();
      receipt(sale);
      void syncRegister();
    } finally {
      delete bill.dataset.saving;
    }
  });
});
/** Empties the bill for the next customer. */
function clearBill() {
  cart.clear();
  cartSources.clear();
  itemDiscounts.clear();
  discountScope = 'bill';
  byId('search').value = '';
  searchZoho();
  bill.reset();
  byId('confirm-payment').hidden = true;
  byId('split-fields').hidden = true;
  renderCheckout();
}

// ---- Bills on hold: a customer who is still deciding waits while the next one is served ----
async function holdBill(quiet) {
  if (!cart.size) return;
  const { subtotal, off } = billFigures();
  const held = {
    id: crypto.randomUUID(), time: Date.now(), by: user?.name ?? '', list: state.list, office: !!state.office,
    cart: [...cart], sources: [...cartSources].map(([sku, product]) => [sku, { ...product }]), discounts: [...itemDiscounts].map(([sku, own]) => [sku, { ...own }]),
    scope: discountScope, unit: discountUnit, discount: bill.elements.discount.value, total: off === undefined ? subtotal : subtotal - off,
    name: bill.elements.customerName.value, phone: bill.elements.customerPhone.value,
  };
  await update(data => { (data.held ??= []).unshift(held); });
  clearBill();
  await refresh();
  if (!quiet) byId('notice').textContent = 'Bill on hold. Tap Bills on hold to bring it back.';
}
byId('hold-bill').addEventListener('click', () => run(() => holdBill()));
function renderHeld() {
  const held = state.held ?? [];
  byId('held-bills').hidden = !held.length;
  byId('held-bills').textContent = (held.length === 1 ? '1 bill' : held.length + ' bills') + ' on hold ›';
  byId('held-list').replaceChildren(...held.map(entry => {
    const row = element('article', undefined, 'row');
    const label = element('div');
    const units = entry.cart.reduce((sum, [, quantity]) => sum + quantity, 0);
    label.append(element('strong', (entry.name || 'Customer') + ' · ' + money(entry.total)),
      element('small', (units === 1 ? '1 item' : units + ' items') + ' · held at ' + clock(entry.time) + (entry.by ? ' by ' + entry.by : '')));
    const controls = element('div', undefined, 'controls');
    controls.append(button('Bring back', () => resumeBill(entry.id)), button('Delete', async () => {
      if (!confirm('Delete this bill on hold? Nothing was sold.')) return;
      await update(data => { data.held = (data.held ?? []).filter(item => item.id !== entry.id); });
      await refresh();
      if (!state.held?.length) byId('held-dialog').close();
    }));
    row.append(label, controls);
    return row;
  }));
}
byId('held-bills').addEventListener('click', () => byId('held-dialog').showModal());

/** Today's sales by whoever is signed in: those still on this phone, then those already uploaded. */
async function showTodaySales() {
  const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' });
  const onPhone = (state.pending ?? []).filter(sale => new Date(sale.time).toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' }) === today)
    .map(sale => ({ returns: [], ...sale, waiting: true }));
  let uploaded = [];
  let note = '';
  try {
    uploaded = await api('my-sales');
  } catch {
    note = 'No internet: only the sales still waiting on this phone are shown.';
  }
  const seen = new Set(onPhone.map(sale => sale.id));
  const sales = [...onPhone, ...uploaded.filter(sale => !seen.has(sale.id))].sort((a, b) => new Date(b.time) - new Date(a.time));
  const total = sales.reduce((sum, sale) => sum + sale.total - (sale.returns ?? []).reduce((all, refund) => all + refund.total, 0), 0);
  byId('today-note').textContent = note || (sales.length ? (sales.length === 1 ? '1 sale' : sales.length + ' sales') + ' · ' + money(total) : '');
  byId('today-list').replaceChildren(...sales.map(sale => {
    const row = element('article', undefined, 'row');
    const label = element('div');
    const units = sale.items.reduce((sum, item) => sum + item.quantity, 0);
    label.append(element('strong', clock(sale.time) + ' · ' + money(sale.total) + ' · ' + paidText(sale)),
      element('small', (units === 1 ? '1 item' : units + ' items') + (sale.customer?.name ? ' · ' + sale.customer.name : '') + (sale.waiting ? ' · waiting to upload' : '')));
    row.append(label, button('Show receipt', () => receipt(sale)));
    return row;
  }));
  if (!sales.length) byId('today-list').append(element('p', 'No sales yet today.'));
  byId('today-dialog').showModal();
}
byId('today-sales').addEventListener('click', () => run(showTodaySales));
async function resumeBill(id) {
  const entry = state.held?.find(item => item.id === id);
  if (!entry) return;
  // The bill on the screen waits in its place.
  if (cart.size) await holdBill(true);
  await update(data => {
    data.held = (data.held ?? []).filter(item => item.id !== id);
    if (data.zoho) {
      data.office = entry.office;
      useStock(data, entry.list);
    }
  });
  await refresh();
  let dropped = 0;
  for (const [sku, product] of entry.sources) cartSources.set(sku, product);
  for (const [sku, quantity] of entry.cart) {
    const item = billItem(sku);
    // Stock may have been sold meanwhile: keep what is still there.
    const units = Math.min(quantity, item?.stock ?? 0);
    if (units) cart.set(sku, units);
    if (units < quantity) dropped++;
  }
  for (const [sku, own] of entry.discounts) if (cart.has(sku)) itemDiscounts.set(sku, own);
  discountScope = entry.scope;
  discountUnit = entry.unit;
  bill.elements.discount.value = entry.discount;
  bill.elements.customerName.value = entry.name;
  bill.elements.customerPhone.value = entry.phone;
  byId('held-dialog').close();
  selectView('checkout');
  renderSellFrom();
  renderCheckout();
  byId('notice').textContent = dropped ? 'Bill brought back. Some products were sold meanwhile, so check the quantities.' : 'Bill brought back.';
}

async function checkSale(sale) {
  const forget = data => { data.pending = data.pending.filter(item => item.id !== sale.id); };
  try {
    await api('sales', { ...sale, device: state.device, check: true }, CHECK_TIME);
    await update(forget);
  } catch (error) {
    if (error.code === 'review') {
      // Nothing was recorded: put the stock back, show the latest figures and keep the bill open.
      await update(data => {
        forget(data);
        for (const line of sale.items) {
          const product = data.products.find(item => item.sku === line.sku);
          if (product && !line.location) product.stock += line.quantity;
        }
      });
      await syncRegister();
      throw new Error('Sale not recorded. ' + error.message);
    }
    // No answer in time: the sale is safe on this device and is sent later. The receipt number stops a double entry.
    await update(data => { for (const item of data.pending) if (item.id === sale.id) delete item.checking; });
  }
}
byId('add-product').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  const fields = new FormData(form);
  run(async () => {
    const item = Object.fromEntries(Array.from(fields, ([key, value]) => [key, value.trim()]));
    if (!item.name || !item.sku) throw new Error('Product name and SKU are required.');
    item.price = paise(item.price);
    item.stock = editing ? null : Number(item.stock);
    await addProducts([item], editing ? 'import' : 'add');
    byId('notice').textContent = item.name + (editing ? ' saved.' : ' added.');
    endEdit();
  });
});
byId('show-add-product').addEventListener('click', () => {
  const open = byId('add-product').hidden || !!editing;
  endEdit();
  openProductForm('import-products', false);
  openProductForm('add-product', open);
  if (open) byId('add-product').elements.name.focus();
});
byId('show-import').addEventListener('click', () => {
  openProductForm('add-product', false);
  openProductForm('import-products', byId('import-products').hidden);
});
byId('import-products').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  run(async () => {
    const products = productsFromCsv(await form.elements.file.files[0].text());
    await addProducts(products, 'import');
    form.reset();
    openProductForm('import-products', false);
    byId('notice').textContent = products.length + (products.length === 1 ? ' product' : ' products') + ' uploaded.';
  });
});
byId('product-template').addEventListener('click', () => downloadCsv([['Name', 'SKU', 'Barcode', 'Price', 'Stock'], ['Neem soap 100g', 'NEEM-100', '8901234567890', '120', '40']], 'StallMate-products', { value: '' }));
byId('business-form').addEventListener('submit', event => {
  event.preventDefault();
  const business = event.currentTarget.elements.business.value;
  run(async () => {
    await api('settings', { business });
    await syncRegister();
    await openView('settings');
    byId('notice').textContent = 'Shop name saved. New receipts show it.';
  });
});
byId('return-form').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  if (role !== 'admin' || form.dataset.saving) return;
  form.dataset.saving = 'true';
  run(async () => {
    try {
      const quantities = Object.fromEntries(Array.from(form.querySelectorAll('[data-sku]'), input => [input.dataset.sku, Number(input.value)]));
      await api('refunds', { id: refundId, saleId: returnSaleId, quantities, restock: form.elements.restock.checked });
      byId('return-dialog').close();
      byId('notice').textContent = 'Refund recorded.';
      void run(loadDashboard);
      void syncRegister();
    } catch (error) {
      let alert = byId('return-error');
      if (!alert) {
        alert = element('p');
        alert.id = 'return-error';
        alert.setAttribute('role', 'alert');
        form.append(alert);
      }
      alert.textContent = error.message;
    } finally {
      delete form.dataset.saving;
    }
  });
});
byId('cancel-return').addEventListener('click', () => byId('return-dialog').close());
byId('return-dialog').addEventListener('close', () => byId('return-error')?.remove());
byId('report-date').value = date(Date.now());
byId('report-date').addEventListener('change', () => run(loadDashboard));
byId('refresh-zoho-sync').addEventListener('click', () => run(loadZoho));
byId('pause-zoho').addEventListener('click', () => run(async () => {
  const pause = !zohoPaused;
  byId('pause-zoho').disabled = true;
  try {
    await api('zoho', { action: pause ? 'pause' : 'resume' });
    byId('notice').textContent = pause ? 'Zoho sync paused.' : 'Zoho sync resumed. Sending waiting sales and reading stock.';
    await loadZoho();
  } finally {
    byId('pause-zoho').disabled = false;
  }
}));
byId('refresh-zoho').addEventListener('click', () => run(async () => {
  await api('zoho', { action: 'refresh' });
  byId('notice').textContent = 'Reading every item from Zoho. This can take a few minutes for a large catalogue; stock updates here as it finishes.';
}));
setInterval(() => { if (!byId('zoho-sync').hidden && navigator.onLine) void run(loadZoho); }, 15000);
byId('report-cashier').addEventListener('change', () => run(async () => renderSales()));
byId('refresh-sales').addEventListener('click', () => run(loadDashboard));
byId('export').addEventListener('click', () => run(() => {
  if (role !== 'admin' || byId('export').disabled) return;
  const rows = [['Date and time (UTC)', 'Transaction', 'Receipt', 'Type', 'Payment', 'Cashier', 'Amount INR', 'Customer name', 'Customer phone', 'Customer email']];
  for (const entry of entries()) rows.push([entry.time, entry.id, entry.reference, entry.type, payText(entry), entry.cashier.name, (entry.total / 100).toFixed(2),
    typed(entry.customer?.name), typed(entry.customer?.phone), typed(entry.customer?.email)]);
  downloadCsv(rows, shop().prefix + '-sales-' + byId('report-date').value, byId('report-cashier'));
}));
// A leading apostrophe stops a spreadsheet from treating typed text such as +91… or =… as a formula.
function typed(value) { return /^[=+\-@]/.test(value ?? '') ? "'" + value : value ?? ''; }
function downloadCsv(rows, name, cashier) {
  const csv = rows.map(row => row.map(value => '"' + String(value).replaceAll('"', '""') + '"').join(',')).join('\r\n');
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
  const link = element('a');
  link.href = url;
  link.download = name + (cashier.value ? '-' + cashier.selectedOptions[0].text.replace(/[^\p{L}\p{N}]+/gu, '-') : '') + '.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

// ---- Items sold by cashier ----
const itemsView = { range: 'week', span: 'days', layout: 'cashier' };
const dayName = day => new Date(day + 'T00:00:00Z').toLocaleDateString('en-IN', { timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
const count = value => value < 0 ? '−' + -value : String(value);
const itemCount = value => count(value) + (Math.abs(value) === 1 ? ' item' : ' items');
function itemsDates() {
  const today = date(Date.now());
  const before = days => new Date(Date.parse(today + 'T00:00:00Z') - days * 86400000).toISOString().slice(0, 10);
  const { from, to } = byId('items-dates').elements;
  return { today: [today, today], yesterday: [before(1), before(1)], week: [before(6), today], month: [today.slice(0, 8) + '01', today],
    custom: [from.value, to.value] }[itemsView.range];
}
async function loadItems() {
  if (role !== 'admin') return;
  for (const [id, value] of [['items-range', itemsView.range], ['items-span', itemsView.span], ['items-layout', itemsView.layout]]) {
    for (const choice of byId(id).children) choice.setAttribute('aria-pressed', String(choice.dataset.value === value));
  }
  byId('items-dates').hidden = itemsView.range !== 'custom';
  clearDashboard();
  const [from, to] = itemsDates();
  if (!from || !to) return;
  const request = itemsRequest;
  byId('items-list').replaceChildren(element('p', 'Loading…'));
  try {
    const [rows, cashiers] = await Promise.all([api('items-sold?' + new URLSearchParams({ from, to })), api('cashiers')]);
    if (request !== itemsRequest || role !== 'admin') return;
    itemRows = rows;
    cashierList = cashiers;
    renderItems();
  } catch (error) {
    if (request !== itemsRequest) return;
    byId('items-list').replaceChildren();
    if (error.status === 401 || error.status === 403) await signedOut();
    throw error;
  }
}
function fillOptions(select, options) {
  const chosen = select.value;
  select.replaceChildren(...options.map(([value, text]) => new Option(text, value)));
  select.value = options.some(([value]) => value === chosen) ? chosen : '';
}
/** The rows that match the filters above the report. */
function chosenItems() {
  const cashier = byId('items-cashier').value;
  const search = byId('items-search').value.trim();
  const rows = itemRows.filter(row => !cashier || row.cashier === cashier);
  return search ? rows.filter(row => searchProducts([row], search).length) : rows;
}
function itemsTable(headings, rows, footer) {
  const line = (values, cell) => {
    const row = element('tr');
    row.append(...values.map((value, index) => element(cell, value, index && /^[−-]/.test(value) ? 'low' : undefined)));
    return row;
  };
  const table = element('table');
  const head = element('thead');
  const body = element('tbody');
  head.append(line(headings, 'th'));
  body.append(...rows.map(values => line(values, 'td')));
  table.append(head, body);
  if (footer) {
    const foot = element('tfoot');
    foot.append(line(footer, 'td'));
    table.append(foot);
  }
  const wrap = element('div', undefined, 'table-wrap');
  wrap.append(table);
  return wrap;
}
/** The products of one day, or of the whole period. */
function itemsBlock(rows) {
  const cashiers = totalItems(rows, 'cashier');
  if (itemsView.layout === 'compare') {
    const names = cashiers.map(group => group.name);
    const products = totalItems(rows, 'sku').map(product => [product.name,
      ...cashiers.map(({ key }) => { const [own] = totalItems(product.rows.filter(row => row.cashier === key), 'cashier'); return own ? count(own.net) : '–'; }), count(product.net)]);
    return [itemsTable(['Product (sold less returned)', ...names, 'Total'], products,
      ['All products', ...cashiers.map(group => count(group.net)), count(cashiers.reduce((sum, group) => sum + group.net, 0))])];
  }
  return cashiers.map(group => {
    const block = element('div', undefined, 'cashier-items');
    const heading = element('div', undefined, 'heading');
    heading.append(element('strong', group.name), element('span', itemCount(group.net) + ' · ' + money(group.amount)));
    block.append(heading, itemsTable(['Product', 'Sold', 'Returned', 'Net', 'Amount'], totalItems(group.rows, 'sku').map(product =>
      [product.name, String(product.sold), product.returned ? String(product.returned) : '–', count(product.net), money(product.amount)])));
    return block;
  });
}
function renderItems() {
  if (!itemRows) return;
  const names = new Map(cashierList.map(cashier => [cashier.id, cashier.name]));
  for (const row of itemRows) names.set(row.cashier, row.cashierName);
  fillOptions(byId('items-cashier'), [['', 'All cashiers'], ...[...names].sort((a, b) => a[1].localeCompare(b[1]))]);
  let rows = chosenItems();
  const daily = itemsView.span === 'days';
  byId('items-day-label').hidden = !daily;
  const byDay = totalItems(rows, 'day').sort((a, b) => b.key.localeCompare(a.key));
  fillOptions(byId('items-day'), [['', 'All days (' + byDay.length + ')'], ...byDay.map(day => [day.key, dayName(day.key)])]);
  const day = daily ? byId('items-day').value : '';
  if (day) rows = rows.filter(row => row.day === day);
  const sum = key => rows.reduce((total, row) => total + row[key], 0);
  byId('items-summary').replaceChildren(...[['Net items sold', count(sum('sold') - sum('returned'))], ['Sold', String(sum('sold'))], ['Returned', String(sum('returned'))], ['Net amount', money(sum('amount'))]].map(([label, value]) => {
    const card = element('div');
    card.append(element('small', label), element('h3', value));
    return card;
  }));
  byId('items-export').disabled = !rows.length;
  const list = byId('items-list');
  if (!rows.length) return list.replaceChildren(element('p', itemRows.length ? 'Nothing matches these filters.' : 'No sales on these dates.'));
  if (!daily) {
    const [from, to] = itemsDates();
    return list.replaceChildren(element('h3', from === to ? dayName(from) : 'Total from ' + dayName(from) + ' to ' + dayName(to)), ...itemsBlock(rows));
  }
  const shown = byDay.filter(({ key }) => !day || key === day);
  // The newest day is open; a day someone opened stays open while filters change.
  const open = new Set([...list.querySelectorAll('details[open]')].map(node => node.dataset.day));
  const known = shown.some(({ key }) => open.has(key));
  list.replaceChildren(...shown.map((group, index) => {
    const node = element('details', undefined, 'day-items');
    node.dataset.day = group.key;
    node.open = known ? open.has(group.key) : index === 0;
    const heading = element('summary');
    heading.append(element('strong', dayName(group.key)), element('span', itemCount(group.net) + ' · ' + money(group.amount)));
    node.append(heading, ...itemsBlock(group.rows));
    return node;
  }));
}
for (const [id, key] of [['items-range', 'range'], ['items-span', 'span'], ['items-layout', 'layout']]) {
  for (const choice of byId(id).children) {
    choice.addEventListener('click', () => run(async () => {
      itemsView[key] = choice.dataset.value;
      const { from, to } = byId('items-dates').elements;
      if (key === 'range' && itemsView.range === 'custom' && !from.value) [from.value, to.value] = [date(Date.now()), date(Date.now())];
      if (key === 'range') await loadItems();
      else {
        for (const other of byId(id).children) other.setAttribute('aria-pressed', String(other === choice));
        renderItems();
      }
    }));
  }
}
byId('items-dates').addEventListener('submit', event => {
  event.preventDefault();
  run(loadItems);
});
for (const id of ['items-day', 'items-cashier']) byId(id).addEventListener('change', () => run(async () => renderItems()));
byId('items-search').addEventListener('input', () => run(async () => renderItems()));
byId('items-export').addEventListener('click', () => run(async () => {
  if (role !== 'admin' || !itemRows) return;
  const daily = itemsView.span === 'days';
  const day = daily ? byId('items-day').value : '';
  const [from, to] = day ? [day, day] : itemsDates();
  const rows = chosenItems().filter(row => !day || row.day === day);
  const lines = [[...(daily ? ['Date'] : ['From', 'To']), 'Cashier', 'Product', 'SKU', 'Sold', 'Returned', 'Net', 'Amount INR']];
  const groups = daily ? totalItems(rows, 'day').sort((a, b) => a.key.localeCompare(b.key)) : [{ rows }];
  for (const group of groups) {
    for (const cashier of totalItems(group.rows, 'cashier')) {
      for (const item of totalItems(cashier.rows, 'sku')) {
        lines.push([...(daily ? [group.key] : [from, to]), typed(cashier.name), typed(item.name), typed(item.key), item.sold, item.returned, item.net, (item.amount / 100).toFixed(2)]);
      }
    }
  }
  downloadCsv(lines, shop().prefix + '-items-' + (from === to ? from : from + '-to-' + to) + (daily ? '' : '-total'), byId('items-cashier'));
}));

function toggleLoginName() {
  const cashier = byId('login-form').elements.role.value === 'cashier';
  byId('login-name').hidden = !cashier;
  byId('login-form').elements.name.required = cashier;
}
byId('login-form').elements.role.addEventListener('change', toggleLoginName);
// Our iPhone app opens on the last shop, so its sign-in page has the way to another one.
if (window.ZoftiqApp?.hosts?.length) {
  byId('other-shop').querySelector('a').href = 'https://' + window.ZoftiqApp.hosts[0] + '/';
  byId('other-shop').hidden = false;
}
toggleLoginName();

async function loadCashiers() {
  if (role !== 'admin') return;
  try {
    cashierList = await api('cashiers');
  } catch (error) {
    if (error.status === 401 || error.status === 403) await signedOut();
    throw error;
  }
  if (role !== 'admin') return;
  byId('cashier-list').replaceChildren(...cashierList.map(cashier => {
    const row = element('article', undefined, 'row');
    const label = element('div');
    label.append(element('strong', cashier.name), element('small', cashier.active ? 'Active' : 'Turned off — cannot sign in'));
    const controls = element('div', undefined, 'controls');
    controls.append(
      button('Reset password', () => startCashierPassword(cashier)),
      button(cashier.active ? 'Turn off' : 'Turn on', async () => {
        await api('cashiers', { id: cashier.id, active: !cashier.active });
        byId('notice').textContent = cashier.name + (cashier.active ? ' can no longer sign in. Their past sales are kept.' : ' can sign in again.');
        await loadCashiers();
      }),
    );
    row.append(label, controls);
    if (!cashier.active) row.classList.add('inactive');
    return row;
  }));
  if (!cashierList.length) byId('cashier-list').append(element('p', 'No cashiers yet.'));
}

let passwordCashier;
function startCashierPassword(cashier) {
  passwordCashier = cashier;
  byId('cashier-password-form').reset();
  byId('cashier-password-error').textContent = '';
  byId('cashier-password-for').textContent = 'New password for ' + cashier.name + '. They will be signed out on other devices.';
  byId('cashier-password-dialog').showModal();
}
byId('cancel-cashier-password').addEventListener('click', () => byId('cashier-password-dialog').close());
byId('cashier-password-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const alert = byId('cashier-password-error');
  if (form.elements.password.value !== form.elements.confirm.value) {
    alert.textContent = 'The new passwords do not match.';
    return;
  }
  try {
    await api('cashiers', { id: passwordCashier.id, password: form.elements.password.value });
    byId('cashier-password-dialog').close();
    byId('notice').textContent = 'Password saved for ' + passwordCashier.name + '.';
  } catch (error) {
    alert.textContent = error.message;
  }
});
byId('add-cashier').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  run(async () => {
    const name = form.elements.name.value.trim();
    await api('cashiers', { name, password: form.elements.password.value });
    form.reset();
    byId('notice').textContent = name + ' added. They can now sign in as a cashier with their name and password.';
    await loadCashiers();
  });
});
// ---- First-time setup of a hosted POS ----
function showSetup(needed) {
  byId('setup-form').hidden = !needed;
  byId('login-title').hidden = byId('login-form').hidden = needed;
}
byId('setup-form').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  run(async () => {
    const { code, adminPassword, adminAgain, cashierName, cashierPassword } = form.elements;
    if (adminPassword.value !== adminAgain.value) throw new Error('The admin passwords do not match.');
    await api('setup', { code: code.value, adminPassword: adminPassword.value, cashierName: cashierName.value, cashierPassword: cashierPassword.value });
    form.reset();
    showSetup(false);
    byId('login-form').elements.role.value = 'admin';
    toggleLoginName();
    byId('notice').textContent = 'StallMate is set up. Sign in with your new admin password.';
  });
});

// ---- Cashier discount limit and backup (admin) ----
async function loadDiscount() {
  // Held until the current value is known, so a late answer never replaces what was typed.
  const input = byId('discount-form').elements.maxDiscount;
  input.disabled = true;
  const { maxDiscount, invoicePer } = await api('catalog');
  input.disabled = false;
  byId('invoice-banner').textContent = invoicePer === 'bill' ? 'One invoice for each bill' : 'One invoice for the day at a stall';
  byId('invoice-form').elements.invoicePer.value = invoicePer ?? 'day';
  byId('discount-banner').textContent = maxDiscount === 100 ? 'No limit set' : 'Up to ' + maxDiscount + '% of the bill or an item';
  input.value = maxDiscount;
}
byId('discount-form').addEventListener('submit', event => {
  event.preventDefault();
  const maxDiscount = event.currentTarget.elements.maxDiscount.valueAsNumber;
  run(async () => {
    await api('settings', { maxDiscount });
    byId('notice').textContent = 'Saved. It applies on every device within a few seconds.';
    await loadDiscount();
  });
});
function showThreadline({ connected, sent, problem }) {
  byId('threadline-banner').textContent = !connected ? 'Optional: customers from your sales' : problem ? 'Needs a look' : 'Connected';
  byId('threadline-status').textContent = !connected ? 'Not connected.' : problem || 'Connected. ' + (sent ? sent + (sent === 1 ? ' customer update' : ' customer updates') + ' sent so far.' : 'The next sale with a phone number is sent.');
  byId('threadline-off').hidden = !connected;
  byId('threadline-form').querySelector('[type=submit]').textContent = connected ? 'Change the address' : 'Connect';
}
async function loadThreadline() { showThreadline(await api('threadline')); }
byId('threadline-form').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  run(async () => {
    showThreadline(await api('threadline', { address: form.elements.address.value }));
    form.reset();
    byId('notice').textContent = 'Threadline is connected.';
  });
});
byId('threadline-off').addEventListener('click', () => run(async () => {
  if (!confirm('Disconnect Threadline? Customers already there stay there.')) return;
  showThreadline(await api('threadline', {}));
  byId('notice').textContent = 'Threadline is disconnected.';
}));
byId('invoice-form').addEventListener('submit', event => {
  event.preventDefault();
  const invoicePer = event.currentTarget.elements.invoicePer.value;
  run(async () => {
    await api('settings', { invoicePer });
    byId('notice').textContent = 'Saved. It applies to sales that are not invoiced yet.';
    await loadDiscount();
  });
});
byId('download-backup').addEventListener('click', () => run(async () => {
  const response = await fetch('./api/backup');
  if (!response.ok) throw new Error((await response.json()).error);
  const url = URL.createObjectURL(await response.blob());
  const link = element('a');
  link.href = url;
  link.download = 'StallMate-backup-' + date(Date.now()) + '.sqlite3';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
  byId('notice').textContent = 'Backup downloaded. Keep it private: it holds sales and customer details.';
}));

// ---- Connect Zoho Books (admin) ----
const connectSteps = ['status', 'sign-in', 'organization', 'location', 'customer'];
function showConnectStep(step) {
  for (const name of connectSteps) byId('connect-' + name).hidden = name !== step;
  byId('connect-error').textContent = '';
  if (step === 'status') for (const name of connectSteps.slice(1)) byId('connect-' + name).reset();
}
async function loadConnection() {
  const connection = await api('zoho/connection');
  const place = [connection.organization, connection.location, connection.customer].filter(Boolean).join(' · ');
  byId('zoho-banner').textContent = connection.connected ? 'Connected' + (place ? ': ' + place : '') : 'Optional. StallMate works without it';
  byId('connect-summary').textContent = connection.connected
    ? 'Connected to ' + connection.organization + '. Stock comes from ' + connection.location + ' and sales go to ' + connection.customer + '. Prices in Zoho ' + (connection.pricesIncludeGst ? 'include GST.' : 'are without GST.')
    : 'Not connected. Connect to bring in products, prices and stock, and to turn each sale into a paid invoice. While it is connected, products come from Zoho instead of the list kept here.';
  byId('connect-start').hidden = !connection.available;
  byId('connect-start').textContent = connection.connected ? 'Connect again with a new code' : 'Connect Zoho Books';
  byId('connect-start').classList.toggle('primary', !connection.connected);
  byId('connect-reuse').hidden = !connection.available || !connection.canReuse;
}
function fillSelect(select, options, label) {
  select.replaceChildren(...(options.length === 1 ? [] : [new Option(options.length ? 'Choose…' : label, '')]), ...options.map(item => new Option(item.name, item.id)));
}
// Zoho answers slowly at times: hold the buttons and show problems beside the step, not only at the top.
async function connectAction(action) {
  const buttons = [...byId('zoho-connect').querySelectorAll('button')];
  byId('connect-error').textContent = '';
  for (const item of buttons) item.disabled = true;
  try {
    await action();
  } catch (error) {
    if (error.status === 401 || error.status === 403) await signedOut();
    byId('connect-error').textContent = error.message;
  } finally {
    for (const item of buttons) item.disabled = false;
  }
}
const connectApi = body => api('zoho/connection', body);
function showOrganizations(result) {
  if (!result.organizations.length) throw new Error('This Zoho user has no Zoho Books organisation.');
  fillSelect(byId('connect-organization').elements.id, result.organizations);
  showConnectStep('organization');
}
async function findCustomer() {
  const form = byId('connect-customer');
  const search = form.elements.search.value.trim();
  if (!search) throw new Error('Type part of the customer name.');
  const { customers } = await connectApi({ step: 'customers', search });
  fillSelect(form.elements.customer, customers, 'No customer found');
}
byId('connect-start').addEventListener('click', () => showConnectStep('sign-in'));
byId('connect-reuse').addEventListener('click', () => connectAction(async () => showOrganizations(await connectApi({ step: 'reuse' }))));
byId('copy-scope').addEventListener('click', () => run(async () => {
  await navigator.clipboard.writeText(byId('connect-scope').textContent);
  byId('notice').textContent = 'Scope copied.';
}));
byId('find-customer').addEventListener('click', () => connectAction(findCustomer));
byId('connect-customer').elements.search.addEventListener('keydown', event => {
  if (event.key !== 'Enter') return;
  event.preventDefault();
  void connectAction(findCustomer);
});
byId('connect-sign-in').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  void connectAction(async () => {
    const { clientId, clientSecret, code } = form.elements;
    const result = await connectApi({ step: 'sign-in', clientId: clientId.value, clientSecret: clientSecret.value, code: code.value });
    form.reset();
    showOrganizations(result);
  });
});
byId('connect-organization').addEventListener('submit', event => {
  event.preventDefault();
  const id = event.currentTarget.elements.id.value;
  void connectAction(async () => {
    const { locations } = await connectApi({ step: 'organization', id });
    fillSelect(byId('connect-location').elements.id, locations, 'No active location');
    showConnectStep('location');
  });
});
byId('connect-location').addEventListener('submit', event => {
  event.preventDefault();
  void connectAction(async () => {
    showConnectStep('customer');
    await findCustomer();
  });
});
byId('connect-customer').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  void connectAction(async () => {
    const settings = { step: 'finish', location: byId('connect-location').elements.id.value, customer: form.elements.customer.value, pricesIncludeGst: form.elements.gst.value === 'yes' };
    try {
      await connectApi(settings);
    } catch (error) {
      if (error.code !== 'waiting' || !confirm(error.message + ' Change it anyway?')) throw error;
      await connectApi({ ...settings, leaveWaiting: true });
    }
    showConnectStep('status');
    byId('notice').textContent = 'Zoho Books is connected. The first stock read can take a few minutes.';
    await loadConnection();
    await syncRegister();
  });
});

// ---- Move stock (admin, Zoho only) ----
let transferOptions;
let transferId = crypto.randomUUID();
const transferQuantities = new Map();
const transferDirection = () => byId('transfer-form').elements.direction.value;
const newTransfer = () => { transferId = crypto.randomUUID(); };

async function loadTransfers() {
  if (role !== 'admin') return;
  try {
    transferOptions = await api('transfers');
  } catch (error) {
    if (error.status === 401 || error.status === 403) await signedOut();
    throw error;
  }
  const select = byId('transfer-location');
  const chosen = select.value;
  select.replaceChildren(...transferOptions.locations.map(loc => new Option(loc.name, loc.id)));
  if (transferOptions.locations.some(loc => loc.id === chosen)) select.value = chosen;
  renderTransferForm();
  byId('transfer-history').replaceChildren(...transferOptions.transfers.map(transfer => {
    const row = element('article', undefined, 'row');
    const label = element('div');
    const where = transferOptions.locations.find(loc => loc.id === transfer.otherLocation)?.name ?? 'other location';
    const units = transfer.lines.reduce((sum, line) => sum + line.quantity, 0);
    const names = new Map(transferOptions.items.map(item => [item.zoho, item.name]));
    label.append(
      element('strong', (transfer.direction === 'to-stall' ? where + ' → Stall' : 'Stall → ' + where) + ' · ' + units + ' units · ' + transfer.number),
      element('small', new Date(transfer.created).toLocaleString('en-IN') + ' · ' + transfer.lines.map(line => line.quantity + ' × ' + (names.get(line.itemId) ?? line.itemId)).join(', ')),
    );
    if (transfer.state !== 'done') label.append(element('p', 'Not finished: ' + (transfer.message ?? 'unknown problem') + ' Submit the same transfer again to finish it.'));
    row.append(label);
    return row;
  }));
  if (!transferOptions.transfers.length) byId('transfer-history').append(element('p', 'No transfers yet.'));
}

function renderTransferForm() {
  if (!transferOptions) return;
  const toStall = transferDirection() === 'to-stall';
  const other = byId('transfer-location').value;
  const otherName = transferOptions.locations.find(loc => loc.id === other)?.name ?? 'location';
  byId('other-label').textContent = toStall ? 'From location' : 'Return to location';
  byId('other-column').textContent = 'At ' + otherName;
  byId('fill-leftovers').hidden = toStall;
  const query = byId('transfer-search').value.trim().toLowerCase();
  const source = item => toStall ? (item.locations[other] ?? 0) : item.stock;
  const rows = transferOptions.items
    .filter(item => source(item) > 0 || transferQuantities.get(item.zoho))
    .filter(item => !query || (item.name + ' ' + item.sku).toLowerCase().includes(query));
  byId('transfer-note').textContent = transferOptions.locations.length
    ? (toStall ? 'Products with stock at ' + otherName : 'Products at the stall') + ' · stock read ' + (transferOptions.stockRead ? new Date(transferOptions.stockRead).toLocaleString('en-IN') : 'not yet') + '. Zoho is re-checked when you submit.'
    : 'Zoho has no other active location.';
  byId('transfer-table').tBodies[0].replaceChildren(...rows.map(item => {
    const row = element('tr');
    const input = element('input');
    input.type = 'number';
    input.min = '0';
    input.max = String(source(item));
    input.step = '1';
    input.inputMode = 'numeric';
    input.value = transferQuantities.get(item.zoho) ?? '';
    input.setAttribute('aria-label', 'Units of ' + item.name + ' to move');
    input.addEventListener('input', () => {
      const value = Number(input.value);
      if (input.value === '' || value === 0) transferQuantities.delete(item.zoho);
      else transferQuantities.set(item.zoho, value);
      newTransfer();
      renderTransferSummary();
    });
    const name = element('td');
    name.append(element('strong', item.name), element('small', item.sku));
    const cell = element('td');
    cell.append(input);
    row.append(name, element('td', String(item.locations[other] ?? 0)), element('td', String(item.stock)), cell);
    return row;
  }));
  if (!rows.length) {
    const cell = element('td', query ? 'No matching products.' : toStall ? 'No stock at ' + otherName + '.' : 'Nothing at the stall to return.');
    cell.colSpan = 4;
    const row = element('tr');
    row.append(cell);
    byId('transfer-table').tBodies[0].append(row);
  }
  renderTransferSummary();
}

function transferLines() {
  return [...transferQuantities].filter(([, quantity]) => quantity > 0).map(([itemId, quantity]) => ({ itemId, quantity }));
}

function transferProblem() {
  const toStall = transferDirection() === 'to-stall';
  const other = byId('transfer-location').value;
  if (!other) return 'Choose a location.';
  for (const { itemId, quantity } of transferLines()) {
    const item = transferOptions.items.find(entry => entry.zoho === itemId);
    const available = toStall ? (item.locations[other] ?? 0) : item.stock;
    if (!Number.isInteger(quantity) || quantity < 1) return 'Enter whole units for ' + item.name + '.';
    if (quantity > available) return 'Only ' + available + ' of ' + item.name + (toStall ? ' at that location.' : ' at the stall.');
  }
  return transferLines().length ? '' : 'Enter units for at least one product.';
}

function renderTransferSummary() {
  const lines = transferLines();
  const units = lines.reduce((sum, line) => sum + line.quantity, 0);
  byId('transfer-summary').textContent = lines.length ? lines.length + (lines.length === 1 ? ' product, ' : ' products, ') + units + (units === 1 ? ' unit' : ' units') + ' selected.' : '';
  byId('transfer-error').textContent = lines.length ? transferProblem() : '';
}

for (const input of byId('transfer-form').elements.direction) input.addEventListener('change', () => { transferQuantities.clear(); newTransfer(); renderTransferForm(); });
byId('transfer-location').addEventListener('change', () => { transferQuantities.clear(); newTransfer(); renderTransferForm(); });
byId('transfer-search').addEventListener('input', renderTransferForm);
byId('fill-leftovers').addEventListener('click', () => {
  transferQuantities.clear();
  for (const item of transferOptions.items) if (item.stock > 0) transferQuantities.set(item.zoho, item.stock);
  newTransfer();
  renderTransferForm();
});
byId('transfer-form').addEventListener('submit', event => {
  event.preventDefault();
  const problem = transferProblem();
  byId('transfer-error').textContent = problem;
  if (problem) return;
  const toStall = transferDirection() === 'to-stall';
  const where = byId('transfer-location').selectedOptions[0].text;
  const lines = transferLines();
  const units = lines.reduce((sum, line) => sum + line.quantity, 0);
  if (!confirm((toStall ? 'Send ' + units + ' units from ' + where + ' to the stall?' : 'Return ' + units + ' units from the stall to ' + where + '?') + ' This creates a transfer order in Zoho.')) return;
  const submit = byId('transfer-submit');
  submit.disabled = true;
  run(async () => {
    try {
      const transfer = await api('transfers', { id: transferId, direction: transferDirection(), otherLocation: byId('transfer-location').value, lines });
      transferQuantities.clear();
      newTransfer();
      byId('notice').textContent = 'Transfer ' + transfer.number + ' created in Zoho and received. Stall stock is updated.';
      await syncRegister();
    } catch (error) {
      byId('transfer-error').textContent = error.message + (error.status >= 500 || !error.status ? ' Nothing was lost: press the button again to finish this transfer.' : '');
      throw error;
    } finally {
      submit.disabled = false;
      await loadTransfers();
    }
  });
});

/**
 * Prints the stock taken to a stall, with empty columns to fill in by hand. Works offline: it needs only what is saved.
 * "rows" are { name, sku, price, taken, left }.
 */
function printList({ name, order, place, rows }) {
  const area = byId('print-area');
  const head = element('tr');
  head.append(...['Product', 'SKU', 'Price', 'Taken', 'Sold', 'Left', 'Counted'].map((text, index) => {
    const cell = element('th', text);
    if (index >= 2 && index <= 5) cell.className = 'n';
    return cell;
  }));
  const body = rows.map(row => {
    const line = element('tr');
    for (const [value, kind] of [[row.name], [row.sku], [money(row.price), 'n'], [row.taken, 'n'], [row.taken - row.left, 'n'], [row.left, 'n'], ['', 'blank']]) {
      const cell = element('td', String(value));
      if (kind) cell.className = kind;
      line.append(cell);
    }
    return line;
  });
  const total = element('tr');
  for (const [value, kind] of [['Total'], [''], [''], [rows.reduce((sum, row) => sum + row.taken, 0), 'n'], [rows.reduce((sum, row) => sum + row.taken - row.left, 0), 'n'], [rows.reduce((sum, row) => sum + row.left, 0), 'n'], ['', 'blank']]) {
    const cell = element('th', String(value));
    if (kind) cell.className = kind;
    total.append(cell);
  }
  const table = element('table');
  const thead = element('thead');
  thead.append(head);
  const tbody = element('tbody');
  tbody.append(...body, total);
  table.append(thead, tbody);
  area.replaceChildren(element('h1', 'Stall list: ' + name), element('p', [order && 'Sales Order ' + order, place && 'stock from ' + place, 'printed ' + clock(Date.now())].filter(Boolean).join(' · ')), table);
  document.body.classList.add('printing-list');
  window.print();
  document.body.classList.remove('printing-list');
}

const stalls = stallLists({ byId, element, button, run, money, clock, selectView, scanLabels: scanLabelsFor, printList, isAdmin: () => role === 'admin', api: async (...call) => {
  try {
    return await api(...call);
  } catch (error) {
    if (error.status === 401 || error.status === 403) await signedOut();
    throw error;
  }
}, changed: syncRegister });

// ---- The help chat ----
const currentView = () => document.querySelector('#register > section:not([hidden])')?.id ?? '';
const chat = helpChat({ byId, element, api, currentView, isAdmin: () => role === 'admin', openView: view => run(() => openView(view)),
  // Products typed into this device only: the chat must not start a shared list without them.
  localProducts: () => !sharedMode && !zohoMode && !!state?.products.length,
  changed: async () => {
    await syncRegister();
    const view = currentView();
    if (['settings', 'business-settings', 'discount-settings', 'invoice-settings', 'zoho-sync'].includes(view)) await run(() => openView(view));
  } });
byId('chat-form').addEventListener('submit', event => {
  event.preventDefault();
  run(async () => {
    await chat.saveSettings();
    byId('notice').textContent = 'Saved.';
  });
});

// ---- Connection, and preparing for offline billing ----
function setServer(next) {
  if (!navigator.onLine) next = 'offline';
  if (next === server) return;
  server = next;
  network();
  if (state) renderConnection();
}
function network() {
  byId('network').textContent = { online: 'Online', checking: 'Connecting…', unreachable: 'POS server not reachable', offline: 'Offline' }[server];
  byId('network').className = server === 'online' ? '' : 'offline';
}

const ZOHO_STATES = { connected: ['Zoho connected', 'good'], reading: ['Zoho: reading products', 'wait'], paused: ['Zoho sync paused', 'bad'], unavailable: ['Zoho not reachable', 'bad'] };
function renderConnection() {
  const chip = (id, text, look) => { byId(id).textContent = text; byId(id).className = 'chip ' + look; };
  const [text, look] = { online: ['POS server connected', 'good'], checking: ['Connecting to the POS server', 'wait'],
    unreachable: ['POS server not reachable', 'bad'], offline: ['No internet', 'bad'] }[server];
  chip('chip-server', text, look);
  const health = zohoMode && state.zohoHealth;
  const [zohoText, zohoLook] = ZOHO_STATES[health?.state] ?? ['', ''];
  // Without the server, only the last known state can be shown.
  chip('chip-zoho', !health ? '' : server === 'online' ? zohoText : zohoText + ' when last checked, ' + clock(state.savedAt), server === 'online' ? zohoLook : 'wait');
  const pending = state.pending?.filter(sale => !sale.refused).length ?? 0;
  chip('sync-status', pending ? pending + (pending === 1 ? ' sale' : ' sales') + ' waiting to upload' : '', 'wait');
  chip('chip-waiting', health?.waiting ? health.waiting + (health.waiting === 1 ? ' sale' : ' sales') + ' waiting for Zoho' : '', 'wait');
  const refused = state.pending?.filter(sale => sale.refused).length ?? 0;
  const attention = refused + (health?.attention ?? 0);
  chip('chip-attention', attention ? attention + (attention === 1 ? ' sale needs' : ' sales need') + ' attention' : '', 'bad');
  const ready = readiness.length && readiness.every(check => check.ok);
  chip('chip-offline', preparing ? 'Preparing for offline…' : ready ? 'Ready for offline' : 'Prepare for offline', ready ? 'good' : 'wait');
  byId('saved-stock').textContent = server === 'online' || !zohoMode ? '' : 'Using the products, prices and stock ' + savedWhen() + '.';
}
byId('chip-offline').addEventListener('click', () => run(() => openView('offline')));
byId('sync-status').addEventListener('click', () => run(syncRegister));
byId('chip-attention').addEventListener('click', () => run(async () => {
  if (state.pending?.some(sale => sale.refused)) {
    await openView('checkout');
    byId('refused').scrollIntoView({ block: 'center' });
  } else if (role === 'admin') await openView('zoho-sync');
  else throw new Error('Zoho did not accept a sale. It is safe in the POS. Tell the admin, who can see it under Zoho sync.');
}));

const files = {
  app: ['./', './index.html', './style.css', './app.js', './store.js', './register.js', './scanner.js', './label.js', './stalls.js', './chat.js', './chat.css'],
  barcode: ['./node_modules/@zxing/library/umd/index.min.js'],
  label: ['./node_modules/tesseract.js/dist/tesseract.esm.min.js', './node_modules/tesseract.js/dist/worker.min.js',
    './node_modules/@tesseract.js-data/eng/4.0.0_best_int/eng.traineddata.gz'],
};
const isSaved = async path => !!await caches.match(new URL(path, location.href).href);
async function allSaved(kind) {
  if (!('caches' in window)) return false;
  for (const path of files[kind]) if (!await isSaved(path)) return false;
  if (kind !== 'label') return true;
  // The engine comes in versions for different phones; the one this phone uses must be there.
  for (const name of await caches.keys()) {
    for (const request of await (await caches.open(name)).keys()) if (request.url.includes('/tesseract.js-core/')) return true;
  }
  return false;
}
async function download(kind) {
  for (const path of files[kind]) if (!await isSaved(path)) await fetch(path, { signal: AbortSignal.timeout(120000) }).catch(() => {});
}

/** Looks at what is really on this device. "tested" are the readers that were tried out here. */
async function checkOffline() {
  state = await transaction();
  const { products = [], savedAt, maxDiscount, session, tested = {} } = state;
  const inStock = products.filter(item => item.stock > 0).length;
  const health = state.zohoHealth;
  const check = (name, ok, detail) => ({ name, ok, detail });
  const [app, barcode, label] = await Promise.all([allSaved('app'), allSaved('barcode'), allSaved('label')]);
  const storage = await testStorage().then(() => '', error => error.message);
  const read = health?.read ? ' Zoho was last read at ' + clock(health.read) + '.' : '';
  const checks = [
    check('Products and prices', products.length > 0 && (!zohoMode || !!health?.ready), !products.length ? noSavedProducts()
      : zohoMode && !health?.ready ? products.length + ' products saved, but Zoho has not been read completely yet.'
      : products.length + ' products saved' + (savedAt ? ' at ' + clock(savedAt) : '') + '. GST is already in the prices.'),
    check('Stall stock', inStock > 0, inStock ? inStock + ' products can be sold.' + read
      : 'No product has stock at the stall, so nothing can be billed. ' + (zohoMode ? 'Add stock at the stall location in Zoho.' : 'Add stock under Stall stock.') + read),
    ...(zohoMode ? [check('Stall lists', true, state.lists?.length
      ? state.lists.map(list => list.name + ': ' + list.products.length + (list.products.length === 1 ? ' product' : ' products')).join('; ') + ', saved' + (savedAt ? ' at ' + clock(savedAt) : '') + '.'
      : 'No stall list is open, so sales use the stall location stock. Make a list under Stall lists first if you are going to a stall.')] : []),
    check('Discount limit', Number.isInteger(maxDiscount), !Number.isInteger(maxDiscount) ? 'Not downloaded yet.' : maxDiscount === 100 ? 'No limit is set for cashiers.' : 'Cashiers can give up to ' + maxDiscount + '%.'),
    check('StallMate app', app, app ? 'Opens without internet.' : 'Not saved on this device yet.'),
    check('Barcode scanner', barcode && !!tested.barcode, barcode && tested.barcode ? 'Read a test barcode on this device.' : 'Not downloaded and tested yet.'),
    check('Label scanner', label && !!tested.label, label && tested.label ? 'Read a test label on this device.' : 'Not downloaded and tested yet.'),
    check('Saving sales', !storage, storage ? 'This device cannot save sales: ' + storage : 'A test entry was saved and read back.'),
    check('Sign-in', !!session && session.until > Date.now() + 60000, !session ? 'Sign in again with internet.'
      : (session.role === 'admin' ? 'Admin' : session.name) + ' can reopen the app offline until ' + clock(session.until) + '.'),
  ];
  readiness = checks;
  renderOffline();
  renderConnection();
  return checks;
}
function renderOfflineLists() {
  const lists = zohoMode ? state.lists ?? [] : [];
  byId('offline-lists').hidden = !lists.length;
  byId('offline-list-rows').replaceChildren(...lists.map(list => {
    const row = element('article', undefined, 'row');
    const label = element('div');
    const units = list.products.reduce((sum, product) => sum + product.stock, 0);
    label.append(element('strong', list.name), element('small', [list.order && 'Sales Order ' + list.order, list.locationName && 'stock from ' + list.locationName,
      list.products.length + (list.products.length === 1 ? ' product, ' : ' products, ') + units + (units === 1 ? ' unit left' : ' units left')].filter(Boolean).join(' · ')));
    const controls = element('div', undefined, 'controls');
    controls.append(button('Download again', async () => {
      if (!await syncRegister()) throw new Error('No internet, or the server did not answer. The list saved earlier still works.');
      await checkOffline();
      byId('notice').textContent = 'Stall list downloaded at ' + clock(Date.now()) + '.';
    }), button('Print list', () => printList({ name: list.name, order: list.order, place: list.locationName,
      rows: list.products.map(product => ({ name: product.name, sku: product.sku, price: product.price, taken: product.taken ?? product.stock, left: product.stock })) })));
    row.append(label, controls);
    return row;
  }));
}
function renderOffline() {
  renderOfflineLists();
  const missing = readiness.filter(check => !check.ok);
  byId('offline-state').textContent = preparing ? byId('offline-state').textContent
    : missing.length ? 'Not ready: ' + missing.map(check => check.name.toLowerCase()).join(', ') + '.' : 'Ready. You can bill on this device without internet.';
  byId('offline-state').className = missing.length || preparing ? 'offline-state' : 'offline-state good';
  byId('offline-checks').replaceChildren(...readiness.map(({ name, ok, detail }) => {
    const row = element('li', undefined, ok ? 'good' : 'bad');
    const label = element('div');
    label.append(element('strong', name), element('small', detail));
    row.append(element('span', ok ? '✓' : '!', 'mark'), label, element('span', ok ? 'Ready' : 'Not ready', 'result'));
    return row;
  }));
}
async function prepareOffline() {
  if (preparing) return;
  preparing = true;
  byId('prepare-offline').disabled = true;
  const step = text => { byId('offline-state').textContent = text; byId('offline-state').className = 'offline-state'; };
  let problem = '';
  try {
    renderConnection();
    if (!('serviceWorker' in navigator) || !('caches' in window)) throw new Error('This browser cannot keep the app for offline use. Use Chrome on Android or Safari on iPhone.');
    step('Downloading products, prices and stock…');
    while (syncing) await new Promise(resolve => setTimeout(resolve, 200));
    if (!await syncRegister()) throw new Error('The latest products could not be downloaded. Check the internet and try again.');
    step('Saving the app on this device…');
    await navigator.serviceWorker.ready;
    for (let tries = 0; !navigator.serviceWorker.controller && tries < 25; tries++) await new Promise(resolve => setTimeout(resolve, 200));
    await download('app');
    void navigator.storage?.persist?.();
    const tested = {};
    const attempt = async (name, action) => {
      try {
        await action();
        tested[name] = Date.now();
      } catch (error) {
        problem ||= error.message;
      }
    };
    step('Testing the barcode scanner…');
    await download('barcode');
    await attempt('barcode', testBarcodeReader);
    step('Downloading and testing the label scanner (about 7 MB the first time)…');
    await download('label');
    await attempt('label', testLabelReader);
    await transaction(data => { data.tested = tested; });
  } catch (error) {
    problem = error.message;
  } finally {
    preparing = false;
    if (role) await checkOffline();
    byId('prepare-offline').disabled = false;
  }
  if (problem) throw new Error(problem);
  byId('notice').textContent = readiness.every(check => check.ok) ? 'This device is ready for offline billing.' : 'Downloaded. Some points below still need attention.';
}
byId('prepare-offline').addEventListener('click', () => run(prepareOffline));
window.addEventListener('online', () => {
  setServer('checking');
  void syncRegister();
  if (!byId('sales').hidden) void run(loadDashboard);
});
window.addEventListener('offline', () => {
  setServer('offline');
  clearDashboard();
  if (byId('return-dialog').open) byId('return-dialog').close();
  if (byId('receipt-dialog').open) byId('receipt-dialog').close();
  byId('receipt').replaceChildren();
});
setInterval(() => { void syncRegister(); }, 15000);
setInterval(() => { if (role && !preparing) void checkOffline(); }, 60000);
setInterval(() => { if (!byId('sales').hidden && navigator.onLine) void run(loadDashboard); }, 15000);
network();
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('./sw.js').catch(() => { byId('network').textContent = 'Offline cache unavailable'; });
}
await run(async () => {
  await refresh();
  let session;
  try {
    if (state.signOut) {
      await api('logout', {});
      await transaction(data => { delete data.signOut; });
    }
    session = await api('session', undefined, CHECK_TIME);
      await keepBusiness(session);
    showPlan(session.plan || null);
  } catch (error) {
    const saved = state.session;
    if (!error.offline || !saved || saved.until < Date.now()) throw error;
    setRole(saved);
    void checkOffline();
    byId('notice').textContent = 'No connection. You can keep selling as ' + saved.name + '; sales are sent when the connection is back.';
    return;
  }
  if (!session.role) await keepSession(null);
  else if (state.session?.id !== session.id) await keepSession(session);
  setRole(session);
  showSetup(!!session.setup);
  if (!showStanding(session.standing, !!role)) return;
  if (role) void syncRegister().then(checkOffline);
});
