// The front pages: open a shop, sign up, and choose a new password.
const byId = id => document.getElementById(id);

async function send(path, body) {
  const response = await fetch('/api/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .catch(() => { throw new Error('No answer. Check the internet connection and try again.'); });
  const data = await response.json().catch(() => ({ error: 'Something went wrong. Try again in a moment.' }));
  if (!response.ok) throw new Error(data.error);
  return data;
}

function onSubmit(id, action) {
  const form = byId(id);
  form?.addEventListener('submit', async event => {
    event.preventDefault();
    const error = document.querySelector('.error'), button = form.querySelector('button');
    error.hidden = button.disabled = true;
    try {
      await action(form.elements);
    } catch (cause) {
      error.textContent = cause.message;
      error.hidden = false;
      error.scrollIntoView({ block: 'nearest' });
    }
    button.disabled = false;
  });
}

const show = id => {
  for (const section of document.querySelectorAll('main > section')) section.hidden = section.id !== id;
  scrollTo(0, 0);
};

// Inside our iPhone app, shops are only opened. They are made on the website.
if (window.ZoftiqApp) document.querySelector('.after a[href="/signup"]')?.parentElement.remove();

onSubmit('open-shop', async ({ code }) => {
  // In the iPhone app, a shop on an address of its own opens by that address.
  const own = code.value.trim().toLowerCase().replace(/^https?:\/\//, '').split('/')[0];
  if (own !== location.host && window.ZoftiqApp?.hosts?.includes(own)) {
    location.href = 'https://' + own + '/';
    return;
  }
  // People paste the whole address as often as the code alone.
  const typed = code.value.trim().toLowerCase().replace(/\/+$/, '').split('/').pop();
  if (!/^[a-z0-9-]+$/.test(typed)) throw new Error('A shop code has only letters, numbers and dashes.');
  const response = await fetch('/s/' + typed + '/api/session').catch(() => { throw new Error('No answer. Check the internet connection and try again.'); });
  if (!response.ok) throw new Error('There is no shop with this code. Check it and try again.');
  location.href = '/s/' + typed + '/';
});

onSubmit('sign-up', async ({ shop, owner, email, phone, password, agree }) => {
  const made = await send('signup', { shop: shop.value, owner: owner.value, email: email.value, phone: phone.value, password: password.value, agree: agree.checked });
  const address = location.origin + made.address;
  byId('sign-up').reset();
  byId('made-address').textContent = address;
  byId('made-open').href = made.address;
  byId('copy-address').addEventListener('click', async event => {
    const button = event.currentTarget;
    await navigator.clipboard.writeText(address).then(() => { button.textContent = 'Copied'; }, () => { button.textContent = 'Copy it from above'; });
  });
  show('made');
});

onSubmit('new-password', async ({ password, again }) => {
  if (password.value !== again.value) throw new Error('The two passwords are not the same.');
  const [code, token] = location.hash.slice(1).split('.');
  const saved = await send('reset', { code: code ?? '', token: token ?? '', password: password.value });
  history.replaceState(null, '', '/reset');
  byId('saved-open').href = saved.address;
  show('saved');
});
