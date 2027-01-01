// Help inside a shop: ask us a question, read our answers.
const byId = id => document.getElementById(id);
const make = (tag, text, className) => Object.assign(document.createElement(tag), { textContent: text ?? '', className: className ?? '' });
const when = value => new Date(value).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });
const STATES = { open: 'Sent', answered: 'Answered', closed: 'Closed' };
let open = null;

async function api(body) {
  const response = await fetch('./api/help', body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .catch(() => { throw new Error('No answer. Check the internet connection and try again.'); });
  const data = await response.json().catch(() => ({ error: 'Something went wrong. Try again in a moment.' }));
  if (response.status === 401) throw new Error('Go back to your shop and sign in first. Then open Help again.');
  if (!response.ok) throw new Error(data.error);
  return data;
}
async function run(action) {
  byId('problem').hidden = true;
  try { await action(); } catch (error) { byId('problem').textContent = error.message; byId('problem').hidden = false; }
}
async function load() {
  const ticket = open && (await api({ action: 'read', id: open })).ticket, { tickets } = await api();
  byId('list').replaceChildren(...(tickets.length ? tickets.map(row => {
    const box = make('article', '', 'shop'), top = make('button', '', 'top'), names = make('span');
    top.type = 'button';
    top.setAttribute('aria-expanded', String(open === row.id));
    names.append(make('strong', row.subject), make('small', row.name + ' · ' + when(row.updated)));
    top.append(names, make('span', row.unread ? 'New answer' : STATES[row.state], 'pill ' + (row.unread ? '' : row.state)));
    top.addEventListener('click', () => { open = open === row.id ? null : row.id; run(load); });
    box.append(top);
    if (open === row.id) box.append(talk(ticket));
    return box;
  }) : [make('p', 'None yet.')]));
}
function talk(ticket) {
  const box = make('div', '', 'talk'), form = make('form'), text = make('textarea'), buttons = make('div', '', 'row'), send = make('button', 'Send', 'primary'), close = make('button', 'This is solved');
  box.append(...ticket.messages.map(message => {
    const said = make('div', '', 'said' + (message.ours ? ' ours' : ''));
    said.append(make('small', (message.ours ? 'StallMate team' : message.name) + ' · ' + when(message.time)), document.createTextNode(message.text));
    return said;
  }));
  Object.assign(text, { required: true, maxLength: 4000, rows: 3, placeholder: 'Add a message' });
  text.setAttribute('aria-label', 'Add a message');
  close.type = 'button';
  close.hidden = ticket.state === 'closed';
  buttons.append(send, close);
  form.append(text, buttons);
  box.append(form);
  form.addEventListener('submit', event => { event.preventDefault(); run(async () => { await api({ action: 'reply', id: ticket.id, text: text.value }); await load(); }); });
  close.addEventListener('click', () => run(async () => { await api({ action: 'close', id: ticket.id }); await load(); }));
  return box;
}
byId('ask-form').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget, button = form.querySelector('button');
  button.disabled = true;
  byId('sent').hidden = true;
  run(async () => {
    await api({ action: 'ask', subject: form.elements.subject.value, text: form.elements.text.value });
    form.reset();
    open = null;
    await load();
    byId('sent').hidden = false;
  }).finally(() => { button.disabled = false; });
});
run(load);
