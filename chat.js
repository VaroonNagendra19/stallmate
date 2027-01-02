// The help chat behind the Ask button in the header. With the person's own AI key it answers in their words and sets things up:
// StallMate shows a card with what it is now and what it will be, and only Save changes it. Without a key it finds the steps by search.
// The chat lives in this page only and is emptied at sign-out. StallMate stores none of it.
const STOP = new Set(('a an the to of in on for from with is are do does did how what where when can i my me we our you your it this that and or if want need '
  + 'please get see use using way about be into at by').split(' '));
const words = text => String(text).toLowerCase().replace(/[’']/g, '').split(/[^\p{L}\p{M}\p{N}_]+/u).filter(Boolean);
const stem = word => word.length > 4 ? word.replace(/(ing|ed|es|s)$/, '') : word;
/** Best matches first. The same as search() in helpchat/topics.py. */
export function search(topics, question, most = 3) {
  const asked = [...new Set(words(question).filter(word => !STOP.has(word)).map(stem))].slice(0, 12);
  const hit = (text, word) => words(text).map(stem).some(s => s === word || (word.length >= 3 && s.startsWith(word)) || (s.length >= 4 && word.startsWith(s)));
  const scored = topics.map(topic => ({ topic, score: asked.reduce((sum, word) => sum + (hit(topic.title, word) ? 5 : hit(topic.words, word) ? 3 : hit(topic.steps.join(' '), word) ? 1 : 0), 0) }));
  const top = Math.max(0, ...scored.map(entry => entry.score));
  return scored.filter(entry => entry.score && entry.score >= top * 0.4).sort((a, b) => b.score - a.score).slice(0, most).map(entry => entry.topic);
}

/** What the AI is told later about something StallMate showed: that it was there, never what was on it. */
const told = item => item.kind === 'change' ? '(StallMate showed a card for this change. ' + ({ saved: 'The person saved it.', undone: 'The person saved it and then undid it.', cancelled: 'The person cancelled it.' }[item.state] ?? 'The person has not pressed Save.') + ')'
  : item.kind === 'pick' ? '(StallMate asked the person which one they mean.)'
  : item.kind === 'support' ? '(A message to support was ' + (item.state === 'sent' ? 'sent' : 'shown') + '.)' : '(StallMate answered this itself.)';

export function helpChat({ byId, element, api, openView, currentView, isAdmin, localProducts, changed }) {
  let help, busy = false, keyForm = false, generation = 0, chosen = 'groq';
  let lines = [];
  const open = byId('ask');
  const make = (tag, props, ...children) => { const node = Object.assign(document.createElement(tag), props); node.append(...children.filter(Boolean)); return node; };
  const press = (label, action, className = '') => { const node = make('button', { type: 'button', textContent: label, className }); node.addEventListener('click', action); return node; };
  const title = make('h2', { textContent: 'Ask', id: 'ask-title' }), under = make('small');
  const again = press('New chat', () => { lines = []; draw(); }, 'plain'), close = press('×', () => shut(), 'plain');
  close.setAttribute('aria-label', 'Close');
  const list = make('div', { className: 'ask-list' });
  const box = make('input', { autocomplete: 'off', maxLength: 500, placeholder: 'Type your question', enterKeyHint: 'send' });
  box.setAttribute('aria-label', 'Your question');
  list.setAttribute('aria-live', 'polite');
  const send = make('button', { textContent: 'Send', className: 'primary' });
  const form = make('form', { className: 'ask-form' }, box, send);
  const panel = make('section', { id: 'ask-panel', hidden: true }, make('div', { className: 'ask-head' }, make('div', {}, title, under), again, close), list, form);
  panel.setAttribute('role', 'dialog');
  panel.setAttribute('aria-labelledby', 'ask-title');
  document.body.append(panel);

  const NO_NET = 'No internet. Ask needs it. You can go on selling, and ask again when the connection is back.';
  const post = (step, body) => {
    if (!navigator.onLine) return Promise.reject(new Error(NO_NET));
    return api('ask/' + step, { ...body, local: localProducts() });
  };
  function shut() { panel.hidden = true; open.setAttribute('aria-expanded', 'false'); open.focus(); }
  async function show() {
    panel.hidden = false;
    open.setAttribute('aria-expanded', 'true');
    draw();
    box.focus();
    await load();
  }
  async function load() {
    const mine = generation;
    try {
      const found = await (navigator.onLine ? api('ask') : Promise.reject(new Error(NO_NET)));
      if (mine === generation) help = found;
    } catch (error) {
      if (mine === generation && !help) help = { failed: navigator.onLine ? error.message : NO_NET };
    }
    draw();
    if (help?.failed) help = undefined; // tried again the next time it is opened
  }
  async function go(page) {
    if (innerWidth < 640) panel.hidden = true; // on a phone the chat covers the page
    if (page.view === 'help') location.href = './help';
    else await openView(page.view);
  }
  const goTo = page => press(page.label, () => void go(page));

  // ---- asking ----
  async function ask(question) {
    question = question.trim();
    if (!question || busy || !help?.topics) return;
    const before = lines.filter(line => !line.error && !line.found).map(line => ({ who: line.who, by: line.by, text: [line.text, ...(line.shown ?? []).map(told)].filter(Boolean).join(' ') })).slice(-6);
    box.value = '';
    lines.push({ who: 'person', text: question });
    if (!navigator.onLine) lines.push({ who: 'ai', text: NO_NET, error: true });
    else if (!help.allowed || !help.ai) {
      const found = search(help.topics, question);
      lines.push({ who: 'ai', text: found.length ? 'This is what the help says:' : 'The help has nothing for those words. Try other words, such as discount, stock or receipt.', found });
    } else {
      await work(async () => {
        try {
          lines.push({ who: 'ai', ...await post('chat', { question, before }) });
        } catch (error) {
          lines.push({ who: 'ai', text: error.message, error: true, found: search(help.topics, question, 2) });
        }
      });
      return;
    }
    draw();
  }
  async function work(action) {
    if (busy) return;
    busy = true;
    const mine = generation;
    draw();
    try { await action(); } finally {
      busy = false;
      if (mine !== generation) lines = []; // someone else signed in meanwhile
      draw();
    }
  }
  const doing = (item, action) => work(async () => {
    item.error = '';
    try { await action(); } catch (error) { item.error = error.message; }
  });

  // ---- what stands under an answer ----
  const problem = item => item.error && element('p', item.error, 'ask-error');
  const kinds = {
    change(item) {
      const rows = make('dl', {}, ...item.card.rows.map(row => make('div', {}, row.label !== item.card.title && element('dt', row.label),
        make('dd', {}, row.now !== '-' && element('span', row.now), row.now !== '-' && make('i', { textContent: '→', ariaLabel: 'will be' }), element('strong', row.next)))));
      const actions = make('div', { className: 'controls' });
      if (!item.state) {
        actions.append(press('Save', () => doing(item, async () => {
          const { undo } = await post('change', { token: item.token });
          Object.assign(item, { state: 'saved', undo });
          void changed();
        }), 'primary'), press('Cancel', () => { item.state = 'cancelled'; draw(); }), goTo(item.card.page));
      } else if (item.state === 'saved') {
        actions.append(element('strong', '✓ Saved', 'ask-saved'));
        if (item.undo) actions.append(press('Undo', () => doing(item, async () => { await post('change', { token: item.undo }); item.state = 'undone'; void changed(); })));
        actions.append(goTo(item.card.page));
      } else actions.append(element('span', item.state === 'undone' ? 'Undone. It is as it was before.' : 'Cancelled. Nothing was changed.'));
      return make('div', { className: 'ask-card' }, element('h3', item.card.title), rows, ...item.card.notes.map(note => element('small', note)), actions, problem(item));
    },
    pick(item) {
      return make('div', { className: 'ask-pick' }, element('p', item.question), ...item.choices.map(choice => {
        const node = press(choice.label, () => doing(item, async () => {
          const { shown } = await post('pick', { token: choice.token });
          item.picked = choice.label;
          lines.push({ who: 'ai', text: '', shown });
        }), item.picked === choice.label ? 'picked' : '');
        node.disabled = busy || !!item.picked;
        return node;
      }), problem(item));
    },
    say: item => make('div', { className: 'ask-pick' }, element('p', item.text), item.page && goTo(item.page)),
    support(item) {
      const card = make('div', { className: 'ask-card' }, element('h3', 'Send to StallMate support'));
      if (item.state === 'sent') {
        card.append(element('p', item.number ? 'Sent. Your question is number ' + item.number + '. The answer comes under Help.' : 'Your message is on its way to support@zoftiq.com.'));
        if (item.number) card.append(make('div', { className: 'controls' }, goTo({ label: 'Open Help', view: 'help' })));
      } else if (item.state === 'cancelled') card.append(element('p', 'Cancelled. Nothing was sent.'));
      else {
        const subject = make('input', { value: item.subject, maxLength: 120 }), message = make('textarea', { value: item.message, rows: 5, maxLength: 4000 });
        subject.addEventListener('input', () => { item.subject = subject.value; });
        message.addEventListener('input', () => { item.message = message.value; });
        const ready = press('Send', () => doing(item, async () => {
          const { number } = await post('support', { subject: item.subject, text: item.message, page: currentView(), trouble: item.trouble ?? '' });
          Object.assign(item, { state: 'sent', number });
        }), 'primary');
        card.append(make('label', { textContent: 'About' }, subject), make('label', { textContent: 'What happened' }, message),
          element('small', 'This text, your name and the page you are on are sent' + (help?.support === 'tickets' ? '.' : ' by email. For an answer, add your email address or phone number.') + ' Do not write passwords here.'),
          make('div', { className: 'controls' }, ready, press('Cancel', () => { item.state = 'cancelled'; draw(); })), problem(item) || '');
      }
      return card;
    },
  };
  function report() {
    const asked = lines.filter(line => line.who === 'person').at(-1)?.text ?? '', last = lines.at(-1);
    const trouble = last?.error ? last.text : (last?.shown ?? []).map(item => item.error).find(Boolean) ?? '';
    lines.push({ who: 'ai', text: '', shown: [{ kind: 'support', subject: asked.slice(0, 100) || 'Help needed', message: 'I asked: ' + asked + '\n' + (trouble ? 'The app said: ' + trouble + '\n' : '') + 'What I need: ', trouble }] });
    draw();
  }
  function drawLine(line, last) {
    if (line.who === 'person') return element('p', line.text, 'ask-mine');
    const answer = make('div', { className: 'ask-answer' }, line.text && element('p', line.text, line.error ? 'ask-error' : ''), ...(line.shown ?? []).map(item => kinds[item.kind](item)));
    for (const [index, topic] of (line.found ?? []).entries()) {
      answer.append(make('details', { open: !index }, element('summary', topic.title), make('ol', {}, ...topic.steps.map(step => element('li', step))), goTo(topic.open)));
    }
    if (line.pages?.length) answer.append(make('div', { className: 'controls' }, ...line.pages.map(goTo)));
    if (line.by && line.text) answer.append(element('small', (line.from?.length ? 'From: ' + line.from.join('; ') + '. ' : '') + 'Written by ' + line.by + '. AI can be wrong, so check before you act on it.'));
    const settled = (line.shown ?? []).some(item => item.kind === 'support' || item.kind === 'pick' || (item.kind === 'change' && item.state));
    if (last && !busy && !settled) answer.append(press('Not solved? Send to support', report, 'plain'));
    return answer;
  }

  // ---- the first screen, and the key ----
  function start() {
    const { ai, allowed, records, providers } = help, admin = isAdmin();
    const parts = [element('p', allowed && ai ? admin ? 'Say what you want set up, or ask how to do something.' : 'Ask how to do something.' : 'Ask where a setting is, or how to do something.')];
    const sees = allowed && ai?.records && records;
    const tries = [allowed && ai && admin && 'Cashiers can give at most 10% discount', sees && admin && 'How much did I sell today?', sees && 'Which items are low?',
      admin && 'Where do I change the shop name?', 'How do I add a stall?', 'How do I print a receipt?', !admin && 'How do I bill without internet?'].filter(Boolean).slice(0, 4);
    parts.push(make('div', { className: 'ask-tries' }, ...tries.map(text => press(text, () => void ask(text)))));
    if (allowed && !ai) {
      parts.push(make('div', { className: 'ask-card' }, element('h3', 'Get full answers'),
        element('p', 'Now this only searches the help. ' + (admin ? 'Add an AI key once, and you and your staff get full answers.' : 'For full answers, the admin needs to add an AI key.')),
        admin && make('div', { className: 'controls' }, press('Add an AI key', () => { keyForm = true; draw(); }, 'primary'))));
    }
    if (allowed && ai) {
      parts.push(element('small', records && !ai.records ? ai.label + ' may learn from what it is sent, so it gets none of the shop\'s records. For those, connect ' + providers.filter(p => p.records).map(p => p.label + (p.free ? ' (free)' : '')).join(', ').replace(/, ([^,]*)$/, ' or $1') + '.'
        : help.basic ? admin ? 'This is basic Ask: it explains how to do things. Full Ask also answers from your records and sets things up. It comes with a bigger plan or as an add-on.' : ''
        : !records && admin ? 'It does not see your sales or stock. You can allow that under Settings, AI for your team.' : ''),
      make('div', { className: 'controls' }, press('AI key', () => { keyForm = true; draw(); }), admin && goTo({ label: 'AI settings', view: 'chat-settings' })));
    }
    return parts;
  }
  const keyState = {};
  function key() {
    const { ai, providers } = help, p = providers.find(entry => entry.id === chosen);
    const input = make('input', { type: 'password', autocomplete: 'off', spellcheck: false, maxLength: 400, placeholder: p.prefix + '…' });
    const choose = make('select', {}, ...providers.map(entry => new Option(entry.label + (entry.free ? ' (free keys)' : ''), entry.id, false, entry.id === chosen)));
    choose.addEventListener('change', () => { chosen = choose.value; keyState.error = ''; draw(); });
    const back = press('‹ Back', () => { keyForm = false; keyState.error = ''; draw(); }, 'plain');
    if (ai && !ai.own) {
      return [back, make('div', { className: 'ask-card' }, element('h3', 'Ready to use'), element('p', 'Your shop has already set this up. Type your question.'),
        make('div', { className: 'controls' }, press('Done', () => { keyForm = false; draw(); })))];
    }
    if (ai?.own) {
      return [back, make('div', { className: 'ask-card' }, element('h3', ai.label + ' is connected'), element('p', 'Your key is kept locked on the server. Nobody can see it again, not even you.'),
        isAdmin() && element('p', 'Who can use it?'),
        isAdmin() && make('div', { className: 'controls' }, ...[[true, 'Everyone in my shop'], [false, 'Only me']].map(([on, label]) => press((ai.shop === on ? '✓ ' : '') + label, () => doing(keyState, async () => { Object.assign(help, await post('key', { share: on })); }), ai.shop === on ? 'primary' : ''))),
        isAdmin() && ai.smarter !== null && element('p', 'Which answers do you want?'),
        isAdmin() && ai.smarter !== null && make('div', { className: 'controls' }, ...[[false, 'Fast and low cost'], [true, 'Smarter, costs more']].map(([smarter, label]) => press((ai.smarter === smarter ? '✓ ' : '') + label, () => doing(keyState, async () => { Object.assign(help, await post('key', { smarter })); }), ai.smarter === smarter ? 'primary' : ''))),
        make('div', { className: 'controls' }, press('Remove the key', () => doing(keyState, async () => { Object.assign(help, await post('key', { remove: true })); })), press('Done', () => { keyForm = false; draw(); })), problem(keyState))];
    }
    const site = make('a', { href: p.keyPage, target: '_blank', rel: 'noopener noreferrer', textContent: 'Open ' + p.site });
    const fields = make('form', { className: 'ask-card' }, element('h3', 'Add an AI key'), make('label', { textContent: 'Which AI' }, choose), p.note && element('small', p.note),
      make('ol', {}, make('li', {}, site, ' and sign in.'), element('li', 'Make a new API key and copy it. A paid chat plan is not a key.'), element('li', 'Paste it here.')),
      make('label', { textContent: 'Your key' }, input),
      element('small', (isAdmin() ? 'Once added, everyone in the shop can press Ask. They don\'t need a key, and they can\'t see yours. Other shops can\'t use it. The cost goes to your AI account. ' : 'Only you can use this key. ') + 'What you type in this chat, its earlier answers and the help text go to ' + p.company + ', under its own terms.'
        + (help.records && p.records ? ' The admin also allows answers from the shop\'s records: products, prices, stock, sales totals, cashiers\' names and stall names. Never customers\' details.' : '')),
      make('div', { className: 'controls' }, make('button', { textContent: 'Connect', className: 'primary', disabled: busy })), problem(keyState));
    fields.addEventListener('submit', event => {
      event.preventDefault();
      const value = input.value;
      if (value.trim()) void doing(keyState, async () => { Object.assign(help, await post('key', { provider: p.id, key: value })); keyForm = false; });
    });
    return [back, fields];
  }

  let drawn = 0;
  function draw() {
    if (panel.hidden) return;
    again.hidden = !lines.length || keyForm;
    form.hidden = keyForm;
    send.disabled = busy || !help?.topics;
    under.textContent = !help?.topics ? '' : help.allowed && help.ai ? 'Answers by ' + help.ai.label : 'Finds the steps in the help';
    const held = list.contains(document.activeElement);
    list.replaceChildren(...(!help ? [element('p', 'Opening…')] : help.failed ? [element('p', help.failed, 'ask-error')] : keyForm ? key()
      : [...(lines.length ? [] : start()), ...lines.map((line, index) => drawLine(line, index === lines.length - 1)), ...(busy ? [element('p', 'Looking…')] : [])]));
    if (busy) for (const node of list.querySelectorAll('button')) node.disabled = true;
    if (lines.length !== drawn) { // the newest question at the top, so that a long answer is read from its start
      drawn = lines.length;
      const mine = [...list.querySelectorAll('.ask-mine')].at(-1);
      if (mine) list.scrollTop = mine.offsetTop - list.offsetTop - 8;
      if (lines.at(-1)?.shown) list.scrollTop = list.scrollHeight;
    }
    if (held) box.focus({ preventScroll: true });
  }
  form.addEventListener('submit', event => { event.preventDefault(); void ask(box.value); });
  open.addEventListener('click', () => { if (panel.hidden) void show(); else shut(); });
  panel.addEventListener('keydown', event => { if (event.key === 'Escape') { event.stopPropagation(); shut(); } });

  byId('chat-key').addEventListener('click', async () => { if (panel.hidden) await show(); keyForm = true; draw(); });

  // ---- Settings, AI for your team ----
  const settings = byId('chat-form');
  async function loadSettings() {
    // Held until they are known, so a late answer never replaces what was ticked.
    for (const field of settings.elements) field.disabled = true;
    const found = await api('ask');
    for (const field of settings.elements) field.disabled = false;
    settings.elements.ownAi.checked = found.allowed;
    settings.elements.records.checked = found.records;
    settings.elements.records.disabled = !!found.basic;
    byId('chat-banner').textContent = !found.allowed ? 'AI answers are off' : found.basic ? 'Basic: it explains how to do things' : found.records ? 'May answer from your records' : 'Does not see your records';
  }
  async function saveSettings() {
    Object.assign(help ?? {}, await post('allow', { own: settings.elements.ownAi.checked, records: settings.elements.records.checked }));
    await loadSettings();
  }

  return {
    loadSettings, saveSettings,
    /** Called at every sign-in and sign-out: nothing of one person stays for the next. */
    reset(signedIn) {
      generation++;
      lines = [];
      help = undefined;
      keyForm = false;
      keyState.error = '';
      box.value = '';
      list.replaceChildren();
      panel.hidden = true;
      open.hidden = !signedIn;
    },
  };
}
