// The admin page of an app with separate companies: the same pages, words and order as StaffClock's. `Console(app)` starts it.
// The same file is in Document Register and StallMate. What differs between the two is in their own admin.js.
function Console(app) {
  const { el, icon, date, when, rupees, ago, many, say, button, title, pill, none, kpi, tile, facts, find, chips, tabs, field, back, form, ask, talk, face } = Look;
  const STANDING = { waiting: ['Waiting for approval', 'wait'], trial: ['Free trial', 'blue'], over: ['Trial ended', 'late'], paid: ['Paid', 'ok'], expired: ['Expired', 'bad'], paused: ['Suspended', ''] };
  const TICKET = { open: ['Waiting for us', 'bad'], answered: ['Waiting for customer', 'blue'], closed: ['Closed', ''] };
  const FILTERS = { all: ['All', () => true], waiting: ['Waiting for approval', c => c.standing === 'waiting'], trial: ['Free trial', c => c.standing === 'trial'], ending: ['Trial ends in 3 days', c => c.standing === 'trial' && c.left <= 3],
    paid: ['Paying', c => c.standing === 'paid'], lapsed: ['Stopped paying', c => ['over', 'expired'].includes(c.standing)], idle: ['Not used for 7 days', c => !['waiting', 'paused'].includes(c.standing) && (c.idle ?? 99) >= 7], paused: ['Suspended', c => c.standing === 'paused'] };
  let me = null, frame = null, companies = [], tickets = [], filter = 'all', sort = 'attention', words = '', showing = 'open', seek = '', part = 'overview', redraw = () => {}, page = 0;
  const may = p => me.parts.includes(p);
  const days = n => Math.round((new Date(`${n}T00:00`) - new Date().setHours(0, 0, 0, 0)) / 864e5);

  async function api(path, body) {
    const r = await fetch(`/api/${path}`, body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).catch(() => { throw new Error('No answer. Check the internet connection and try again.'); });
    const v = await r.json().catch(() => ({ error: 'Something went wrong. Try again in a moment.' }));
    if (r.status === 401 && path !== 'login' && me) { me = null; start(); }
    if (!r.ok) throw new Error(v.error || 'Something went wrong. Try again in a moment.');
    return v;
  }

  // ── What a company looks like here ──
  function shape(raw) {
    const c = { ...raw, ...app.company(raw) };
    c.standing = raw.state === 'active' ? 'paid' : raw.state === 'ended' ? (raw.plan ? 'expired' : 'over') : raw.state;
    c.left = raw.until ? days(raw.until) : null;
    c.idle = c.active ? Math.max(0, Math.floor((Date.now() - new Date(c.active)) / 864e5)) : null;
    const plan = raw.plan && app.plans[raw.plan].name;
    c.detail = { waiting: 'Signed up; cannot start until you approve', trial: `${many(c.left ?? 0, 'day')} left · ends ${date(raw.until)}`, over: `Ended ${date(raw.until)}`, paid: `${plan}${raw.until ? ` · until ${date(raw.until)}` : ''}`, expired: `${plan} · ended ${date(raw.until)}`, paused: 'Paused by you' }[c.standing];
    c.health = c.standing === 'waiting' || c.standing === 'paused' ? ['Not started', ''] : c.idle === null ? ['Not started', ''] : c.idle >= 14 ? ['Stuck', 'bad'] : c.idle >= 7 ? ['Needs a nudge', 'wait'] : ['Active', 'ok'];
    c.need = c.standing === 'waiting' ? ['red', 'Waiting for your approval', 0] : c.standing === 'over' ? ['red', 'Trial ended without a plan', 2] : c.standing === 'expired' ? ['red', 'Paid plan ended', 3]
      : c.standing === 'trial' && c.left <= 3 ? ['amber', c.left <= 0 ? 'Trial ends today' : `Trial ends in ${many(c.left, 'day')}`, 5] : c.standing !== 'paused' && c.idle >= 7 ? ['amber', `Not used for ${many(c.idle, 'day')}`, 7] : null;
    return c;
  }
  const state = c => pill(STANDING[c.standing][0], STANDING[c.standing][1]);
  const first = c => el('span', { class: 'round big', 'aria-hidden': 'true' }, [...c.name][0]?.toUpperCase());
  const link = c => `#companies/${encodeURIComponent(c.code)}`;
  async function load() {
    companies = app.list(await api(app.path)).map(shape);
    frame?.count('companies', may('approve') ? companies.filter(c => c.standing === 'waiting').length : 0);
  }
  async function loadTickets() {
    if (!may('support')) return;
    ({ tickets } = await api('tickets'));
    frame?.count('support', tickets.filter(t => t.state === 'open').length);
  }

  // ── Pages ──
  function overview(main) {
    const top = el('div', { class: 'lk-4 lk-first' }), need = el('div', { class: 'card lk-list' }), fresh = el('div', { class: 'card lk-list' }), inbox = el('div'), n = el('span', { class: 'pill bad' });
    main.replaceChildren(el('h1', {}, Look.hello(me.name)), el('p', { class: 'lk-sub' }, `Here is how ${app.name} is doing today.`), top,
      el('div', { class: 'lk-3' }, el('section', {}, el('div', { class: 'lk-between' }, el('h2', {}, 'Needs your attention'), n), need),
        el('section', { class: 'lk-stack' }, inbox, el('h2', {}, 'Newest sign-ups'), fresh, el('a', { class: 'card lk-item link', href: '#revenue' }, el('div', {}, 'Plans and revenue'), icon('next')))));
    return () => {
      const is = s => companies.filter(c => c.standing === s), month = is('paid').reduce((s, c) => s + (c.price || 0), 0), soon = is('trial').filter(c => c.left <= 3).length, wait = is('waiting').length;
      top.replaceChildren(kpi('users', 'Paying companies', is('paid').length, `${many(companies.length, 'company', 'companies')} in all`, '#companies'), kpi('rupee', 'Monthly revenue', rupees(month), `${rupees(month * 12)} a year, before GST`, '#revenue'),
        kpi('terms', 'Waiting for approval', wait, wait ? 'They cannot start yet' : 'Nobody is waiting', '#companies'), kpi('hourglass', 'On free trial', is('trial').length, soon ? `${soon} ending in 3 days` : 'None ending in 3 days', '#companies'));
      const list = companies.filter(c => c.need).sort((a, b) => a.need[2] - b.need[2]);
      n.hidden = !list.length; n.textContent = list.length;
      need.replaceChildren(...list.slice(0, 6).map(c => el('a', { class: 'lk-item', href: link(c) }, el('span', { class: `round ${c.need[0]}` }, icon('alert')), el('div', {}, el('b', {}, c.name), el('small', { class: c.need[0] }, c.need[1])), el('span', { class: 'side' }, c.phone || c.email || ''), icon('right'))),
        ...(list.length > 6 ? [el('a', { class: 'lk-item link', href: '#companies' }, `See all ${list.length} in Companies`, icon('next'))] : []), ...(list.length ? [] : [el('div', { class: 'lk-none slim soft' }, 'All good. Nobody needs a call today.')]));
      const open = tickets.filter(t => t.state === 'open').length;
      inbox.hidden = !may('support');
      inbox.replaceChildren(el('a', { class: 'card lk-item', href: '#support' }, el('span', { class: `round big ${open ? 'red' : ''}` }, icon('support')), el('div', {}, el('b', {}, open ? `${many(open, 'support request')} waiting` : 'Support inbox is clear'), el('small', {}, open ? 'Customers are waiting for your reply' : 'No customer is waiting for a reply')), icon('right')));
      const newest = [...companies].sort((a, b) => b.created.localeCompare(a.created)).slice(0, 6);
      fresh.replaceChildren(...newest.map(c => el('a', { class: 'lk-item small', href: link(c) }, el('span', { class: 'round' }, [...c.name][0]?.toUpperCase()), el('div', {}, el('b', {}, c.name), el('small', {}, `${date(c.created)} · ${STANDING[c.standing][0]}`)))), ...(newest.length ? [] : [el('div', { class: 'lk-none slim soft' }, 'No companies yet.')]));
    };
  }

  const SORT = { attention: 'Needs attention first', newest: 'Newest first', active: 'Recently active', name: 'Name A–Z' };
  function list(main) {
    const box = el('div', { class: 'card' }), pick = el('div'), count = el('p', { class: 'lk-sub' });
    const order = el('select', { class: 'input', 'aria-label': 'Sort companies', onchange: () => { sort = order.value; redraw(); } }, Object.entries(SORT).map(([id, name]) => el('option', { value: id, selected: id === sort }, name)));
    const save = may('money') && may('contacts') && button('Download list (Excel)', download, 'sm', 'download');
    main.replaceChildren(title('Companies', `Every business using ${app.name}. Click a company to see everything about it.`, save),
      el('div', { class: 'card lk-bar' }, el('div', { class: 'lk-between' }, find('Search name, owner, email or phone', v => { words = v; redraw(); }, words), el('label', { class: 'lk-sort' }, 'Sort by', order)), pick), box, count);
    return () => {
      pick.replaceChildren(chips(Object.entries(FILTERS).map(([id, [name, is]]) => [id, name, companies.filter(is).length]), filter, id => { filter = id; redraw(); }));
      const q = words.trim().toLowerCase(), by = { attention: (a, b) => (a.need?.[2] ?? 99) - (b.need?.[2] ?? 99) || b.created.localeCompare(a.created), newest: (a, b) => b.created.localeCompare(a.created), active: (a, b) => String(b.active ?? '').localeCompare(String(a.active ?? '')), name: (a, b) => a.name.localeCompare(b.name) }[sort];
      const found = companies.filter(c => FILTERS[filter][1](c) && [c.name, c.owner, c.email, c.phone, c.code].some(t => t?.toLowerCase().includes(q))).sort(by);
      box.replaceChildren(...(found.length ? [el('div', { class: 'lk-cols' }, ['Company', 'Plan', `Using ${app.name}`, 'Last active', ''].map(t => el('div', {}, t))),
        el('div', { class: 'lk-list', id: 'list' }, found.map(c => el('a', { class: 'lk-line', href: link(c) }, el('div', { class: 'name' }, first(c), el('div', {}, el('b', {}, c.name), el('small', {}, [c.owner, c.phone || c.email].filter(Boolean).join(' · ')))),
          el('div', {}, state(c), el('small', {}, c.detail)), el('div', {}, c.using[0], el('small', {}, c.using[1])), el('div', {}, pill(...c.health), el('small', {}, ago(c.active))), icon('right'))))]
        : [none('No companies here', companies.length ? 'Nothing matches. Try another filter or clear the search.' : 'When a company signs up, it appears here.', 'companies')]));
      count.textContent = `Showing ${found.length} of ${many(companies.length, 'company', 'companies')}.`;
    };
  }
  function download() {
    const cell = v => { const t = String(v ?? ''); return `"${(/^[=+\-@\t]/.test(t) ? `'${t}` : t).replace(/"/g, '""')}"`; };   // a name that starts like a formula stays text in Excel
    const rows = [['Company', 'Owner', 'Email', 'Phone', 'Signed up', 'Status', 'Plan', 'Last day', 'Last active'], ...companies.map(c => [c.name, c.owner, c.email, c.phone, date(c.created), STANDING[c.standing][0], c.plan ? app.plans[c.plan].name : '', c.until ? date(c.until) : '', c.active ? date(c.active) : ''])];
    const a = el('a', { href: URL.createObjectURL(new Blob([`\uFEFF${rows.map(r => r.map(cell).join(',')).join('\r\n')}`], { type: 'text/csv' })), download: `${app.name} companies.csv` }); a.click();
  }

  function one(main, code) {
    const head = el('div'), body = el('div'); part = 'overview';
    main.replaceChildren(back('#companies', 'Companies'), head, body);
    return () => {
      const c = companies.find(x => x.code === code);
      if (!c) { head.replaceChildren(el('div', { class: 'card' }, none('This company was not found'))); return body.replaceChildren(); }
      const act = (action, more) => api(app.path, { code: c.code, action, ...more }).then(async v => { await load(); redraw(); return v; });
      const acts = [];
      if (c.standing === 'waiting') { if (may('approve')) acts.push(button('Approve', async () => { await act('approve'); say(`${c.name} can start now. Their free days start today.`); }, 'main sm')); }
      else if (may('money')) {
        if (!c.plan && c.standing !== 'paused') acts.push(button('Extend trial', () => extend(c, act), 'sm', 'addDays'));
        acts.push(button('Set plan', () => plan(c, act), 'sm', 'card'));
        acts.push(c.standing === 'paused' ? button('Resume account', async () => { await act('resume'); say(`${c.name} is running again.`); }, 'main sm', 'play')
          : button('Suspend', () => ask({ name: `Suspend ${c.name}?`, text: app.paused, save: 'Suspend', bad: true, go: () => act('pause') }), 'bad sm', 'pause'));
      }
      if (may('approve')) for (const [name, pic, go] of app.more ?? []) acts.push(button(name, () => go(c, act), 'sm', pic));
      head.replaceChildren(el('div', { class: 'lk-title' }, el('div', {}, el('h1', {}, c.name), el('p', {}, c.code), el('div', { class: 'lk-row' }, state(c), el('span', { class: 'soft' }, c.detail)), el('p', { class: 'small' }, `Signed up ${date(c.created)}`)), el('div', { class: 'lk-row' }, acts)),
        tabs([['overview', 'Overview'], may('money') && ['billing', 'Billing & payments'], may('money') && c.features && c.standing !== 'waiting' && ['features', 'Features & add-ons'], may('money') && ['history', 'Activity']].filter(Boolean), part, id => { part = id; redraw(); }));
      if (part === 'billing') body.replaceChildren(el('div', { class: 'card pad' }, el('h2', {}, 'Plan'), facts([['Plan', c.plan ? app.plans[c.plan].name : c.standing === 'waiting' ? 'Not started' : 'Free trial'], ['Price a month, before GST', c.plan ? (c.price ? rupees(c.price) : 'Not set') : '–'], ['Last day', c.until ? date(c.until) : c.plan ? 'No last day' : 'Not started'], ...c.limits])),
        el('p', { class: 'lk-sub' }, `Payments are taken outside ${app.name} for now. When a company has paid, press Set plan and choose the last day it paid for.`));
      else if (part === 'features') body.replaceChildren(features(c, act));
      else if (part === 'history') body.replaceChildren(el('div', { class: 'card lk-list' }, c.events.length ? c.events.map(e => el('div', { class: 'lk-item small' }, el('div', {}, e.what), el('span', { class: 'soft' }, when(e.time)))) : none('', 'Nothing yet.', 'history')));
      else body.replaceChildren(el('div', { class: `lk-3 rev` }, c.owner !== undefined && el('div', { class: 'card pad' }, el('h2', {}, 'Contact'), el('b', {}, c.owner), el('a', { class: 'lk-row link', href: `mailto:${c.email}` }, icon('mail'), c.email), el('a', { class: 'lk-row link', href: `tel:${c.phone.replace(/[^\d+]/g, '')}` }, icon('phone'), c.phone)),
        el('div', { class: 'card pad' }, el('div', { class: 'lk-between' }, el('h2', {}, 'Usage'), pill(...c.health)), el('div', { class: 'lk-tiles' }, c.usage.map(([v, n]) => tile(v, n)), tile(ago(c.active), 'Last active')))));
    };
  }
  /** Open or block a feature for this company alone. c.features: [{ id, name, from, inPlan, own: null | { on, price } }] */
  function features(c, act) {
    const rows = c.features.map(f => {
      const pick = el('select', { class: 'input', name: f.id, 'aria-label': `${f.name}, for this company` }, [['', 'As in the plan'], ['open', 'Open (add-on)'], ['blocked', 'Blocked']].map(([v, t]) => el('option', { value: v, selected: v === (f.own ? f.own.on ? 'open' : 'blocked' : '') }, t)));
      const price = el('input', { class: 'input', type: 'number', name: `${f.id}_price`, min: 0, step: 1, placeholder: 'Price a month in ₹', 'aria-label': `Add-on price of ${f.name}, a month in rupees`, value: f.own?.on && f.own.price ? f.own.price / 100 : '' });
      const fit = () => { price.hidden = pick.value !== 'open'; }; pick.addEventListener('change', fit); fit();
      return { f, pick, price, line: el('div', { class: 'lk-item' }, el('div', {}, el('b', {}, f.name), el('small', {}, f.inPlan ? (c.plan ? 'In their plan' : 'Open in the free trial') : `Not in their plan. Starts at ${f.from}.`)), el('div', { class: 'lk-row' }, pick, price)) };
    });
    const bad = el('p', { class: 'wrong', role: 'alert' });
    return el('form', { onsubmit: async e => { e.preventDefault(); bad.textContent = '';
      try { await act('features', { features: Object.fromEntries(rows.filter(r => r.pick.value).map(r => [r.f.id, { on: r.pick.value === 'open', price: r.pick.value === 'open' ? Math.round(Number(r.price.value || 0) * 100) : 0 }])) }); say('Saved. It works from now on.'); } catch (err) { bad.textContent = err.message; } } },
      el('p', { class: 'lk-sub' }, 'Open a feature to sell it as an add-on, or block one. It changes only this company. You collect the add-on\'s price yourself, like the plan.'),
      el('div', { class: 'card lk-list' }, rows.map(r => r.line)), bad, el('div', { class: 'lk-row lk-end lk-gap' }, el('button', { class: 'btn main' }, 'Save')));
  }
  function extend(c, act) {
    const n = field('Number of days', 'days', 'number', { min: 1, max: 90, value: 7, required: true }), i = n.querySelector('input');
    ask({ name: 'Extend free trial', text: c.until ? `Now ends ${date(c.until)}.` : '', save: 'Extend trial', go: v => act('extend', { days: Number(v.days) }),
      kids: [el('div', { class: 'lk-chips field' }, [3, 7, 14, 30].map(d => el('button', { type: 'button', class: 'chip', onclick: () => { i.value = d; } }, `+${d} days`))), n] });
  }
  function plan(c, act) {
    const pick = el('select', { class: 'input', name: 'plan' }, Object.entries(app.plans).map(([id, p]) => el('option', { value: id, selected: id === (c.plan ?? 'starter') }, p.price ? `${p.name}, ${rupees(p.price * 100)} a month` : p.name)));
    const own = el('div', {}, app.custom(c).map(([name, label, more]) => field(label, name, 'number', { value: more.value ?? '', ...more }))), fit = () => { own.hidden = pick.value !== 'custom'; };
    pick.addEventListener('change', fit); fit();
    ask({ name: `Plan for ${c.name}`, save: 'Save', kids: [el('label', { class: 'field' }, el('span', {}, 'Plan'), pick), field('Last day (empty: no last day)', 'until', 'date', { value: c.plan ? c.until ?? '' : '' }), own],
      go: async v => { await act('plan', { plan: v.plan, until: v.until || null, ...(v.plan === 'custom' && app.customSent(v)) }); say('Plan saved.'); } });
  }

  const tone = t => el('span', { class: `pill ${TICKET[t.state][1]}` }, TICKET[t.state][0]);
  function support(main) {
    const pick = el('div'), box = el('div', { class: 'card lk-list', id: 'ticket-list' });
    main.replaceChildren(title('Support', 'Questions from customers. Answer the ones waiting for us; customers see your reply on their Help page.'), el('div', { class: 'card lk-bar side' }, pick, find('Search company, person or subject', v => { seek = v; redraw(); }, seek)), box);
    return () => {
      pick.replaceChildren(chips([...Object.entries(TICKET).map(([id, [name]]) => [id, name, tickets.filter(t => t.state === id).length]), ['all', 'All', tickets.length]], showing, id => { showing = id; redraw(); }));
      const q = seek.trim().toLowerCase();
      const rows = tickets.filter(t => (showing === 'all' || t.state === showing) && [t.company, t.name, t.subject, String(t.id)].some(x => x?.toLowerCase().includes(q))).sort((a, b) => showing === 'open' ? a.updated.localeCompare(b.updated) : b.updated.localeCompare(a.updated));
      box.replaceChildren(...(rows.length ? rows.map(t => el('a', { class: 'lk-item', href: `#support/${t.id}` }, el('div', {}, el('div', { class: 'lk-row' }, tone(t), el('b', {}, t.subject)), t.last && el('small', {}, `${t.last.ours ? 'You' : t.name}: ${t.last.text}`), el('small', { class: 'small' }, [t.company, `#${t.id}`, t.messages && many(t.messages, 'message')].filter(Boolean).join(' · '))), el('span', { class: 'side small' }, when(t.updated)), icon('right')))
        : [none('', showing === 'open' ? 'Nothing waiting for you. Well done!' : 'No requests here.')]));
    };
  }
  const QUICK = [['Looking into it', 'Thanks for letting us know. We are looking into this and will update you here shortly.'], ['Fixed', 'This is fixed now. Please refresh the page and try again. Let us know if anything still looks wrong.']];
  async function ticket(main, id) {
    const head = el('div'), chat = el('div', { class: 'card pad' }), side = el('aside', { class: 'lk-stack' }), text = el('textarea', { class: 'input', id: 'reply', name: 'text', maxlength: 4000, placeholder: 'Write your answer…' }), bad = el('p', { class: 'wrong', role: 'alert' });
    let t;
    const show = v => {
      t = v.ticket;
      head.replaceChildren(el('h1', {}, t.subject), el('div', { class: 'lk-row lk-sub' }, tone(t), el('span', { class: 'soft' }, `#${t.id} · opened ${when(t.created)}`)));
      chat.replaceChildren(talk(t.messages));
      side.replaceChildren(el('div', { class: 'card pad' }, el('h2', {}, 'From'), el('b', {}, t.name), t.email && el('a', { class: 'lk-row link', href: `mailto:${t.email}` }, icon('mail'), t.email), el('a', { class: 'lk-row', href: `#companies/${encodeURIComponent(t.code)}` }, icon('companies'), t.company)),
        el('div', { class: 'card pad' }, el('h2', {}, 'Status'), el('div', { class: 'lk-states' }, [['open', 'Waiting for us'], ['closed', 'Closed']].map(([s, name]) => el('button', { type: 'button', 'aria-pressed': String(s === 'closed' ? t.state === 'closed' : t.state !== 'closed'), onclick: () => { if (s !== (t.state === 'closed' ? 'closed' : 'open')) go({ action: s === 'closed' ? 'close' : 'open' }); } }, s === 'open' && t.state === 'answered' ? 'Waiting for customer' : name)))),
        ...(t.page || t.trouble ? [el('div', { class: 'card pad small soft' }, el('h2', {}, 'Sent from'), t.page && el('div', {}, `Page: ${t.page}`), t.trouble && el('div', {}, `What went wrong: ${t.trouble}`))] : []));
    };
    const go = async more => { bad.textContent = ''; try { show(await api('tickets', { id, ...more })); await loadTickets(); return true; } catch (e) { bad.textContent = e.message; } };
    const send = async close => { if (!text.value.trim()) { bad.textContent = 'Write your answer.'; return; } if (await go({ action: 'reply', text: text.value, close })) { text.value = ''; say(close ? 'Reply sent and request closed' : 'Reply sent'); } };
    main.replaceChildren(back('#support', 'Support'), el('div', { class: 'lk-3 top' }, el('div', { class: 'lk-stack' }, head, chat, el('form', { class: 'card pad', id: 'ticket-form', onsubmit: e => { e.preventDefault(); return send(false); } }, el('label', { class: 'label', for: 'reply' }, 'Your reply'),
      el('div', { class: 'lk-chips field' }, QUICK.map(([name, v]) => el('button', { type: 'button', class: 'chip', onclick: () => { text.value = text.value.trim() ? `${text.value.trim()}\n\n${v}` : v; } }, name))), text, bad, el('div', { class: 'lk-row lk-end lk-gap' }, button('Send & close', () => send(true)), el('button', { class: 'btn main' }, icon('send'), 'Send reply')))), side));
    const now = page;
    show(await api('tickets', { action: 'read', id }));
    return () => { if (now === page) api('tickets', { action: 'read', id }).then(v => { if (now === page && v.ticket.updated !== t.updated) show(v); }).catch(() => {}); };
  }

  function revenue(main) {
    const top = el('div', { class: 'lk-4' }), box = el('div', { class: 'lk-two lk-plans' });
    main.replaceChildren(title('Plans & revenue', 'What customers pay, plan by plan'), top, el('h2', { class: 'lk-gap' }, 'Plans'), box, el('p', { class: 'lk-sub' }, 'Counted from the plan set for each company, before GST. Payments are not counted here, because they are taken outside the app for now.'));
    return () => {
      const paid = companies.filter(c => c.standing === 'paid'), sum = l => l.reduce((s, c) => s + (c.price || 0), 0), month = sum(paid);
      top.replaceChildren(kpi(null, 'Monthly revenue (MRR)', rupees(month), many(paid.length, 'paying company', 'paying companies')), kpi(null, 'Yearly revenue (ARR)', rupees(month * 12), 'If every plan keeps renewing'), kpi(null, 'On free trial', companies.filter(c => c.standing === 'trial').length, `${app.freeDays} free days each`), kpi(null, 'Stopped paying', companies.filter(FILTERS.lapsed[1]).length, 'Trial or plan ended'));
      box.replaceChildren(...Object.entries(app.plans).map(([id, p]) => { const on = paid.filter(c => c.plan === id); return el('div', { class: 'card pad' }, el('h2', {}, p.name), el('p', { class: 'soft' }, p.price ? `${rupees(p.price * 100)} a month · ${p.says}` : 'Price and limits agreed with each company'), el('div', { class: 'lk-tiles lk-gap three' }, tile(on.length, 'Paying'), tile(rupees(sum(on)), 'Monthly'), tile(rupees(sum(on) * 12), 'Yearly'))); }));
    };
  }

  // ── Terms accepted: one line for each company, every version it accepted, and the exact words, old and new ──
  const HOW = { sign_up: 'At sign-up', sign_in: 'At sign-in, after the terms changed' }, NEWEST = { newest: ['Accepted the newest', 'ok'], older: ['Newest not accepted yet', 'wait'] };
  let versions = [], which = 'all';
  const loadVersions = async () => { if (!versions.length) versions = await (await fetch('/terms-history/index.json')).json(); };
  const newest = c => c.accepted.some(a => a.version === versions.at(-1).version) ? 'newest' : 'older', printed = () => button('Print', () => window.print(), 'sm', 'download');
  async function terms(main, id, version) {
    await loadVersions();
    if (version) return wording(main, id, version);
    if (id) return termsOf(main, id);
    let q = ''; const box = el('div', { class: 'card' }), pick = el('div'), search = find('Search company, name or email', v => { q = v.trim().toLowerCase(); redraw(); });
    main.replaceChildren(title('Terms accepted', 'Who accepted which version of the terms. Click one to see the exact wording.'), el('div', { class: 'card lk-bar' }, pick, search), box);
    return () => {
      const all = companies.filter(c => c.accepted?.length), is = s => all.filter(c => newest(c) === s);
      search.hidden = which === 'versions';
      pick.replaceChildren(chips([['all', 'All', all.length], ...Object.entries(NEWEST).map(([k, [name]]) => [k, name, is(k).length]), ['versions', 'All versions', versions.length]], which, k => { which = k; redraw(); }));
      if (which === 'versions') return box.replaceChildren(el('div', { class: 'lk-list' }, [...versions].reverse().map((v, i) => { const n = all.filter(c => c.accepted.some(a => a.version === v.version)).length;
        return el('a', { class: 'lk-item', href: `#terms/-/${v.version}` }, el('div', {}, el('b', {}, `Version ${v.version}`), el('small', {}, `${i ? 'Older' : 'In use now'} · accepted by ${n ? many(n, 'company', 'companies') : 'nobody'}`)), icon('right')); })));
      const rows = (which === 'all' ? all : is(which)).filter(c => [c.name, c.owner, c.email].some(t => t?.toLowerCase().includes(q)));
      box.replaceChildren(rows.length ? el('div', { class: 'lk-list' }, rows.map(c => { const [top, ...older] = c.accepted; return el('a', { class: 'lk-item', href: `#terms/${encodeURIComponent(c.code)}` }, el('div', {}, el('b', {}, c.name), el('small', {}, `${top.who} · ${top.email}`)),
        el('div', {}, when(top.time), el('small', {}, `Version ${top.version}${older.length ? ` and ${older.length} older` : ''}`)), pill(...NEWEST[newest(c)]), icon('right')); }))
        : none('', all.length ? 'Nothing matches.' : 'No companies yet.', 'terms'));
    };
  }
  function termsOf(main, code) {
    const c = companies.find(x => x.code === code);
    if (!c?.accepted?.length) return main.replaceChildren(back('#terms', 'Terms accepted'), el('div', { class: 'card' }, none('Nothing is recorded for this company')));
    main.replaceChildren(el('div', { class: 'lk-between' }, back('#terms', 'Terms accepted'), printed()), title(c.name, `${c.code} · ${c.owner ?? ''} · signed up ${date(c.created)}`, pill(...NEWEST[newest(c)])),
      newest(c) === 'older' && el('p', { class: 'lk-sub' }, `The owner is asked to accept version ${versions.at(-1).version} at each sign-in, and must accept it 15 days after the first time.`), el('h2', {}, 'Every version accepted'),
      el('div', { class: 'card lk-list' }, c.accepted.map(a => el('a', { class: 'lk-item', href: `#terms/${encodeURIComponent(code)}/${a.version}` }, el('div', {}, el('b', {}, `Version ${a.version}`), el('small', {}, `${when(a.time)} · ${HOW[a.how]}`)), icon('right')))));
  }
  async function wording(main, code, version) {
    const c = companies.find(x => x.code === code), i = c?.accepted?.findIndex(a => a.version === version) ?? -1, a = c?.accepted?.[i], known = versions.findIndex(v => v.version === version);
    const earlier = a ? c.accepted[i + 1]?.version : versions[known - 1]?.version, body = el('div');
    main.replaceChildren(...[el('div', { class: 'lk-between' }, back(a ? `#terms/${encodeURIComponent(code)}` : '#terms', a ? c.name : 'Terms accepted'), printed()), title(`Version ${version}`, a ? '' : known === versions.length - 1 ? 'In use now' : 'An older version'),
      a && el('div', { class: 'card pad' }, facts([['Accepted by', `${a.who} · ${a.email}`], ['Company', `${c.name} · ${c.code}`], ['Date and time', when(a.time)], ['Where', HOW[a.how]], ['IP address', a.ip || 'Not recorded'], ['Browser', a.browser || 'Not recorded']])), body].filter(Boolean));
    const now = await Terms.words(version), old = earlier && await Terms.words(earlier).catch(() => null), same = !a?.words || a.words === versions[known]?.words; let see = 'words';
    const lines = l => l.map(t => el('p', { class: t.startsWith('•') ? 'in' : '' }, t));
    const draw = () => body.replaceChildren(...[old && tabs([['words', 'Full wording'], ['changes', `What changed since ${earlier}`]], see, id => { see = id; draw(); }),
      ...(see === 'changes' ? changed(Terms.changes(old, now)) : [el('p', { class: same ? 'lk-sub' : 'wrong' }, !same ? 'This wording is not the one in the record. Do not rely on it.' : a?.words ? 'The exact wording of that day, checked against the record.' : `The wording of this version, kept from ${app.name}'s own code.`),
        ...Terms.whole(now).map(p => el('details', { class: 'card lk-words', open: true }, el('summary', {}, p.title), el('div', {}, lines(p.text.split('\n')))))])].filter(Boolean));
    draw();
  }
  const changed = list => list.length ? list.map(c => el('div', { class: 'card pad lk-words' }, el('b', {}, [c.page, c.place].filter(Boolean).join(': ')), ...[['Before', c.before, 'old'], ['Now', c.now, 'new']].flatMap(([name, lines, look]) => lines.length ? [el('small', {}, name), ...lines.map(l => el('p', { class: look }, l))] : []))) : [el('p', { class: 'lk-sub' }, 'The words are the same.')];

  // ── Moving between the pages ──
  const NAV = () => [may('money') && { id: 'overview', name: 'Overview', short: 'Home', icon: 'overview' }, { id: 'companies', name: 'Companies', icon: 'companies' }, may('support') && { id: 'support', name: 'Support', icon: 'support' },
    may('money') && { id: 'revenue', name: 'Plans & revenue', short: 'Revenue', icon: 'rupee' }, me.owner && { id: 'terms', name: 'Terms accepted', short: 'Terms', icon: 'terms' }].filter(Boolean);
  async function go() {
    if (!me) return;
    const nav = NAV(), [at, id, more] = location.hash.slice(1).split('/').map(decodeURIComponent), here = at === 'help' ? 'support' : nav.some(n => n.id === at) ? at : nav[0].id, now = ++page;
    frame.on(here); scrollTo(0, 0);
    try {
      const draw = await (id ? { companies: one, support: (m, x) => ticket(m, Number(x)), terms }[here] : { overview, companies: list, support, revenue, terms }[here])?.(frame.main, id, more);
      if (now === page && draw) { redraw = draw; if (!(here === 'support' && id)) { draw(); Promise.all([load(), loadTickets()]).then(() => { if (now === page && me) redraw(); }).catch(() => {}); } }
    } catch (e) { if (now === page && me) frame.main.replaceChildren(el('p', { class: 'wrong' }, e.message)); }
  }
  async function signOut() { await api('logout', {}).catch(() => {}); if (me.hub && me.name) { location.href = me.hub; return; } me = null; start(); }
  const password = () => ask({ name: 'Change password', save: 'Save', kids: [field('Password now', 'currentPassword', 'password', { required: true, autocomplete: 'current-password' }), field('New password', 'newPassword', 'password', { required: true, minlength: 12, maxlength: 200, autocomplete: 'new-password' }, 'At least 12 characters.')], go: async v => { await api('password', v); say('Password changed.'); } });
  async function start() {
    const s = await (await fetch('/api/session')).json(), root = document.getElementById('page');
    if (!s.signedIn) {
      me = null;
      root.replaceChildren(Look.door({ app: app.id, name: app.name, heading: s.setup ? 'Choose the admin password' : 'Sign in', intro: s.setup ? null : 'Use your own sign-in for all our apps. It asks for the code from your authenticator app.' },
        !s.setup && el('div', { class: 'lk-gap' }, el('a', { class: 'btn main', href: s.hub }, 'Sign in with all apps')),
        s.password !== false && el('details', { open: s.setup, class: 'lk-gap' }, el('summary', { class: 'soft' }, s.setup ? 'Set up' : 'Or use the password of this page'), form([s.setup && field('Setup code', 'code', 'text', { required: true, autocomplete: 'off' }), field('Password', 'password', 'password', { required: true, maxlength: 200, autocomplete: s.setup ? 'new-password' : 'current-password' })], 'Continue',
          async v => { if (s.setup) await api('setup', { code: v.code, password: v.password }); await api('login', { password: v.password }); await start(); }))));
      return;
    }
    me = { ...s, owner: s.owner ?? !s.name };
    const user = { name: me.name || 'Admin', email: me.email, role: Look.role(me) };
    frame = Look.frame({ app: app.id, name: app.name, team: `${app.name} team`, nav: NAV(), user, out: signOut,
      menu: me.name ? [['user', 'My profile and sign-in', `${me.hub}/#mine`], ['apps', 'All apps', me.hub]] : [['lock', 'Change password', password], ['apps', 'All apps', me.hub]] });
    root.replaceChildren(frame.all);
    frame.main.replaceChildren(el('div', { class: 'card' }, el('div', { class: 'lk-wait' })));
    try { await Promise.all([load(), loadTickets()]); } catch (e) { if (me) frame.main.replaceChildren(el('p', { class: 'wrong' }, e.message)); return; }
    await go();
  }
  addEventListener('hashchange', go);
  setInterval(async () => { if (!me || document.hidden || document.querySelector('dialog[open]')) return; try { await Promise.all([load(), loadTickets()]); redraw(); } catch { /* tried again in a minute */ } }, 60000);
  start().catch(() => { document.getElementById('page').textContent = 'No answer. Check the internet connection and open the page again.'; });
}
