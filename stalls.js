/** The Stall lists pages: take stock to a stall, follow what is left and close it. Changing the stock of a list is for the admin. */
export function stallLists({ byId, element, button, run, money, clock, selectView, scanLabels, printList, isAdmin, api, changed }) {
  const call = body => api('stalls', body);
  const form = byId('stall-form').querySelector('form');
  const detail = byId('stall-detail').querySelector('form');
  const fields = form.elements;
  const take = new Map(); // item id to units
  const counted = new Map(); // only what the admin typed; anything else is taken to be right
  let report; // everything about the lists, as last loaded
  let editing; // the list being changed, or undefined for a new one
  let newId;
  let shown; // id of the list on the detail page
  let closing = false; // or true, or 'tomorrow' to go on with what is left

  const plural = (count, one, many = one + 's') => count + ' ' + (count === 1 ? one : many);
  const place = list => list.locationName || report.locations.find(loc => loc.id === list.location)?.name || 'Zoho';
  const sum = (lines, key) => lines.reduce((total, line) => total + line[key], 0);
  const find = id => report.lists.find(list => list.id === id);
  // The same event, one day on: "Mall" becomes "Mall, day 2", and that "Mall, day 3".
  const nextName = name => {
    const [, base, day] = name.match(/^(.*?)(?:, day (\d+))?$/);
    const end = ', day ' + ((Number(day) || 1) + 1);
    return base.slice(0, 60 - end.length) + end;
  };
  const stateText = list => ({ making: list.follows ? 'Ready to sell, Sales Order being made' : 'Not in Zoho yet', closing: 'Closing: sending the invoices', closed: 'Closed ' + (list.closed ? clock(list.closed) : ''), open: '' })[list.state];
  // A quantity typed in a box: nothing counts as 0, anything but whole units as not valid.
  // Rupees typed in a box, in paise: nothing counts as no answer, anything else not valid as NaN.
  const rupees = input => input.value.trim() === '' ? undefined : /^\d{1,8}(\.\d{1,2})?$/.test(input.value.trim()) ? Math.round(Number(input.value.trim()) * 100) : NaN;
  const whole = input => input.value.trim() === '' ? 0 : /^\d{1,6}$/.test(input.value.trim()) ? Number(input.value) : NaN;
  function cells(row, ...values) {
    for (const value of values) {
      const cell = element('td');
      cell.append(value instanceof Node ? value : String(value));
      row.append(cell);
    }
    return row;
  }
  function product(line, note) {
    const name = element('span');
    name.append(element('strong', line.name), element('small', line.sku + (note ? ' · ' + note : '')));
    return name;
  }
  function amountBox(label, value) {
    const input = element('input');
    input.inputMode = 'numeric';
    input.autocomplete = 'off';
    input.value = value;
    input.setAttribute('aria-label', label);
    input.addEventListener('focus', () => input.select());
    return input;
  }

  async function load() {
    report = await api('stalls');
    const cards = (states, empty) => {
      const lists = report.lists.filter(list => states.includes(list.state));
      return lists.length ? lists.map(card) : [element('p', empty)];
    };
    byId('open-stalls').replaceChildren(...cards(['making', 'open', 'closing'], 'No stall is open.'));
    byId('closed-stalls').replaceChildren(...cards(['closed'], 'No closed stalls yet.'));
    const held = isAdmin() ? report.held : undefined;
    byId('no-list-sales').hidden = !held?.bills;
    if (held) byId('no-list-sales').querySelector('small').textContent = plural(held.bills, 'bill') + ', ' + money(held.amount) + '. Invoiced together after midnight.';
    if (!byId('stall-detail').hidden) renderDetail();
  }

  function card(list) {
    const taken = sum(list.lines, 'taken');
    const sold = sum(list.lines, 'sold');
    const node = button('', () => show(list.id));
    node.className = 'stall';
    const label = element('div');
    label.append(element('strong', list.name), element('small', [list.order, 'from ' + place(list), stateText(list)].filter(Boolean).join(' · ')));
    const left = element('div', undefined, 'left');
    left.append(element('strong', list.state === 'closed' ? String(sold) : String(sum(list.lines, 'left'))), element('small', list.state === 'closed' ? 'sold of ' + taken : 'left of ' + taken));
    const bar = element('span', undefined, 'bar');
    const fill = element('i');
    fill.style.width = (taken ? Math.min(sold / taken, 1) * 100 : 0) + '%';
    bar.append(fill);
    node.append(label, left, bar);
    if (list.message || list.attention?.length) node.append(element('small', 'Needs attention', 'warning'));
    return node;
  }

  // ---- making and changing a list ----
  function openForm(list) {
    editing = list;
    newId = crypto.randomUUID();
    take.clear();
    form.reset();
    byId('stall-form').querySelector('.problem').textContent = '';
    byId('stall-form-title').textContent = list ? 'Change the stock of ' + list.name : 'New stall list';
    byId('stall-basics').hidden = !!list;
    fields.name.required = !list;
    fields.location.replaceChildren(...report.locations.map(loc => new Option(loc.name, loc.id)));
    fields.location.value = list?.location ?? report.stall;
    const earlier = report.lists.filter(other => other.state === 'closed' && other.lines.some(line => line.left));
    byId('stall-copy').hidden = !earlier.length;
    fields.copy.replaceChildren(new Option('An empty list', ''), ...earlier.map(other => new Option('What was left from ' + other.name, other.id)));
    if (list) for (const line of list.lines) take.set(line.zoho, line.taken);
    form.querySelector('thead').rows[0].cells[2].textContent = list ? 'On the list' : 'Take';
    selectView('stall-form');
    renderForm();
  }

  // What can be on the list: what is free at the location, plus what this list already holds.
  const held = id => editing?.lines.find(line => line.zoho === id)?.taken ?? 0;
  const free = item => item.locations[fields.location.value] ?? 0;
  function renderForm() {
    const query = fields.search.value.trim().toLowerCase();
    const rows = report.items.filter(item => free(item) > 0 || take.get(item.zoho) || held(item.zoho))
      .filter(item => !query || (item.name + ' ' + item.sku).toLowerCase().includes(query));
    form.querySelector('tbody').replaceChildren(...rows.map(item => {
      const row = element('tr');
      const input = amountBox((editing ? 'Units of ' : 'Units to take of ') + item.name, take.get(item.zoho) ?? '');
      input.placeholder = '0';
      const mark = () => row.classList.toggle('chosen', !!take.get(item.zoho));
      input.addEventListener('input', () => {
        take.set(item.zoho, whole(input));
        mark();
        renderTotal();
      });
      mark();
      const line = editing?.lines.find(entry => entry.zoho === item.zoho);
      return cells(row, product(item, money(item.price) + (line?.sold ? ' · ' + line.sold + ' sold' : '')), free(item), input);
    }));
    if (!rows.length) {
      const cell = element('td', query ? 'No matching products.' : 'No TSLC product has free stock there. Add or move the stock in Zoho first, then press Refresh all from Zoho under Stall stock.');
      cell.colSpan = 3;
      const row = element('tr');
      row.append(cell);
      form.querySelector('tbody').append(row);
    }
    renderTotal();
  }
  function problem() {
    for (const [id, units] of take) {
      const item = report.items.find(entry => entry.zoho === id);
      const name = item?.name ?? 'a product';
      if (Number.isNaN(units)) return 'Enter whole units for ' + name + '.';
      if (units - held(id) > (item ? free(item) : 0)) return 'Only ' + ((item ? free(item) : 0) + held(id)) + ' of ' + name + ' can be on this list.';
    }
    return [...take.values()].some(Boolean) ? '' : 'Enter how many you take of at least one product.';
  }
  function renderTotal() {
    const units = [...take.values()].filter(Boolean);
    byId('stall-form').querySelector('[role=status]').textContent = units.length ? plural(units.length, 'product') + ', ' + plural(units.reduce((a, b) => a + b, 0), 'unit') : '';
    byId('stall-form').querySelector('.problem').textContent = units.length ? problem() : '';
    form.querySelector('.primary').textContent = editing ? 'Save in Zoho' : 'Make the Sales Order';
  }
  fields.search.addEventListener('input', renderForm);
  fields.search.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
  fields.location.addEventListener('change', renderForm);
  fields.copy.addEventListener('change', () => {
    take.clear();
    const list = find(fields.copy.value);
    if (list) {
      fields.location.value = list.location;
      // What was counted at closing is what can go to the next stall.
      for (const line of list.lines) {
        const units = Math.min(list.counted[line.zoho] ?? line.left, free(report.items.find(item => item.zoho === line.zoho) ?? { locations: {} }));
        if (units) take.set(line.zoho, units);
      }
    }
    renderForm();
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    const note = byId('stall-form').querySelector('.problem');
    note.textContent = problem();
    if (note.textContent) return;
    const submit = form.querySelector('.primary');
    submit.disabled = true;
    run(async () => {
      try {
        const lines = Object.fromEntries([...take].filter(([, units]) => units || editing));
        const id = editing?.id ?? newId;
        await call(editing ? { action: 'change', id, lines } : { action: 'create', id, name: fields.name.value, location: fields.location.value, lines });
        report = await api('stalls');
        byId('notice').textContent = editing ? 'The list and its Sales Order are changed.' : 'Sales Order made in Zoho. The stall can start selling.';
        open(id);
        void changed();
      } catch (error) {
        report = await api('stalls').catch(() => report);
        // Kept by the server although Zoho did not answer: go on from its page instead of making a second one.
        if (!editing && find(newId)) open(newId);
        else note.textContent = error.message;
        throw error;
      } finally {
        submit.disabled = false;
      }
    });
  });
  byId('new-stall').addEventListener('click', () => run(async () => openForm()));

  // A recognised label stays on the screen until its units are entered, while the camera is ready for the next one.
  byId('scan-stall-label').addEventListener('click', () => run(async () => {
    if (!report.items.length) throw new Error('No products yet. Refresh the stock from Zoho first.');
    const box = byId('label-matches');
    await scanLabels(report.items, products => {
      if (box.querySelector('.pick')) return;
      box.replaceChildren(element('p', products.length > 1 ? 'Which product is it? Enter the units you take.' : 'Enter the units you take:'), ...products.map(item => {
        const row = element('form', undefined, 'pick');
        const most = free(item) + held(item.zoho);
        const input = amountBox('Scanned units of ' + item.name, take.get(item.zoho) || '');
        const note = element('small', most ? most + ' free there' : 'No free stock there');
        const label = element('div');
        label.append(element('strong', item.name), note);
        const add = element('button', 'Add');
        add.type = 'submit';
        add.className = 'primary';
        input.disabled = add.disabled = !most;
        row.addEventListener('submit', event => {
          event.preventDefault();
          const units = whole(input);
          if (!units || units > most) {
            note.textContent = units > most ? 'Only ' + most + ' free there' : 'Enter whole units';
            note.className = 'warning';
            return;
          }
          take.set(item.zoho, units);
          fields.search.value = '';
          renderForm();
          box.replaceChildren(element('p', units + ' × ' + item.name + ' on the list. Show the next label, or close the scanner.'));
        });
        row.append(label, input, add);
        return row;
      }), button('Not this one, scan again', () => box.replaceChildren()));
    });
  }));
  byId('no-list-sales').querySelector('button').addEventListener('click', () => run(async () => {
    if (!confirm('Make one invoice now for the sales without a stall list? Later sales today get another one.')) return;
    await call({ action: 'end-day' });
    byId('notice').textContent = 'The invoice is being made in Zoho.';
    byId('no-list-sales').hidden = true;
  }));

  byId('adopt-stall').addEventListener('click', () => run(async () => {
    selectView('stall-orders');
    byId('stall-order-list').replaceChildren(element('p', 'Reading the orders from Zoho…'));
    const { orders } = await call({ action: 'orders' });
    byId('stall-order-list').replaceChildren(...orders.map(order => {
      const row = element('article', undefined, 'row');
      const label = element('div');
      label.append(element('strong', order.number), element('small', [order.date, order.units === undefined || order.units === null ? '' : plural(order.units, 'unit'), money(order.total)].filter(Boolean).join(' · ')));
      row.append(label, button('Use this order', async () => {
        const name = prompt('Name of the stall', order.number);
        if (!name?.trim()) return;
        const id = crypto.randomUUID();
        await call({ action: 'adopt', id, order: order.id, name });
        report = await api('stalls');
        open(id);
        void changed();
      }));
      return row;
    }));
    if (!orders.length) byId('stall-order-list').append(element('p', 'There is no open Sales Order for the stall customer.'));
  }));

  // ---- one list ----
  function open(id) {
    shown = id;
    closing = false;
    counted.clear();
    selectView('stall-detail');
    renderDetail();
  }
  async function show(id) {
    report = await api('stalls');
    open(id);
  }
  function renderDetail() {
    const list = find(shown);
    if (!list) return selectView('stall-lists');
    // A count being typed must not be interrupted by the regular refresh.
    if (closing && list.state === 'open' && detail.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return;
    if (list.state !== 'open') closing = false;
    const ended = list.state === 'closed' || list.state === 'closing';
    byId('stall-title').textContent = closing === 'tomorrow' ? 'Close today: ' + list.name : closing ? 'Close ' + list.name : list.name;
    byId('stall-about').textContent = [list.order && 'Sales Order ' + list.order, 'stock from ' + place(list), stateText(list) || 'open since ' + clock(list.created)].filter(Boolean).join(' · ');
    const notes = [];
    if (list.state === 'making' && list.follows) notes.push(['You can sell from this list. Its Sales Order is made when yesterday\'s list is settled in Zoho; then you can add products.'
      + (report.paused ? ' Zoho sync is paused; resume it under Zoho sync.' : list.message ? ' Zoho: ' + list.message : ''), !!list.message]);
    else if (list.state === 'making') notes.push(['This list could not be put in Zoho yet, so nobody can sell from it. ' + (list.message ?? ''), true]);
    if (list.state === 'closing') notes.push([report.paused ? 'Zoho sync is paused. The invoices are made when you resume it under Zoho sync.'
      : list.message ? 'Zoho: ' + list.message : 'Selling has stopped. ' + 'The ' + plural(list.waiting, 'bill') + ' are being invoiced; you can leave this page.', !!list.message]);
    for (const text of new Set(list.attention ?? [])) notes.push(['Zoho did not accept a bill: ' + text, true]);
    const money_ = !closing && cashNote(list);
    if (money_) notes.push(money_);
    byId('stall-message').replaceChildren(...notes.map(([text, bad]) => element('p', text, bad ? 'note bad' : 'note')));
    const cards = [['Taken', sum(list.lines, 'taken')], ['Sold', sum(list.lines, 'sold')], [ended ? 'Not sold' : 'Left', sum(list.lines, 'left')], ...(isAdmin() ? [[plural(list.bills, 'bill'), money(list.amount)]] : [['Bills', list.bills]])];
    byId('stall-summary').replaceChildren(...cards.map(([label, value]) => {
      const node = element('div');
      node.append(element('small', label), element('h3', String(value)));
      return node;
    }));
    byId('close-help').hidden = !closing;
    byId('tomorrow-name').hidden = closing !== 'tomorrow';
    byId('cash-count').hidden = !closing;
    if (!closing) detail.elements.cashStart.value = detail.elements.cashCounted.value = '';
    renderCash(list);
    renderReport(list);
    detail.classList.toggle('counting', closing || ended);
    const head = element('tr');
    const extra = closing ? 'Counted' : ended ? 'Counted' : '';
    head.append(...['Product', 'Taken', 'Sold', ended ? 'Not sold' : 'Left', ...(extra ? [extra] : [])].map(text => element('th', text)));
    detail.querySelector('thead').replaceChildren(head);
    detail.querySelector('tbody').replaceChildren(...list.lines.map(line => {
      const row = element('tr');
      const gap = units => units === line.left ? '' : units < line.left ? line.left - units + ' missing' : units - line.left + ' more than expected';
      const note = element('small', '', 'warning');
      const name = product(line, line.damaged ? line.damaged + ' returned damaged' : '');
      name.append(note);
      cells(row, name, line.taken, line.sold, line.left);
      if (closing) {
        const input = amountBox('Counted units of ' + line.name, counted.get(line.zoho) ?? line.left);
        input.addEventListener('input', () => {
          counted.set(line.zoho, input.value.trim() === '' ? NaN : whole(input));
          note.textContent = Number.isNaN(counted.get(line.zoho)) ? 'Enter a whole number' : gap(counted.get(line.zoho));
        });
        note.textContent = gap(counted.get(line.zoho) ?? line.left);
        cells(row, input);
      } else if (ended) {
        const units = list.counted[line.zoho] ?? line.left;
        note.textContent = gap(units);
        cells(row, units);
      }
      return row;
    }));
    const risky = (list.devices ?? []).filter(device => device.waiting || device.selling && device.minutes >= 5);
    byId('stall-devices').replaceChildren(...risky.map(device => element('p', device.name + "'s device: " + (device.waiting ? plural(device.waiting, 'sale') + ' not uploaded yet' : 'may hold unsent sales')
      + (device.minutes >= 5 ? '. Last connected ' + (device.minutes >= 120 ? Math.floor(device.minutes / 60) + ' hours ago' : plural(device.minutes, 'minute') + ' ago') : '') + '. Open StallMate there with internet before you close.', 'note')));
    const buttons = [];
    const act = (label, action, look) => {
      const node = button(label, action);
      if (look) node.className = look;
      buttons.push(node);
    };
    const again = async (action, text) => {
      await call({ action, id: list.id });
      byId('notice').textContent = text;
      await load();
      void changed();
    };
    if (list.state === 'making' && (!list.follows || list.message)) {
      act('Try again', () => again('make', 'Sales Order made in Zoho.'), 'primary');
      if (isAdmin() && !list.follows) act('Remove this list', async () => { if (confirm('Remove this list? Nothing was sold from it.')) await again('remove', 'List removed.'); });
    }
    if (list.state === 'open' && !closing) {
      const start = how => async () => {
        report = await api('stalls');
        closing = how;
        detail.elements.tomorrow.value = nextName(list.name);
        renderDetail();
      };
      act('Close today and continue tomorrow', start('tomorrow'), 'primary');
      act('Close stall', start(true));
      act(isAdmin() ? 'Add or change stock' : 'Add stock', () => openForm(list));
    }
    if (closing) {
      act(closing === 'tomorrow' ? 'Close today and make the next list' : 'Close and make the invoice', () => finish(list, risky), 'primary');
      act('Not yet', () => { closing = false; counted.clear(); renderDetail(); });
    }
    if (list.state === 'closing' && (list.message || list.attention?.length)) act('Try again', () => again('retry', 'Trying again.'), 'primary');
    if (!closing) act('Print list', () => printList({ name: list.name, order: list.order, place: place(list), rows: list.lines.filter(line => line.taken).map(line => ({ ...line, left: line.left })) }));
    byId('stall-buttons').replaceChildren(...buttons);
  }
  /** While closing, the admin sees what the cash box should hold. The cashier counts without knowing, so a gap shows. */
  function renderCash(list) {
    const note = byId('cash-expected');
    if (closing) {
      const start = rupees(detail.elements.cashStart) ?? 0;
      const box = rupees(detail.elements.cashCounted);
      if (Number.isNaN(start) || Number.isNaN(box)) note.textContent = 'Enter the cash as an amount, like 500 or 500.50.';
      else if (!isAdmin() || !list.takings) note.textContent = 'Count the cash in the box. The admin sees if it matches the sales.';
      else {
        const expected = start + list.takings.Cash;
        note.textContent = 'Should be ' + money(expected) + ' (' + money(start) + ' change + ' + money(list.takings.Cash) + ' cash sales). UPI ' + money(list.takings.UPI) + ', card ' + money(list.takings.Card) + '.'
          + (box === undefined ? '' : box === expected ? ' The count matches.' : box < expected ? ' ' + money(expected - box) + ' short.' : ' ' + money(box - expected) + ' over.');
      }
    }
  }
  function cashNote(list) {
    const cash = list.cash ?? {};
    if (cash.counted === undefined) return list.takings && list.state !== 'open' ? ['Sales: cash ' + money(list.takings.Cash) + ', UPI ' + money(list.takings.UPI) + ', card ' + money(list.takings.Card) + '.', false] : undefined;
    if (cash.expected === undefined) return ['Cash counted at closing: ' + money(cash.counted) + '.', false];
    const gap = cash.counted - cash.expected;
    return ['Cash: counted ' + money(cash.counted) + ', should be ' + money(cash.expected) + ' (' + money(cash.start ?? 0) + ' change + ' + money(list.takings.Cash) + ' cash sales). '
      + (gap === 0 ? 'It matches.' : money(Math.abs(gap)) + (gap < 0 ? ' short.' : ' over.')) + ' UPI ' + money(list.takings.UPI) + ', card ' + money(list.takings.Card) + '.', gap < 0];
  }

  /** A simple report over every day of the stall: sales by day, and what sold most and least. */
  function renderReport(list) {
    const box = byId('stall-report');
    if (closing || !list.days?.length) return box.replaceChildren();
    const table = element('table');
    const head = element('tr');
    head.append(...['Day', 'Bills', 'Units sold', ...(isAdmin() ? ['Sales'] : [])].map(text => element('th', text)));
    const thead = element('thead');
    thead.append(head);
    const tbody = element('tbody');
    tbody.append(...list.days.map(day => {
      const when = new Date(day.day + 'T12:00:00+05:30').toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' });
      return cells(element('tr'), when, day.bills, day.units, ...(isAdmin() ? [money(day.amount)] : []));
    }));
    table.append(thead, tbody);
    const wrap = element('div', undefined, 'table-wrap');
    wrap.append(table);
    const ranks = (title, rows) => {
      const part = element('div');
      const items = element('ol');
      items.append(...rows.map(row => element('li', row.name + ': ' + (row.sold === 1 ? '1 sold' : row.sold + ' sold'))));
      part.append(element('strong', title), rows.length ? items : element('p', title === 'Slowest' ? 'Shown when the list has more than 3 products.' : 'Nothing sold yet.'));
      return part;
    };
    const movers = element('div', undefined, 'movers');
    movers.append(ranks('Best sellers', list.best), ranks('Slowest', list.slow));
    box.replaceChildren(element('h3', list.days.length > 1 ? 'Stall report: every day of this stall' : 'Stall report'), wrap, movers);
  }
  detail.elements.cashStart.addEventListener('input', () => renderCash(find(shown)));
  detail.elements.cashCounted.addEventListener('input', () => renderCash(find(shown)));

  async function finish(list, risky) {
    if ([...counted.values()].some(Number.isNaN)) throw new Error('Enter a whole number for every product you counted.');
    const start = rupees(detail.elements.cashStart), box = rupees(detail.elements.cashCounted);
    if (Number.isNaN(start) || Number.isNaN(box)) throw new Error('Enter the cash as an amount, like 500 or 500.50.');
    const cash = box === undefined ? {} : { start: start ?? 0, counted: box };
    report = await api('stalls');
    const latest = find(list.id);
    if (latest?.state !== 'open' || latest.lines.length !== list.lines.length || latest.lines.some((line, index) => line.left !== list.lines[index].left)) {
      counted.clear();
      document.activeElement?.blur();
      renderDetail();
      throw new Error('Something changed while you were counting. Check the numbers again.');
    }
    const sold = sum(list.lines, 'sold');
    const message = (risky.length ? 'A device may still hold sales that are not uploaded. Those will be invoiced separately when they arrive.\n\n' : '')
      + (sold ? 'Make the invoice for the ' + plural(sold, 'sold item') + (isAdmin() ? ' (' + money(list.amount) + ')' : '') + ' and free the other ' + sum(list.lines, 'left') + ' in Zoho?' : 'Nothing was sold. Cancel the Sales Order and free all the stock in Zoho?')
      + ' Nobody can sell from this list afterwards.';
    const count = Object.fromEntries(list.lines.map(line => [line.zoho, counted.get(line.zoho) ?? line.left]));
    if (closing === 'tomorrow') {
      const name = detail.elements.tomorrow.value.trim();
      const units = list.lines.reduce((total, line) => total + Math.min(count[line.zoho], line.left), 0);
      if (!name) throw new Error("Give tomorrow's list a name.");
      if (!units) throw new Error('Nothing is left for tomorrow. Press Not yet, then Close stall.');
      if (!confirm((risky.length ? 'A device may still hold sales that are not uploaded. Those will be invoiced separately when they arrive.\n\n' : '')
        + (sold ? 'Make the invoice for the ' + plural(sold, 'sold item') : 'Nothing was sold today. Cancel today\'s Sales Order') + ', and keep the ' + plural(units, 'unit') + ' left for “' + name + '”?')) return;
      const id = crypto.randomUUID();
      await call({ action: 'close', id: list.id, counted: count, tomorrow: id, name, cash });
      report = await api('stalls');
      byId('notice').textContent = 'Today is closed' + (sold ? ' and its invoice is being made' : '') + '. This is the list for tomorrow.';
      open(id);
      void changed();
      return;
    }
    if (!confirm(message)) return;
    await call({ action: 'close', id: list.id, counted: count, cash });
    closing = false;
    byId('notice').textContent = 'Stall closed. Zoho is being updated.';
    await load();
    void changed();
  }
  detail.addEventListener('submit', event => event.preventDefault());
  setInterval(() => {
    if ((!byId('stall-lists').hidden || !byId('stall-detail').hidden) && navigator.onLine) void load().catch(() => {});
  }, 5000);
  return { load };
}
