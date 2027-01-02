// The frame and the pieces of StaffClock's admin, shared by the admin page of every app (see look.css). Everything is under `Look`.
const Look = (() => {
  const ICONS = {
    overview: "<rect width='7' height='9' x='3' y='3' rx='1'/><rect width='7' height='5' x='14' y='3' rx='1'/><rect width='7' height='9' x='14' y='12' rx='1'/><rect width='7' height='5' x='3' y='16' rx='1'/>",
    companies: "<path d='M10 12h4'/><path d='M10 8h4'/><path d='M14 21v-3a2 2 0 0 0-4 0v3'/><path d='M6 10H4a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-2'/><path d='M6 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16'/>",
    support: "<circle cx='12' cy='12' r='10'/><path d='m4.93 4.93 4.24 4.24'/><path d='m14.83 9.17 4.24-4.24'/><path d='m14.83 14.83 4.24 4.24'/><path d='m9.17 14.83-4.24 4.24'/><circle cx='12' cy='12' r='4'/>",
    rupee: "<path d='m14 20-8-8h4c5.333 0 5.333-8 0-8'/><path d='M6 4h12'/><path d='M6 8h12'/>",
    terms: "<path d='M10.5 22H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.706.706l3.588 3.588A2.4 2.4 0 0 1 20 8v6'/><path d='M14 2v5a1 1 0 0 0 1 1h5'/><path d='m14 20 2 2 4-4'/>",
    users: "<path d='M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2'/><path d='M16 3.128a4 4 0 0 1 0 7.744'/><path d='M22 21v-2a4 4 0 0 0-3-3.87'/><circle cx='9' cy='7' r='4'/>",
    hourglass: "<path d='M5 22h14'/><path d='M5 2h14'/><path d='M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22'/><path d='M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2'/>",
    alert: "<path d='m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3'/><path d='M12 9v4'/><path d='M12 17h.01'/>",
    right: "<path d='m9 18 6-6-6-6'/>",
    down: "<path d='m6 9 6 6 6-6'/>",
    back: "<path d='m12 19-7-7 7-7'/><path d='M19 12H5'/>",
    next: "<path d='M5 12h14'/><path d='m12 5 7 7-7 7'/>",
    search: "<path d='m21 21-4.34-4.34'/><circle cx='11' cy='11' r='8'/>",
    x: "<path d='M18 6 6 18'/><path d='m6 6 12 12'/>",
    more: "<circle cx='12' cy='12' r='1'/><circle cx='19' cy='12' r='1'/><circle cx='5' cy='12' r='1'/>",
    shield: "<path d='M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z'/><path d='m9 12 2 2 4-4'/>",
    lock: "<rect width='18' height='11' x='3' y='11' rx='2' ry='2'/><path d='M7 11V7a5 5 0 0 1 10 0v4'/>",
    out: "<path d='m16 17 5-5-5-5'/><path d='M21 12H9'/><path d='M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4'/>",
    mail: "<path d='m22 7-8.991 5.727a2 2 0 0 1-2.009 0L2 7'/><rect x='2' y='4' width='20' height='16' rx='2'/>",
    phone: "<path d='M13.832 16.568a1 1 0 0 0 1.213-.303l.355-.465A2 2 0 0 1 17 15h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2A18 18 0 0 1 2 4a2 2 0 0 1 2-2h3a2 2 0 0 1 2 2v3a2 2 0 0 1-.8 1.6l-.468.351a1 1 0 0 0-.292 1.233 14 14 0 0 0 6.392 6.384'/>",
    send: "<path d='M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-.024.937l7.93 3.18a2 2 0 0 1 1.112 1.11z'/><path d='m21.854 2.147-10.94 10.939'/>",
    addDays: "<path d='M16 18h6'/><path d='M16 2v3'/><path d='M19 15v6'/><path d='M21 11.5V5a2 2 0 00-2-2H5a2 2 0 00-2 2v14a2 2 0 002 2h8.3'/><path d='M3 9h18'/><path d='M8 2v3'/>",
    card: "<rect width='20' height='14' x='2' y='5' rx='2'/><line x1='2' x2='22' y1='10' y2='10'/><path d='M6 14h2'/>",
    pause: "<circle cx='12' cy='12' r='10'/><line x1='10' x2='10' y1='15' y2='9'/><line x1='14' x2='14' y1='15' y2='9'/>",
    play: "<path d='M9 9.003a1 1 0 0 1 1.517-.859l4.997 2.997a1 1 0 0 1 0 1.718l-4.997 2.997A1 1 0 0 1 9 14.996z'/><circle cx='12' cy='12' r='10'/>",
    key: "<path d='M2.586 17.414A2 2 0 0 0 2 18.828V21a1 1 0 0 0 1 1h3a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h1a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h.172a2 2 0 0 0 1.414-.586l.814-.814a6.5 6.5 0 1 0-4-4z'/><circle cx='16.5' cy='7.5' r='.5' fill='currentColor'/>",
    inbox: "<polyline points='22 12 16 12 14 15 10 15 8 12 2 12'/><path d='M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z'/>",
    download: "<path d='M12 15V3'/><path d='M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4'/><path d='m7 10 5 5 5-5'/>",
    plus: "<path d='M5 12h14'/><path d='M12 5v14'/>",
    settings: "<path d='M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915'/><circle cx='12' cy='12' r='3'/>",
    learn: "<path d='M21.42 10.922a1 1 0 0 0-.019-1.838L12.83 5.18a2 2 0 0 0-1.66 0L2.6 9.08a1 1 0 0 0 0 1.832l8.57 3.908a2 2 0 0 0 1.66 0z'/><path d='M22 10v6'/><path d='M6 12.5V16a6 3 0 0 0 12 0v-3.5'/>",
    book: "<path d='M12 5v16'/><path d='M20.001 19A2 2 0 0022 17V5a2 2 0 00-1.999-2L16 3.002A5 5 0 0012 5a5 5 0 00-4-2H4a2 2 0 00-2 2v12a2 2 0 001.999 2H8a5 5 0 014 2 5 5 0 014-2z'/>",
    chat: "<path d='M22 17a2 2 0 0 1-2 2H6.828a2 2 0 0 0-1.414.586l-2.202 2.202A.71.71 0 0 1 2 21.286V5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2z'/>",
    flask: "<path d='M14 2v6a2 2 0 0 0 .245.96l5.51 10.08A2 2 0 0 1 18 22H6a2 2 0 0 1-1.755-2.96l5.51-10.08A2 2 0 0 0 10 8V2'/><path d='M6.453 15h11.094'/><path d='M8.5 2h7'/>",
    chip: "<path d='M12 20v2'/><path d='M12 2v2'/><path d='M17 20v2'/><path d='M17 2v2'/><path d='M2 12h2'/><path d='M2 17h2'/><path d='M2 7h2'/><path d='M20 12h2'/><path d='M20 17h2'/><path d='M20 7h2'/><path d='M7 20v2'/><path d='M7 2v2'/><rect x='4' y='4' width='16' height='16' rx='2'/><rect x='8' y='8' width='8' height='8' rx='1'/>",
    store: "<path d='M15 21v-5a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v5'/><path d='M17.774 10.31a1.12 1.12 0 0 0-1.549 0 2.5 2.5 0 0 1-3.451 0 1.12 1.12 0 0 0-1.548 0 2.5 2.5 0 0 1-3.452 0 1.12 1.12 0 0 0-1.549 0 2.5 2.5 0 0 1-3.77-3.248l2.889-4.184A2 2 0 0 1 7 2h10a2 2 0 0 1 1.653.873l2.895 4.192a2.5 2.5 0 0 1-3.774 3.244'/><path d='M4 10.95V19a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8.05'/>",
    user: "<circle cx='12' cy='8' r='5'/><path d='M20 21a8 8 0 0 0-16 0'/>",
    spark: "<path d='M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z'/><path d='M20 2v4'/><path d='M22 4h-4'/><circle cx='4' cy='20' r='2'/>",
    apps: "<rect width='7' height='7' x='3' y='3' rx='1'/><rect width='7' height='7' x='14' y='3' rx='1'/><rect width='7' height='7' x='14' y='14' rx='1'/><rect width='7' height='7' x='3' y='14' rx='1'/>",
    history: "<path d='M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8'/><path d='M3 3v5h5'/><path d='M12 7v5l4 2'/>",
    help: "<circle cx='12' cy='12' r='10'/><path d='M9 9.5a3 2.5 0 016 0c0 2-2 2-3 3.5'/><path d='M12 17h.01'/>",
    dollar: "<circle cx='12' cy='12' r='10'/><path d='M16 8h-6a2 2 0 1 0 0 4h4a2 2 0 1 1 0 4H8'/><path d='M12 18V6'/>",
    check: "<path d='M20 6 9 17l-5-5'/>"
  };
  /** Makes an element. `on…` adds a listener, true an empty attribute, and nothing is ever read as HTML. */
  function el(tag, more = {}, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(more)) {
      if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
      else if (k === 'class') e.className = v;
      else if (k === 'value') e.value = v;
      else if (v === true) e.setAttribute(k, '');
      else if (v !== false && v != null) e.setAttribute(k, v);
    }
    e.append(...kids.flat(3).filter(x => x != null && x !== false));
    return e;
  }
  /** Our own pictures only: the text comes from the list above. */
  function svg(inside, box = '0 0 24 24', cls = 'ic') {
    const t = document.createElement('template');
    t.innerHTML = `<svg class="${cls}" viewBox="${box}" aria-hidden="true">${inside}</svg>`;
    return t.content.firstChild;
  }
  const icon = name => svg(ICONS[name] || ICONS.apps);
  const MARK = {
    staffclock: '<circle cx="32" cy="32" r="18" fill="none" stroke="#fff" stroke-width="5"/><path d="M32 21v12l8 5" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round"/>',
    documentregister: '<path fill="none" stroke="#fff" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round" d="M20 13h17l9 9v29H20zM37 13v9h9M26 37l5 5 9-10"/>',
    stallmate: '<path fill="none" stroke="#fff" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round" d="M13 18h7l5 23h21l5-17H22"/><circle cx="28" cy="49" r="3.5" fill="#fff"/><circle cx="43" cy="49" r="3.5" fill="#fff"/>',
    formulaai: '<path fill="none" stroke="#fff" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round" d="M25 13h14M28 13v14L17 46a4 4 0 0 0 4 5h22a4 4 0 0 0 4-5L36 27V13M22 39h20"/>',
    threadline: '<path fill="none" stroke="#fff" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round" d="M14 16h36v26H31l-10 9v-9h-7zM23 26h18M23 33h11"/>',
    zoftiq: '<path fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round" stroke-linejoin="round" d="M20 19h24L20 45h24"/>',
  };
  const mark = id => svg(`<rect width="64" height="64" rx="14" fill="#059669"/>${MARK[id]}`, '0 0 64 64', 'mark');
  const face = (name, cls = '') => {
    let h = 0; for (const c of name || '') h = (h * 31 + c.charCodeAt(0)) >>> 0;
    return el('span', { class: `face ${cls} t${h % 8}`, 'aria-hidden': 'true' }, (name || '?').trim().split(/\s+/).slice(0, 2).map(w => w[0]?.toUpperCase() ?? '').join('') || '?');
  };

  // ── Words for dates and money, as StaffClock writes them ──
  const asDate = v => new Date(typeof v === 'string' && v.length === 10 ? `${v}T00:00` : v);
  const date = v => v ? asDate(v).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '–';
  const when = v => asDate(v).toLocaleString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' });
  const rupees = paise => `₹${(paise / 100).toLocaleString('en-IN', { maximumFractionDigits: paise % 100 ? 2 : 0 })}`;
  function ago(v) {
    if (!v) return 'never';
    if (typeof v === 'string' && v.length === 10) { const d = Math.round((new Date().setHours(0, 0, 0, 0) - asDate(v)) / 864e5); return d <= 0 ? 'today' : d === 1 ? 'yesterday' : `${d} days ago`; }
    const min = Math.floor((Date.now() - asDate(v)) / 6e4);
    if (min < 60) return min <= 1 ? 'just now' : `${min} min ago`;
    const hr = Math.floor(min / 60); if (hr < 24) return `${hr} hr ago`;
    const d = Math.floor(hr / 24); return d === 1 ? 'yesterday' : `${d} days ago`;
  }
  const many = (n, one, more = `${one}s`) => `${n.toLocaleString('en-IN')} ${n === 1 ? one : more}`;
  const hello = name => { const h = new Date().getHours(), first = (name || '').trim().split(/\s+/)[0]; return `${h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'}${first ? `, ${first}` : ''}`; };

  // ── A short message at the bottom ──
  let quiet;
  function say(text) {
    let box = document.querySelector('.lk-say');
    if (!box) document.body.append(box = el('div', { class: 'lk-say', role: 'status', 'aria-live': 'polite' }));
    box.textContent = text; clearTimeout(quiet); quiet = setTimeout(() => { box.textContent = ''; }, 5000);
  }

  // ── Pieces ──
  /** A button. It is off while it works, and a failure shows at the bottom. */
  function button(text, go, cls = '', pic) {
    const b = el('button', { type: 'button', class: `btn ${cls}`, onclick: async () => { b.disabled = true; try { await go(b); } catch (e) { say(e.message); } b.disabled = false; } }, pic && icon(pic), text);
    return b;
  }
  const title = (name, sub, ...right) => el('div', { class: 'lk-title' }, el('div', {}, el('h1', {}, name), sub && el('p', {}, sub)), el('div', { class: 'lk-row' }, right));
  const pill = (text, tone = '') => el('span', { class: `pill dot ${tone}` }, text);
  const none = (name, text, pic = 'inbox') => el('div', { class: 'lk-none' }, el('span', {}, icon(pic)), name && el('b', {}, name), text && el('p', {}, text));
  const kpi = (pic, name, value, hint, href) => el(href ? 'a' : 'div', { class: 'card lk-kpi', href }, el('span', {}, pic && el('i', {}, icon(pic)), name), el('b', {}, String(value)), el('small', {}, hint));
  const tile = (value, name) => el('div', {}, el('b', {}, String(value)), el('small', {}, name));
  const facts = rows => el('dl', { class: 'lk-facts' }, rows.filter(Boolean).map(([k, v]) => el('div', {}, el('dt', {}, k), el('dd', {}, v ?? '–'))));
  const find = (text, change, value = '') => { const i = el('input', { class: 'input', type: 'search', placeholder: text, 'aria-label': text, value, oninput: () => change(i.value) }); return el('div', { class: 'lk-find' }, icon('search'), i); };
  /** options: [id, name, count]. */
  const chips = (options, chosen, pick) => el('div', { class: 'lk-chips', role: 'tablist' }, options.map(([id, name, n]) => el('button', { type: 'button', role: 'tab', class: 'chip', 'aria-selected': String(id === chosen), onclick: () => pick(id) }, name, n !== undefined && el('span', {}, String(n)))));
  const tabs = (options, chosen, pick) => el('div', { class: 'lk-page-tabs', role: 'tablist' }, options.map(([id, name]) => el('button', { type: 'button', role: 'tab', 'aria-selected': String(id === chosen), onclick: () => pick(id) }, name)));
  const field = (label, name, type = 'text', more = {}, hint) => el('label', { class: 'field' }, el('span', {}, label), el('input', { class: 'input', name, type, ...more }), hint && el('span', { class: 'hint' }, hint));
  const back = (href, name) => el('a', { class: 'back', href }, icon('back'), name);
  /** A form whose mistakes show above its button. */
  function form(kids, text, go, ...after) {
    const bad = el('p', { class: 'wrong', role: 'alert' }), b = el('button', { class: 'btn main' }, text);
    return el('form', { onsubmit: async e => { e.preventDefault(); bad.textContent = ''; b.disabled = true; try { await go(Object.fromEntries(new FormData(e.target)), e.target); } catch (x) { bad.textContent = x.message; } b.disabled = false; } }, kids, bad, el('div', { class: 'lk-row lk-end' }, after, b));
  }
  /** One window for a question. It stays open when saving fails. */
  function ask({ name, text, kids = [], save, go, bad }) {
    const box = el('dialog', { class: 'lk-box', 'aria-label': name }), close = () => box.close();
    const f = form([text && el('p', {}, text), kids], save, async (v, at) => { await go(v, at); close(); }, el('button', { type: 'button', class: 'btn', onclick: close }, 'Cancel'));
    if (bad) f.querySelector('.main').className = 'btn bad';
    box.append(el('header', {}, el('h2', {}, name), el('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Close', onclick: close }, icon('x'))), f);
    box.addEventListener('close', () => box.remove());
    document.body.append(box); box.showModal?.(); if (!box.open) box.setAttribute('open', '');
    return box;
  }
  const talk = list => el('ol', { class: 'talk', 'aria-label': 'Conversation' }, list.map(m => el('li', { class: m.ours ? 'ours' : '' }, m.ours ? el('span', { class: 'face m us', 'aria-hidden': 'true' }, 'Z') : face(m.name, 'm'), el('div', {}, el('small', {}, el('b', {}, m.ours ? 'You' : m.name), el('span', {}, when(m.time))), el('p', {}, m.text)))));

  // ── The frame ──
  /** nav: [{ id, name, short, icon, more }] with addresses #id. user: { name, email, role }. menu: [[icon, name, href or function]].
      Returns { main, on(id), count(id, n) }. */
  function frame({ app, name, under = 'Super Admin', team, nav, user, menu = [], out }) {
    const counts = {}, main = el('main', { class: 'lk-main' });
    const head = () => el('div', { class: 'lk-app' }, mark(app), el('div', {}, el('b', {}, name), el('small', {}, under)));
    const number = id => el('span', { class: 'lk-n', 'data-count': id, hidden: true }), dot = id => el('span', { class: 'lk-dot', 'data-dot': id, hidden: true });
    const link = (n, kids) => el('a', { href: `#${n.id}`, 'data-at': n.id }, icon(n.icon), kids);
    const groups = [...Map.groupBy ? Map.groupBy(nav, n => n.group ?? team) : nav.reduce((m, n) => m.set(n.group ?? team, [...(m.get(n.group ?? team) ?? []), n]), new Map())];
    const shown = nav.slice(0, nav.length > 5 ? 4 : 5), rest = nav.filter(n => !shown.includes(n));
    const more = rest.length > 0 && el('dialog', { class: 'lk-more', onclick: e => { if (e.target === more || e.target.closest('a')) more.close(); } }, el('div', { class: 'lk-between' }, el('b', {}, 'More'), el('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Close', onclick: () => more.close() }, icon('x'))),
      groups.map(([g, items]) => items.some(n => rest.includes(n)) && [el('div', { class: 'lk-head' }, g), el('div', { class: 'lk-grid' }, items.filter(n => rest.includes(n)).map(n => link(n, [n.name, number(n.id)])))]));
    const list = el('div', { class: 'lk-menu', role: 'menu', hidden: true }, el('div', {}, el('b', {}, user.name), user.email && el('small', {}, user.email)),
      menu.map(([pic, text, go]) => typeof go === 'string' ? el('a', { role: 'menuitem', href: go }, icon(pic), text) : el('button', { type: 'button', role: 'menuitem', onclick: () => { shut(); go(); } }, icon(pic), text)),
      el('button', { type: 'button', role: 'menuitem', class: 'lk-out', onclick: out }, icon('out'), 'Sign out'));
    const open = el('button', { type: 'button', 'aria-haspopup': 'menu', 'aria-expanded': 'false', 'aria-label': 'Account menu', onclick: () => { list.hidden = !list.hidden; open.setAttribute('aria-expanded', String(!list.hidden)); } },
      face(user.name), el('span', { class: 'lk-who' }, el('b', {}, user.name), el('small', {}, user.role)), icon('down'));
    const shut = () => { list.hidden = true; open.setAttribute('aria-expanded', 'false'); };
    const me = el('div', { class: 'lk-me' }, open, list);
    if (frame.away) { document.removeEventListener('mousedown', frame.away); document.removeEventListener('keydown', frame.key); }
    document.addEventListener('mousedown', frame.away = e => { if (!me.contains(e.target)) shut(); });
    document.addEventListener('keydown', frame.key = e => { if (e.key === 'Escape') shut(); });
    const all = el('div', { class: 'lk' },
      el('aside', { class: 'lk-side' }, head(), el('nav', { class: 'lk-nav', 'aria-label': 'Main' }, groups.map(([g, items]) => [el('div', { class: 'lk-head' }, g), items.map(n => link(n, [el('span', {}, n.name), number(n.id)]))]))),
      el('div', { class: 'lk-body' },
        el('header', { class: 'lk-top' }, head(), el('div', { class: 'lk-day' }, new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })), me), main),
      nav.length > 1 && el('nav', { class: 'lk-tabs', 'aria-label': 'Main' }, el('div', {}, shown.map(n => link(n, [n.short ?? n.name, dot(n.id)])), more && el('button', { type: 'button', onclick: () => more.showModal() }, icon('more'), 'More', dot('more')))), more);
    const at = id => { for (const a of all.querySelectorAll('[data-at]')) a.dataset.at === id ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'); };
    const count = (id, n) => {
      counts[id] = n;
      for (const e of all.querySelectorAll(`[data-count="${id}"]`)) { e.hidden = !n; e.textContent = n || ''; }
      for (const e of all.querySelectorAll(`[data-dot="${id}"]`)) e.hidden = !n;
      for (const e of all.querySelectorAll('[data-dot="more"]')) e.hidden = !rest.some(x => counts[x.id]);
    };
    return { all, main, on: at, count };
  }
  /** A page before signing in. */
  const door = ({ app, name, under, heading, intro }, ...kids) => el('main', { class: 'lk-door' }, el('div', { class: 'lk-app' }, mark(app), el('div', {}, el('b', {}, name), el('small', {}, under ?? 'Super Admin'))), el('div', { class: 'card' }, el('h1', {}, heading), intro && el('p', { class: 'lk-sub' }, intro), kids));
  const role = person => person.owner ? 'Super Admin' : 'Zoftiq team';
  return { el, icon, svg, mark, face, date, when, rupees, ago, many, hello, say, button, title, pill, none, kpi, tile, facts, find, chips, tabs, field, back, form, ask, talk, frame, door, role };
})();
