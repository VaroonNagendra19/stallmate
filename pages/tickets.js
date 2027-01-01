// Our admin page, second part: questions from shops, with our answers. Runs beside console.js.
const byId = id => document.getElementById(id);
const make = (tag, text, className) => Object.assign(document.createElement(tag), { textContent: text ?? '', className: className ?? '' });
const STATES = { open: 'Waiting for you', answered: 'Answered', closed: 'Closed' };
const when = value => new Date(value).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });
let signedIn = false, answers = false, tickets = [], filter = 'open', current = null;

async function api(body) {
  const response = await fetch('/api/tickets', body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .catch(() => { throw new Error('No answer. Check the internet connection and try again.'); });
  const data = await response.json().catch(() => ({ error: 'Something went wrong. Try again in a moment.' }));
  if (!response.ok) throw new Error(data.error);
  return data;
}
async function run(action) {
  byId('problem').hidden = true;
  try { await action(); } catch (error) { byId('problem').textContent = error.message; byId('problem').hidden = false; }
}
async function load() {
  ({ tickets } = await api());
  const open = tickets.filter(ticket => ticket.state === 'open').length;
  byId('ticket-count').hidden = !open; byId('ticket-count').textContent = open;
  byId('ticket-filters').replaceChildren(...[...Object.entries(STATES), ['all', 'All']].map(([key, name]) => {
    const button = make('button', name); button.type = 'button'; button.setAttribute('aria-pressed', String(filter === key));
    button.addEventListener('click', () => { filter = key; run(load); });
    return button;
  }));
  const found = tickets.filter(ticket => filter === 'all' || ticket.state === filter);
  byId('ticket-list').replaceChildren(...(found.length ? found.map(ticket => {
    const box = make('a', '', 'shop'), top = make('div', '', 'top'), names = make('div'); box.href = '#help/' + ticket.id;
    names.append(make('h2', ticket.subject), make('small', ticket.company + ' · ' + ticket.name + ' · ' + when(ticket.updated)));
    top.append(names, make('span', STATES[ticket.state], 'pill ' + ticket.state)); box.append(top);
    return box;
  }) : [make('p', filter === 'open' ? 'Nothing is waiting for an answer.' : 'None here.')]));
}
function show(ticket) {
  current = ticket;
  byId('ticket-subject').textContent = ticket.subject;
  byId('ticket-from').textContent = ticket.company + ' · ' + ticket.name + (ticket.email ? ' · ' + ticket.email : '');
  byId('ticket-state').textContent = STATES[ticket.state]; byId('ticket-state').className = 'pill ' + ticket.state;
  byId('ticket-switch').textContent = ticket.state === 'closed' ? 'Open again' : 'Close without an answer';
  const where = [ticket.page && 'Page: ' + ticket.page, ticket.trouble && 'What went wrong: ' + ticket.trouble].filter(Boolean);
  byId('ticket-where').hidden = !where.length;
  byId('ticket-where').textContent = where.join(' · ');
  byId('ticket-talk').replaceChildren(...ticket.messages.map(message => {
    const box = make('div', '', 'said' + (message.ours ? ' ours' : ''));
    box.append(make('small', (message.ours ? 'You' : message.name) + ' · ' + when(message.time)), document.createTextNode(message.text));
    return box;
  }));
}
function go() {
  const [part, id] = location.hash.slice(1).split('/');
  const on = !signedIn ? null : part === 'help' && answers ? id ? 'ticket' : 'tickets' : 'shops';
  for (const name of ['shops', 'tickets', 'ticket']) byId(name).hidden = name !== on;
  for (const link of byId('parts').children) link.toggleAttribute('aria-current', link.hash === (part === 'help' ? '#help' : '#shops'));
  if (!signedIn) return;
  run(async () => {
    if (on === 'ticket') show((await api({ action: 'read', id: Number(id) })).ticket);
    if (answers) await load();
  });
}
byId('ticket-form').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget, close = event.submitter?.value === 'close';
  run(async () => { show((await api({ action: 'reply', id: current.id, text: form.elements.text.value, close })).ticket); form.reset(); await load(); });
});
byId('ticket-switch').addEventListener('click', () => run(async () => { show((await api({ action: current.state === 'closed' ? 'open' : 'close', id: current.id })).ticket); await load(); }));
addEventListener('hashchange', go);
document.addEventListener('signed-in', event => { signedIn = event.detail.signedIn; answers = !!event.detail.parts?.includes('support'); go(); });
setInterval(() => { if (answers) run(load); }, 60000);
