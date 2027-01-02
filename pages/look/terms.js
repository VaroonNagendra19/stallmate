// The terms: what changed between two versions, and the question to the owner after signing in when the newest is not accepted yet.
// The same file is in Document Register and StallMate. The admin page uses `Terms.changes`; the app calls `Terms.ask`.
const Terms = (() => {
  const LATER = 'terms-later';
  /** The words of one version, as the server keeps them. */
  async function words(version) {
    const r = await fetch(`/terms-history/${encodeURIComponent(version)}.json`);
    if (!r.ok) throw new Error(`The wording of version ${version} could not be opened.`);
    return r.json();
  }
  const whole = w => [...w.pages, { title: 'Sign-up page', text: [...w.know, w.tick, w.note].join('\n') }];
  /** What was taken out and put in, place by place. Section numbers don't count, or one new section would make all later ones look changed. */
  function changes(old, now) {
    const places = page => {
      const out = new Map(); let at = '';
      for (const line of page?.text.split('\n') ?? []) {
        if (/^Last (changed|updated)/.test(line)) continue;
        const head = /^\d+\.\s+(.+)/.exec(line)?.[1];
        if (head) at = head;
        if (!out.has(at)) out.set(at, []);
        if (!head) out.get(at).push(line);
      }
      return out;
    };
    const both = old.pages.map(p => p.title);
    return whole(now).filter(p => p.title === 'Sign-up page' || both.includes(p.title)).flatMap(({ title }) => {   // a page that was not kept with the older version can't be compared
      const [a, b] = [old, now].map(w => places(whole(w).find(p => p.title === title)));
      return [...new Set([...b.keys(), ...a.keys()])].map(place => {
        const o = a.get(place) ?? [], n = b.get(place) ?? [];
        return { page: title, place, before: o.filter(l => !n.includes(l)), now: n.filter(l => !o.includes(l)) };
      });
    }).filter(c => c.before.length || c.now.length);
  }

  /** Makes an element with its look on it: the pages it opens on have their own styles. Nothing is ever read as HTML. */
  function make(tag, look = '', words = '', more = {}) {
    const e = document.createElement(tag); e.style.cssText = `all:revert;box-sizing:border-box;font-family:inherit;${look}`; if (words) e.textContent = words;
    return Object.assign(e, more);
  }
  const TEXT = 'margin:0;font-size:14px;line-height:1.55;color:#475569', BUTTON = 'display:block;width:100%;min-height:44px;margin:10px 0 0;padding:10px 16px;border-radius:10px;font-size:15px;font-weight:600;cursor:pointer;';
  const WHITE = `${BUTTON}border:1px solid #cbd5e1;background:#fff;color:#0f172a`, MAIN = `${BUTTON}border:0;background:#0f766e;color:#fff`, LINK = 'color:#0f766e;font-weight:600';
  function list(old, now) {
    const box = make('div', 'margin:10px 0 0;padding:12px;max-height:320px;overflow-y:auto;border:1px solid #e2e8f0;border-radius:12px'), found = changes(old, now);
    if (!found.length) box.append(make('p', TEXT, 'The words are the same.'));
    let page = '';
    for (const c of found) {
      if (c.page !== page) box.append(make('p', 'margin:12px 0 0;font-size:15px;font-weight:700;color:#0f172a', page = c.page));
      if (c.place) box.append(make('p', 'margin:10px 0 0;font-size:14px;font-weight:600;color:#0f172a', c.place));
      for (const [name, lines, look] of [['Before', c.before, '#fef2f2;color:#991b1b'], ['Now', c.now, '#ecfdf5;color:#065f46']]) {
        if (lines.length) box.append(make('p', 'margin:8px 0 0;font-size:12px;font-weight:700;color:#64748b', name));
        for (const l of lines) box.append(make('p', `margin:4px 0 0;padding:4px 8px;border-radius:6px;font-size:13px;line-height:1.5;background:${look}`, l));
      }
    }
    return box;
  }

  /**
   * Asks the owner, if something is owed. `get` and `send` talk to the app's own server, `out` signs out, `more` is the address of all disclaimers.
   * Nobody else sees it: the server answers only the owner.
   */
  async function ask({ get, send, out, more }) {
    if (document.getElementById('terms-ask')) return;
    const owed = await get();
    if (!owed?.version || (!owed.must && sessionStorage.getItem(LATER) === owed.version) || document.getElementById('terms-ask')) return;
    const now = await words(owed.version), day = new Date(`${owed.from}T00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'long', year: 'numeric' });
    const box = make('dialog', 'position:fixed;inset:0;margin:auto;padding:24px;width:min(480px,calc(100vw - 24px));max-height:calc(100vh - 24px);overflow-y:auto;border:0;border-radius:16px;background:#fff;color:#0f172a;text-align:left;box-shadow:0 20px 60px rgba(15,23,42,.35)', '', { id: 'terms-ask' });
    const wrong = make('p', 'margin:10px 0 0;font-size:14px;color:#b91c1c'); wrong.setAttribute('role', 'alert');
    let done = false;
    const close = () => { done = true; box.close(); box.remove(); };
    box.append(make('h2', 'margin:0 0 6px;font-size:21px;line-height:1.3;font-weight:700;color:#0f172a', 'Our terms have changed'),
      make('p', TEXT, owed.must ? `Please read and accept the new terms for ${owed.company} to go on.` : `Please read and accept the new terms for ${owed.company}. If you choose Later, we ask again at your next sign-in, and from ${day} you must accept them to go on.`));
    const see = make('button', WHITE, 'See what changed', { type: 'button' }); let shown = null;
    see.addEventListener('click', async () => {
      if (shown) { shown.remove(); shown = null; } else try { shown = list(await words(owed.last), now); see.after(shown); } catch (e) { wrong.textContent = e.message; }
      see.textContent = shown ? 'Hide what changed' : 'See what changed';
    });
    const know = make('div', 'margin:14px 0 0;padding:12px 14px;border:1px solid #fde68a;border-radius:12px;background:#fffbeb'), points = make('ul', 'margin:6px 0;padding:0 0 0 18px');
    points.append(...now.know.map(k => make('li', 'margin:3px 0;font-size:14px;line-height:1.5;color:#78350f;list-style:disc', k)));
    know.append(make('p', 'margin:0;font-size:14px;font-weight:700;color:#78350f', 'Good to know before you start'), points, make('a', 'font-size:14px;font-weight:600;color:#78350f', 'Read all disclaimers', { href: more, target: '_blank', rel: 'noopener' }));
    const tick = make('input', 'flex:none;width:18px;height:18px;margin:2px 0 0', '', { type: 'checkbox', name: 'agree' }), label = make('label', 'display:flex;gap:10px;margin:14px 0 0;font-size:14px;line-height:1.5;color:#334155;text-transform:none;letter-spacing:0;font-weight:400;cursor:pointer');
    const said = make('span'), [start, end] = now.tick.split('Terms of service');
    said.append(start, make('a', LINK, 'Terms of service', { href: '/terms', target: '_blank', rel: 'noopener' }), end ?? '');
    label.append(tick, said);
    const yes = make('button', `${MAIN};opacity:.5`, 'Accept and go on', { type: 'button', disabled: true });
    tick.addEventListener('change', () => { yes.disabled = !tick.checked; yes.style.opacity = tick.checked ? 1 : .5; });
    yes.addEventListener('click', async () => {
      yes.disabled = true; wrong.textContent = '';
      try { await send({ version: owed.version, agree: tick.checked }); close(); } catch (e) { wrong.textContent = e.message; yes.disabled = false; }
    });
    box.append(see, know, label, make('p', 'margin:10px 0 0;font-size:12px;line-height:1.5;color:#64748b', now.note), wrong, yes);
    if (!owed.must) { const later = make('button', WHITE, 'Later', { type: 'button' }); later.addEventListener('click', () => { sessionStorage.setItem(LATER, owed.version); close(); }); box.append(later); }
    const leave = make('button', 'display:block;margin:14px auto 0;padding:6px 10px;border:0;background:none;font-size:14px;color:#0f766e;font-weight:600;cursor:pointer', 'Sign out', { type: 'button' });
    leave.addEventListener('click', async () => { await out(); close(); });
    box.append(leave);
    // Escape does not close it: it is answered with its own buttons.
    box.addEventListener('cancel', e => e.preventDefault());
    box.addEventListener('close', () => { if (!done && box.isConnected) box.showModal(); });
    document.body.append(box); box.showModal();
  }
  /** A new sign-in asks again. */
  const again = () => sessionStorage.removeItem(LATER);
  return { ask, again, changes, words, whole };
})();
globalThis.Terms = Terms;
