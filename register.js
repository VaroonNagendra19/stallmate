export function paise(input) {
  const value = String(input).trim();
  if (!/^\d{1,7}(\.\d{1,2})?$/.test(value)) throw new Error('Enter a valid rupee amount with up to two decimal places.');
  const [rupees, fraction = ''] = value.split('.');
  return Number(rupees) * 100 + Number(fraction.padEnd(2, '0'));
}

/** The discount in paise, from rupees or a percentage of the bill. A part of a paisa is dropped, so 25% never becomes more than 25%. */
export function billDiscount(input, unit, subtotal) {
  if (unit !== '%') return paise(input);
  const value = String(input).trim().replace(/\s*%$/, '');
  if (!/^\d{1,3}(\.\d{1,2})?$/.test(value) || Number(value) > 100) throw new Error('Enter a discount from 0 to 100%.');
  return Math.floor(subtotal * Math.round(Number(value) * 100) / 10000);
}

/** Optional customer details for a sale; undefined when nothing was entered. */
export function customerDetails({ name = '', phone = '', email = '' }) {
  const clean = value => value.replace(/\s+/g, ' ').trim();
  const customer = { name: clean(name), phone: clean(phone), email: clean(email) };
  if (customer.phone && (!/^\+?[\d\s().-]+$/.test(customer.phone) || !/^\d{7,15}$/.test(customer.phone.replace(/\D/g, '')))) {
    throw new Error('Check the customer phone number, or leave it empty.');
  }
  if (customer.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(customer.email)) throw new Error('Check the customer email, or leave it empty.');
  const entered = Object.fromEntries(Object.entries(customer).filter(([, value]) => value));
  return Object.keys(entered).length ? entered : undefined;
}

/**
 * How a sale was paid, as [[method, paise], …]. "total" is what is left after returns: each way loses its share,
 * and the paise lost to rounding go to the first way.
 */
export function paidBy(sale, total = sale.total) {
  const paid = sale.payment === 'Split' ? Object.entries(sale.split) : [[sale.payment, sale.total]];
  if (total === sale.total || !sale.total) return paid;
  const shares = paid.map(([method, amount]) => [method, Math.floor(amount * total / sale.total)]);
  shares[0][1] += total - shares.reduce((sum, [, amount]) => sum + amount, 0);
  return shares;
}

/** "discount" is an amount off the whole bill, or a Map from SKU to the amount off that product's line. */
export function addSale(state, cart, discount, payment, confirmed, identity) {
  if (!cart.size) throw new Error('Add a product to the sale.');
  if (payment !== 'Cash' && !confirmed) throw new Error('Confirm the payment first.');
  const items = Array.from(cart, ([sku, quantity]) => {
    const product = state.products.find(item => item.sku === sku);
    if (!Number.isSafeInteger(quantity) || quantity < 1 || !product || product.stock < quantity) {
      throw new Error('Available stock has changed. Review the cart.');
    }
    const line = { sku, quantity, price: product.price, name: product.name, zoho: product.zoho };
    // A product sold from another Zoho location (not the stall) carries that location to the invoice.
    if (product.location) Object.assign(line, { location: product.location, locationName: product.locationName });
    return line;
  });
  const subtotal = items.reduce((sum, item) => sum + item.price * item.quantity, 0);
  const perItem = discount instanceof Map;
  if (perItem) {
    for (const item of items) {
      const off = discount.get(item.sku) ?? 0;
      if (off > item.price * item.quantity) throw new Error('The discount on ' + item.name + ' is more than its price.');
      if (off) item.discount = off;
    }
    discount = items.reduce((sum, item) => sum + (item.discount ?? 0), 0);
  }
  if (discount > subtotal) throw new Error('Discount cannot exceed the subtotal.');
  // Checked before any stock is taken off, so a refused sale changes nothing.
  const total = subtotal - discount;
  if (payment === 'Split') {
    // Part paid one way, the rest another. Both parts are needed, and they must make up the total.
    const parts = Object.entries(identity.split ?? {});
    if (parts.length !== 2 || parts.some(([, amount]) => !Number.isSafeInteger(amount) || amount <= 0)) throw new Error('Enter how much is paid each way.');
    if (parts.reduce((sum, [, amount]) => sum + amount, 0) !== total) throw new Error('The two amounts must add up to the total.');
  } else delete identity.split;
  // Round the cumulative share so all line discounts sum exactly to the bill discount.
  let running = 0;
  let allocated = 0;
  for (const item of items) {
    running += item.price * item.quantity;
    const cumulative = subtotal ? Number((BigInt(discount) * BigInt(running) + BigInt(Math.floor(subtotal / 2))) / BigInt(subtotal)) : 0;
    item.net = item.price * item.quantity - (perItem ? item.discount ?? 0 : cumulative - allocated);
    allocated = cumulative;
    state.products.find(product => product.sku === item.sku).stock -= item.quantity;
  }
  state.sales.unshift({ ...identity, items, discount, subtotal, total, payment, returns: [], sync: 'local' });
}

export function addReturn(state, saleId, quantities, restock, identity) {
  const sale = state.sales.find(item => item.id === saleId);
  if (!sale) throw new Error('The original sale is unavailable.');
  const items = sale.items.flatMap(item => {
    const quantity = quantities.get(item.sku) ?? 0;
    const previous = sale.returns.flatMap(refund => refund.items).filter(line => line.sku === item.sku);
    const returned = previous.reduce((sum, line) => sum + line.quantity, 0);
    if (!Number.isSafeInteger(quantity) || quantity < 0 || quantity + returned > item.quantity) {
      throw new Error('Return quantity exceeds the remaining units.');
    }
    if (!quantity) return [];
    const amount = Math.floor(item.net * (returned + quantity) / item.quantity) - previous.reduce((sum, line) => sum + line.amount, 0);
    return [{ sku: item.sku, name: item.name, quantity, amount }];
  });
  if (!items.length) throw new Error('Enter at least one return quantity.');
  if (restock) {
    for (const item of items) {
      // Only stall stock is kept on the device; goods sold from another location go back there in Zoho.
      const line = sale.items.find(entry => entry.sku === item.sku);
      const product = state.products.find(entry => entry.sku === item.sku);
      if (product && !line.location) product.stock += item.quantity;
    }
  }
  sale.returns.push({ ...identity, items, restock, total: items.reduce((sum, item) => sum + item.amount, 0), sync: 'local' });
}

export function productForBarcode(products, input) {
  const barcode = input.trim();
  if (!barcode) return undefined;
  const exact = products.find(item => item.barcode === barcode);
  if (exact) return exact;
  // A decoder can report a UPC-A as the equivalent EAN-13 with a leading zero.
  if (/^\d{12}$/.test(barcode)) return products.find(item => item.barcode === '0' + barcode);
  if (/^0\d{12}$/.test(barcode)) return products.find(item => item.barcode === barcode.slice(1));
  return undefined;
}

const plain = text => String(text ?? '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

/** Products whose name, SKU or barcode holds every word typed, in any order. "face wash" also finds "Facewash". */
export function searchProducts(products, text) {
  const query = plain(text).replace(/^tslc\b/, '').trim();
  const words = query.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  if (!words.length) return query ? [] : [...products];
  const joined = words.join('');
  const found = products.filter(item => {
    const fields = [item.name, item.sku, item.barcode].map(plain);
    const all = fields.join(' ');
    return words.every(word => all.includes(word)) || (joined.length >= 4 && fields.some(field => field.replace(/[^\p{L}\p{N}]+/gu, '').includes(joined)));
  });
  const exact = item => [item.sku, item.barcode].some(code => code && plain(code) === query);
  const rank = item => (exact(item) ? 0 : 2) + (item.stock > 0 ? 0 : 1);
  return found.sort((a, b) => rank(a) - rank(b));
}

/**
 * The product list to keep on the device after an answer from the server. While the server is still reading Zoho its
 * list can be empty or short, so products already saved are kept until it has read them all.
 */
export function nextCatalogue(saved, answer, pending = []) {
  const unsent = new Map();
  for (const sale of pending) for (const line of sale.items) unsent.set(line.sku, (unsent.get(line.sku) ?? 0) + line.quantity);
  const atStall = new Set(answer.products.map(item => item.sku));
  // "listed" products show at checkout without searching; the others are found by search or scan.
  const products = (answer.everything ?? answer.products).map(item => ({
    ...item, listed: atStall.has(item.sku), stock: Math.max(item.stock - (unsent.get(item.sku) ?? 0), 0),
  }));
  if (answer.zoho && !answer.zoho.ready) {
    const received = new Set(products.map(item => item.sku));
    products.push(...saved.filter(item => item.zoho && !received.has(item.sku)));
  }
  return products;
}

/** Products from a CSV file with a heading row: what the server needs, in paise. Problems name the row, as a spreadsheet counts it. */
export function productsFromCsv(text) {
  const rows = [];
  let row = [], cell = '', quoted = false;
  const input = text.replace(/^\uFEFF/, '');
  const separator = (/^[^\r\n]*/.exec(input)[0].match(/;/g) ?? []).length > (/^[^\r\n]*/.exec(input)[0].match(/,/g) ?? []).length ? ';' : ',';
  for (let at = 0; at <= input.length; at++) {
    const letter = input[at];
    if (quoted && letter !== undefined) {
      if (letter !== '"') cell += letter;
      else if (input[at + 1] === '"') { cell += '"'; at++; } else quoted = false;
    } else if (letter === '"' && !cell) quoted = true;
    else if (letter === separator || letter === '\n' || letter === undefined) {
      row.push(cell.trim());
      cell = '';
      if (letter !== separator) { rows.push(row); row = []; }
    } else cell += letter === '\r' ? '' : letter;
  }
  const head = (rows.shift() ?? []).map(name => name.toLowerCase().replace(/[^a-z]/g, ''));
  const column = (...names) => head.findIndex(name => names.includes(name));
  const at = { name: column('name', 'productname', 'product', 'item', 'itemname'), sku: column('sku', 'code', 'itemcode', 'productcode'),
    price: column('price', 'sellingprice', 'rate', 'mrp', 'pricers', 'priceinr'), barcode: column('barcode', 'ean', 'upc'), stock: column('stock', 'quantity', 'qty', 'startingquantity') };
  for (const key of ['name', 'sku', 'price']) if (at[key] < 0) throw new Error('The file needs a column called ' + { name: 'Name', sku: 'SKU', price: 'Price' }[key] + ' in its first row.');
  const products = [];
  for (const [number, cells] of rows.entries()) {
    if (!cells.some(Boolean)) continue;
    const get = key => at[key] < 0 ? '' : cells[at[key]] ?? '';
    const where = 'Row ' + (number + 2) + ': ';
    // Excel turns a long barcode into 8.90E+12 and the real digits are lost.
    if (/^\d(\.\d+)?E\+\d+$/i.test(get('barcode'))) throw new Error(where + 'the barcode was shortened by Excel. Make that column Text or a whole number, then save again.');
    let price;
    try { price = paise(get('price').replace(/^(₹|rs\.?|inr)\s*/i, '').replaceAll(',', '')); } catch { throw new Error(where + 'check the price.'); }
    const stock = get('stock').replaceAll(',', '');
    if (stock && !/^\d+(\.0+)?$/.test(stock)) throw new Error(where + 'the stock has to be a whole number.');
    if (!get('name') || !get('sku')) throw new Error(where + 'the name or SKU is empty.');
    products.push({ name: get('name'), sku: get('sku'), barcode: get('barcode'), price, stock: stock ? Number(stock) : null });
  }
  if (!products.length) throw new Error('The file has no products under its first row.');
  return products;
}

/** The products of an open stall list on this device: what the server says is left, less sales not yet uploaded. */
export function listProducts(list, pending = []) {
  return nextCatalogue([], { products: list.products }, pending.filter(sale => sale.list === list.id));
}

/**
 * Chooses which stock the register sells from: a stall list, or the location itself when no list is open.
 * An office sale always sells from the location, whatever lists are open.
 */
export function useStock(state, choice) {
  const lists = state.lists ?? [];
  if (choice !== undefined) state.list = choice;
  // A list that was closed for the day goes on as tomorrow's.
  if (!lists.some(list => list.id === state.list)) state.list = state.list && lists.find(list => list.follows === state.list)?.id;
  // With one list there is nothing to choose; with more, the seller has to say which.
  if (!state.list && lists.length === 1) state.list = lists[0].id;
  state.products = !lists.length || state.office ? state.mainProducts ?? state.products ?? [] : lists.find(list => list.id === state.list)?.products ?? [];
}

/** Adds up report rows by the given key, largest first. Each group keeps its rows. */
export function totalItems(rows, key) {
  const groups = new Map();
  for (const row of rows) {
    const group = groups.get(row[key]) ?? { key: row[key], rows: [], sold: 0, returned: 0, amount: 0 };
    group.rows.push(row);
    group.name = key === 'cashier' ? row.cashierName : row.name;
    group.sold += row.sold;
    group.returned += row.returned;
    group.amount += row.amount;
    groups.set(row[key], group);
  }
  for (const group of groups.values()) group.net = group.sold - group.returned;
  return [...groups.values()].sort((a, b) => b.net - a.net || b.amount - a.amount || String(a.name).localeCompare(String(b.name)));
}
