// Our admin page: approve new shops, set their plan, pause them, and make a new password link.
const byId = id => document.getElementById(id);
const make = (tag, text, className) => Object.assign(document.createElement(tag), { textContent: text ?? '', className: className ?? '' });
const day = value => value ? new Date(value.length === 10 ? value + 'T00:00' : value).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : 'None yet';
const STATES = { waiting: 'Waiting for you', trial: 'Free days', active: 'On a plan', ended: 'Days over', paused: 'Paused' };
const PLANS = { starter: 'Starter', growth: 'Growth', business: 'Business', custom: 'Custom' };
let shops = [], filter = 'all', setup = false, parts = [];
const may = part => parts.includes(part);

async function api(path, body) {
  const response = await fetch('/api/' + path, body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .catch(() => { throw new Error('No answer. Check the internet connection and try again.'); });
  const data = await response.json().catch(() => ({ error: 'Something went wrong. Try again in a moment.' }));
  if (response.status === 401 && path !== 'login') await start();
  if (!response.ok) throw new Error(data.error);
  return data;
}

async function run(action) {
  byId('problem').hidden = true;
  try {
    await action();
  } catch (error) {
    byId('problem').textContent = error.message;
    byId('problem').hidden = false;
  }
}

async function start() {
  const session = await (await fetch('/api/session')).json();
  setup = session.setup;
  parts = session.parts ?? [];
  byId('change-password').hidden = !!session.name;
  byId('who').textContent = session.name ?? '';
  for (const link of document.querySelectorAll('.all-apps')) link.href = session.hub;
  byId('parts').lastElementChild.hidden = !may('support');
  byId('sign-in').hidden = session.signedIn;
  byId('account').hidden = byId('parts').hidden = !session.signedIn;
  if (!session.signedIn) for (const part of ['shops', 'tickets', 'ticket']) byId(part).hidden = true;
  document.dispatchEvent(new CustomEvent('signed-in', { detail: session }));
  byId('code-box').hidden = !setup;
  byId('sign-in-title').textContent = setup ? 'Choose the admin password' : 'Sign in';
  byId('sign-in-form').elements.password.autocomplete = setup ? 'new-password' : 'current-password';
  if (session.signedIn) await load();
}

async function load() {
  shops = await api('shops');
  draw();
}

function draw() {
  const fresh = shops.filter(shop => shop.state === 'waiting').length;
  byId('waiting-count').hidden = !fresh;
  byId('waiting-count').textContent = fresh;
  const count = state => shops.filter(shop => shop.state === state).length;
  byId('totals').replaceChildren(...[['All shops', shops.length], ['Waiting for you', count('waiting')], ['In free days', count('trial')], ['On a plan', count('active')]].map(([name, number]) => {
    const tile = make('div', '', 'tile');
    tile.append(make('b', number), make('span', name));
    return tile;
  }));
  byId('filters').replaceChildren(...[['all', 'All'], ...Object.entries(STATES)].map(([key, name]) => {
    const button = make('button', name);
    button.type = 'button';
    button.setAttribute('aria-pressed', String(filter === key));
    button.addEventListener('click', () => { filter = key; draw(); });
    return button;
  }));
  const words = byId('find').value.trim().toLowerCase();
  const found = shops.filter(shop => (filter === 'all' || shop.state === filter) && [shop.name, shop.owner, shop.email, shop.phone, shop.code].some(text => text?.toLowerCase().includes(words)));
  byId('list').replaceChildren(...(found.length ? found.map(card) : [make('p', shops.length ? 'No shop fits this.' : 'No shops yet. A new one shows here as soon as it signs up.')]));
}

function card(shop) {
  const box = make('article', '', 'shop'), top = make('div', '', 'top'), names = make('div'), facts = make('dl'), buttons = make('div', '', 'row');
  names.append(make('h2', shop.name), make('small', shop.code));
  top.append(names, make('span', STATES[shop.state], 'pill ' + shop.state));
  const plan = shop.plan ? PLANS[shop.plan] + (shop.price ? ' · ₹' + (shop.price / 100).toLocaleString('en-IN') + ' a month' : '') : shop.state === 'waiting' ? 'Not started' : 'Free days, everything open';
  for (const [name, value] of [['Owner', shop.owner], ['Email', shop.email], ['Phone', shop.phone], ['Signed up', day(shop.created)], ['Plan', plan],
    ['Last day', shop.until ? day(shop.until) : shop.plan ? 'No last day' : 'Not started'], ['Cashiers', shop.cashiers + (shop.limit ? ' of ' + shop.limit : '')], ['Last sale', day(shop.lastSale)]]) {
    if (value === undefined) continue;
    const pair = make('div');
    pair.append(make('dt', name), make('dd', value));
    facts.append(pair);
  }
  const add = (name, action, main) => {
    const button = make('button', name, main ? 'primary' : '');
    button.type = 'button';
    button.addEventListener('click', () => run(action));
    buttons.append(button);
  };
  const act = (action, more) => api('shops', { code: shop.code, action, ...more }).then(async answer => { await load(); return answer; });
  if (shop.state === 'waiting') { if (may('approve')) add('Approve, 15 days free', () => act('approve'), true); }
  else if (may('money')) {
    add(shop.plan ? 'Change plan' : 'Set plan', () => setPlan(shop, act), !shop.plan);
    if (!shop.plan && shop.state !== 'paused') add('More free days', () => ask('More free days for ' + shop.name, [['days', 'Days to add', { type: 'number', min: 1, max: 90, value: 7 }]], ({ days }) => act('extend', { days: Number(days) })));
    if (shop.state === 'paused') add('Start again', () => act('resume'));
    else add('Pause', () => ask('Pause ' + shop.name + '?', [['', 'Cashiers can no longer bill. The owner can still see past sales.']], () => act('pause'), 'Pause'));
  }
  if (may('approve')) add('New password link', () => ask('New password link for ' + shop.name, [['', 'The owner opens the link and chooses a new password. It works once, for 24 hours. Send it only to ' + shop.email + ' or ' + shop.phone + '.']], async () => {
    const { path } = await act('password-link');
    const link = shopAddress() + path;
    await ask('Copy this link', [['link', 'Shown only once', { value: link, readOnly: true }]], () => navigator.clipboard.writeText(link), 'Copy');
  }, 'Make link'));
  const history = make('details');
  history.append(make('summary', 'History'), ...shop.events.map(event => make('div', new Date(event.time).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) + ' · ' + event.what)));
  box.append(top, facts, buttons, ...(shop.events.length ? [history] : []));
  return box;
}

// The shops' address is this one without "-admin".
const shopAddress = () => location.origin.replace('-admin.', '.');

function setPlan(shop, act) {
  return ask('Plan for ' + shop.name, [
    ['plan', 'Plan', { options: PLANS, value: shop.plan ?? 'starter' }],
    ['until', 'Last day (empty: no last day)', { type: 'date', value: shop.plan ? shop.until ?? '' : '' }],
    ['cashiers', 'Cashiers (Custom only)', { type: 'number', min: 1, max: 1000, value: shop.limit ?? '', custom: true }],
    ['price', 'Price a month in ₹, before GST (Custom only)', { type: 'number', min: 0, step: '0.01', value: shop.price ? shop.price / 100 : '', custom: true }],
  ], ({ plan, until, cashiers, price }) => act('plan', { plan, until: until || null, ...(plan === 'custom' && { cashiers: Number(cashiers), price: price === '' ? null : Math.round(Number(price) * 100) }) }));
}

/** One small window for every question. Fields: [name, label, settings], or ['', text]. It stays open when the save fails. */
function ask(title, fields, save, button = 'Save') {
  const dialog = byId('ask'), form = dialog.querySelector('form'), error = dialog.querySelector('.error');
  return new Promise(resolve => {
    dialog.querySelector('h2').textContent = title;
    form.querySelector('.primary').textContent = button;
    error.hidden = true;
    byId('ask-fields').replaceChildren(...fields.map(([name, label, { options, custom, ...more } = {}]) => {
      if (!name) return make('p', label);
      const box = make('label', label), input = document.createElement(options ? 'select' : 'input');
      if (options) input.append(...Object.entries(options).map(([value, text]) => new Option(text, value)));
      Object.assign(input, more, { name });
      if (custom) box.dataset.custom = '';
      box.append(input);
      return box;
    }));
    const plan = form.elements.plan, fit = () => { for (const box of form.querySelectorAll('[data-custom]')) box.hidden = plan.value !== 'custom'; };
    if (plan) { plan.onchange = fit; fit(); }
    form.onsubmit = async event => {
      event.preventDefault();
      if (event.submitter?.value === 'cancel') return dialog.close();
      const values = Object.fromEntries(new FormData(form));
      try {
        dialog.close();
        await save(values);
      } catch (cause) {
        error.textContent = cause.message;
        error.hidden = false;
        dialog.showModal();
        return;
      }
      resolve();
    };
    dialog.onclose = () => { if (error.hidden) setTimeout(resolve); };
    dialog.showModal();
  });
}

byId('find').addEventListener('input', draw);
byId('sign-in-form').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  run(async () => {
    const password = form.elements.password.value;
    if (setup) await api('setup', { code: form.elements.code.value, password });
    await api('login', { password });
    form.reset();
    await start();
  });
});
byId('sign-out').addEventListener('click', () => run(async () => { await api('logout', {}); await start(); }));
byId('change-password').addEventListener('click', () => run(() => ask('Change the admin password', [
  ['currentPassword', 'Current password', { type: 'password', required: true, autocomplete: 'current-password' }],
  ['newPassword', 'New password (at least 12 characters)', { type: 'password', required: true, minLength: 12, autocomplete: 'new-password' }],
], values => api('password', values))));
run(start);
setInterval(() => { if (!byId('shops').hidden && !byId('ask').open) run(load); }, 60000);
