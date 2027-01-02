import { useStock, paidBy } from './register.js';
import assert from 'node:assert/strict';
import test from 'node:test';
import { addSale, addReturn, customerDetails, paise, productForBarcode, searchProducts, nextCatalogue, totalItems, billDiscount } from './register.js';

const product = (sku, price) => ({ sku, name: sku, price, stock: 4 });
const identity = id => ({ id, time: '2026-12-18T06:00:00Z' });

test('cash sale and split refunds conserve discounted revenue and stock', () => {
  const state = { products: [product('tea', 10001), product('oil', 9999)], sales: [] };
  addSale(state, new Map([['tea', 3], ['oil', 1]]), 101, 'Cash', false, identity('sale'));
  const [sale] = state.sales;
  assert.equal(sale.items.reduce((sum, item) => sum + item.net, 0), sale.total);
  assert.deepEqual(state.products.map(p => p.stock), [1, 3]);
  addReturn(state, 'sale', new Map([['tea', 1]]), false, identity('first'));
  addReturn(state, 'sale', new Map([['tea', 2], ['oil', 1]]), true, identity('second'));
  assert.equal(sale.returns.reduce((sum, refund) => sum + refund.total, 0), sale.total);
  assert.deepEqual(state.products.map(p => p.stock), [3, 4]);
  assert.throws(() => addReturn(state, 'sale', new Map([['tea', 1]]), true, identity('extra')), /quantity/);
});

test('unconfirmed payment and overselling leave stock untouched', () => {
  const state = { products: [product('tea', 10000)], sales: [] };
  assert.throws(() => addSale(state, new Map([['tea', 1]]), 0, 'UPI', false, identity('upi')), /Confirm/);
  assert.throws(() => addSale(state, new Map([['tea', 5]]), 0, 'Cash', false, identity('oversell')), /stock/);
  assert.equal(state.products[0].stock, 4);
  assert.equal(state.sales.length, 0);
});

test('money parses precisely and rejects unsupported precision', () => {
  assert.equal(paise('0.29'), 29);
  assert.equal(paise('12.5'), 1250);
  assert.throws(() => paise('0.001'));
});

test('barcode matching preserves leading zeroes and supports UPC-A decoder normalization', () => {
  const tea = { barcode: '036000291452', sku: 'tea' };
  const oil = { barcode: '0036000291452', sku: 'oil' };
  assert.equal(productForBarcode([tea, oil], '0036000291452'), oil);
  assert.equal(productForBarcode([tea], '0036000291452'), tea);
  assert.equal(productForBarcode([oil], '036000291452'), oil);
  assert.equal(productForBarcode([tea], '36000291452'), undefined);
  assert.equal(productForBarcode([{ barcode: '' }], ''), undefined);
});

test('a product sold from another Zoho location carries that location and never touches stall stock', () => {
  const stall = { sku: 'tea', name: 'Tea', price: 500, stock: 2, zoho: '11' };
  const elsewhere = { sku: 'oil', name: 'Oil', price: 1000, stock: 7, zoho: '12', location: '901', locationName: 'Head Office' };
  const products = [stall];
  const state = { products: [...products, { ...elsewhere }], sales: [] };
  addSale(state, new Map([['tea', 1], ['oil', 3]]), 0, 'Cash', false, identity('mixed'));
  const [sale] = state.sales;
  assert.deepEqual(sale.items.map(item => [item.sku, item.location ?? null, item.locationName ?? null]),
    [['tea', null, null], ['oil', '901', 'Head Office']]);
  assert.equal(stall.stock, 1);
  assert.equal(elsewhere.stock, 7); // the caller passes a copy, so its own record is untouched
  // Asking for more than that location has is refused.
  const again = { products: [{ ...elsewhere }], sales: [] };
  assert.throws(() => addSale(again, new Map([['oil', 8]]), 0, 'Cash', false, identity('too-many')), /stock/);
});

test('restocking a refund of goods from another location leaves stall stock alone', () => {
  const tea = { sku: 'tea', name: 'Tea', price: 500, stock: 2, zoho: '11' };
  const state = { products: [tea, { sku: 'oil', name: 'Oil', price: 1000, stock: 5, zoho: '12', location: '901', locationName: 'Head Office' }], sales: [] };
  addSale(state, new Map([['tea', 1], ['oil', 2]]), 0, 'Cash', false, identity('sale'));
  state.products = [tea]; // the device only keeps stall stock
  addReturn(state, 'sale', new Map([['tea', 1], ['oil', 2]]), true, identity('refund'));
  assert.equal(tea.stock, 2);
  assert.equal(state.sales[0].returns[0].total, 2500);
});

test('customer details are optional and checked before saving', () => {
  assert.equal(customerDetails({ name: ' ', phone: '', email: '' }), undefined);
  assert.deepEqual(customerDetails({ name: ' Priya  S ', phone: '+91 98765 43210' }), { name: 'Priya S', phone: '+91 98765 43210' });
  assert.deepEqual(customerDetails({ email: 'priya@example.com' }), { email: 'priya@example.com' });
  assert.throws(() => customerDetails({ phone: '12ab' }), /phone/);
  assert.throws(() => customerDetails({ phone: '123' }), /phone/);
  assert.throws(() => customerDetails({ email: 'priya@' }), /email/);
});

const saved = [
  { sku: 'FW1', name: 'Green Tea Facewash - 100mL', price: 17700, zoho: '1', barcode: '8901234567890', stock: 4 },
  { sku: 'SO1', name: 'Rose & Vettiver Scrub Soap', price: 9900, zoho: '2', barcode: '', stock: 0 },
  { sku: 'OL1', name: 'Sesame Oil- 200mL', price: 20000, zoho: '3', barcode: '', stock: 2 },
];
test('offline search finds partial names in any order, SKUs and barcodes', () => {
  const find = text => searchProducts(saved, text).map(item => item.sku);
  for (const text of ['wash green', 'face wash', 'facew', 'TSLC green tea', 'fw1', '8901234567890', '34567', 'GREEN  TEA']) assert.deepEqual(find(text), ['FW1'], text);
  assert.deepEqual(find('vettiver rose'), ['SO1']);
  assert.deepEqual(find('lavender'), []);
  assert.deepEqual(find('%%'), []);
  assert.deepEqual(find(''), ['FW1', 'SO1', 'OL1']);
  assert.deepEqual(find('o').at(-1), 'SO1'); // out of stock comes last
});
test('a short answer while Zoho is being read never empties the saved list', () => {
  const answer = (skus, ready) => ({ products: saved.filter(item => skus.includes(item.sku) && item.stock), everything: saved.filter(item => skus.includes(item.sku)), zoho: { ready } });
  assert.equal(nextCatalogue(saved, answer([], false)).length, 3);
  assert.equal(nextCatalogue(saved, answer(['FW1'], false)).length, 3);
  assert.deepEqual(nextCatalogue(saved, answer(['FW1'], true)).map(item => item.sku), ['FW1']);
  const next = nextCatalogue([], answer(['FW1', 'SO1'], true), [{ items: [{ sku: 'FW1', quantity: 3 }] }]);
  assert.deepEqual(next.map(item => [item.sku, item.stock, item.listed]), [['FW1', 1, true], ['SO1', 0, false]]);
});

test('report rows add up per cashier and product, best seller first', () => {
  const row = (cashier, sku, sold, returned, amount) => ({ day: '2026-12-29', cashier, cashierName: cashier.toUpperCase(), sku, name: 'Product ' + sku, sold, returned, amount });
  const rows = [row('a', 'x', 2, 0, 200), row('b', 'x', 5, 1, 400), row('a', 'y', 0, 1, -50), row('a', 'x', 1, 0, 100)];
  assert.deepEqual(totalItems(rows, 'cashier').map(group => [group.name, group.sold, group.returned, group.net, group.amount]), [['B', 5, 1, 4, 400], ['A', 3, 1, 2, 250]]);
  assert.deepEqual(totalItems(rows, 'sku').map(group => [group.name, group.net]), [['Product x', 7], ['Product y', -1]]);
  assert.deepEqual(totalItems([], 'sku'), []);
});

test('a discount is typed in rupees or percent', () => {
  assert.equal(billDiscount('59.75', '₹', 23900), 5975);
  assert.equal(billDiscount('25', '%', 23900), 5975);
  assert.equal(billDiscount(' 12.5 % ', '%', 23900), 2987); // 2987.5 is never rounded above 12.5%
  assert.deepEqual([billDiscount('0', '%', 23900), billDiscount('100', '%', 23900), billDiscount('10', '%', 0)], [0, 23900, 0]);
  for (let limit = 1; limit <= 100; limit++) for (const subtotal of [1, 99, 17701, 23900, 99999]) assert.ok(billDiscount(String(limit), '%', subtotal) * 100 <= subtotal * limit);
  for (const wrong of ['', '101', '-5', 'abc', '1.234', '100.01']) assert.throws(() => billDiscount(wrong, '%', 23900));
  assert.throws(() => billDiscount('25%', '₹', 23900));
});

test('a discount on single items stays on those items', () => {
  const stock = () => ({ products: [{ sku: 'tea', name: 'Tea', price: 1000, stock: 9 }, { sku: 'oil', name: 'Oil', price: 2500, stock: 9 }], sales: [] });
  const state = stock();
  addSale(state, new Map([['tea', 3], ['oil', 1]]), new Map([['tea', 0], ['oil', 400]]), 'Cash', false, { id: 'a' });
  const [sale] = state.sales;
  assert.deepEqual(sale.items.map(item => [item.net, item.discount]), [[3000, undefined], [2100, 400]]);
  assert.deepEqual([sale.discount, sale.total], [400, 5100]);
  addReturn(state, 'a', new Map([['oil', 1]]), true, { id: 'r' });
  assert.equal(sale.returns[0].total, 2100);
  const none = stock();
  addSale(none, new Map([['tea', 1]]), new Map([['tea', 0]]), 'Cash', false, { id: 'b' });
  assert.deepEqual([none.sales[0].discount, none.sales[0].total], [0, 1000]);
  assert.throws(() => addSale(stock(), new Map([['tea', 1]]), new Map([['tea', 1001]]), 'Cash', false, { id: 'c' }), /more than its price/);
});

test('reads a product spreadsheet, and says which row is wrong', async () => {
  const { productsFromCsv } = await import('./register.js');
  assert.deepEqual(productsFromCsv('\uFEFFName;SKU;Price;Stock\r\n"Soap; big";S1;₹ 1,200.50;4\r\n\r\nOil;O1;99;\r\n'), [
    { name: 'Soap; big', sku: 'S1', barcode: '', price: 120050, stock: 4 }, { name: 'Oil', sku: 'O1', barcode: '', price: 9900, stock: null }]);
  assert.deepEqual(productsFromCsv('Item name,Code,Rate,Barcode\n"The ""best"" soap",S1,10,8901')[0], { name: 'The "best" soap', sku: 'S1', barcode: '8901', price: 1000, stock: null });
  assert.throws(() => productsFromCsv('Name,Price\nSoap,1'), /column called SKU/);
  assert.throws(() => productsFromCsv('Name,SKU,Price\nSoap,S1,1\nOil,O1,abc'), /Row 3: check the price/);
  assert.throws(() => productsFromCsv('Name,SKU,Price,Barcode\nSoap,S1,1,8.90E+12'), /shortened by Excel/);
  assert.throws(() => productsFromCsv('Name,SKU,Price,Stock\nSoap,S1,1,2.5'), /whole number/);
  assert.throws(() => productsFromCsv('Name,SKU,Price\n'), /no products/);
});

test('a device moves to the first stall list, and asks when there are several', () => {
  const list = id => ({ id, products: [{ sku: id, stock: 1 }] });
  const state = { mainProducts: [{ sku: 'main', stock: 9 }], lists: [] };
  const sku = () => state.products.map(product => product.sku).join();
  useStock(state);
  assert.equal(sku(), 'main');
  state.lists = [list('a')];
  useStock(state);
  assert.deepEqual([state.list, sku()], ['a', 'a']);
  state.office = true;
  useStock(state);
  assert.deepEqual([state.list, sku()], ['a', 'main']);
  state.office = false;
  useStock(state);
  assert.equal(sku(), 'a');
  state.lists = [];
  useStock(state);
  state.list = 'a';
  state.lists = [list('x'), { ...list('a2'), follows: 'a' }];
  useStock(state);
  assert.equal(sku(), 'a2');
  state.list = undefined;
  state.lists = [list('b'), list('c')];
  useStock(state);
  assert.deepEqual([state.list, sku()], [undefined, '']);
  useStock(state, 'c');
  assert.equal(sku(), 'c');
});

test('a bill can be paid partly in cash and the rest by UPI', () => {
  const state = { products: [{ sku: 'A', name: 'A', price: 10000, stock: 5 }], sales: [] };
  const cart = new Map([['A', 3]]);
  assert.throws(() => addSale(state, cart, 0, 'Split', true, { id: '1', split: { Cash: 10000, UPI: 10000 } }), /add up to the total/);
  assert.throws(() => addSale(state, cart, 0, 'Split', true, { id: '1', split: { Cash: 30000, UPI: 0 } }), /each way/);
  assert.equal(state.products[0].stock, 5);
  addSale(state, cart, 0, 'Split', true, { id: '1', split: { Cash: 10000, UPI: 20000 } });
  assert.deepEqual(paidBy(state.sales[0]), [['Cash', 10000], ['UPI', 20000]]);
  assert.deepEqual(paidBy(state.sales[0], 10001), [['Cash', 3334], ['UPI', 6667]]);
  assert.deepEqual(paidBy({ payment: 'UPI', total: 500 }), [['UPI', 500]]);
  addSale(state, new Map([['A', 1]]), 0, 'Cash', false, { id: '2', split: { Cash: 1 } });
  assert.equal(state.sales[0].split, undefined);
});
