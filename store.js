// Phones, iPhones above all, close the storage of a page that sleeps in the background. So the connection is opened
// again whenever it turns out to be gone, instead of being kept for as long as the page is open.
let connection;

/** With many shops on one server each has its own page, /s/<code>/, and its own place on the device. */
export const shopCode = /^\/s\/([a-z0-9-]+)\//.exec(globalThis.location?.pathname ?? '')?.[1];
export const place = 'slowlife-stall-pos' + (shopCode ? ':' + shopCode : '');

function connect() {
  connection ??= new Promise((resolve, reject) => {
    const request = indexedDB.open(place, 1);
    // After a long sleep some phones never answer at all.
    const timer = setTimeout(() => reject(new DOMException('No answer from the storage.', 'TimeoutError')), 5000);
    request.onupgradeneeded = () => request.result.createObjectStore('register');
    request.onsuccess = () => {
      clearTimeout(timer);
      const database = request.result;
      const forget = () => { connection = undefined; };
      database.onclose = forget;
      database.onversionchange = () => { forget(); database.close(); };
      resolve(database);
    };
    request.onerror = () => { clearTimeout(timer); reject(request.error); };
  }).catch(error => {
    connection = undefined;
    throw error;
  });
  return connection;
}

/** Runs an action on the storage. If the connection was lost, nothing was saved, so it is done again on a new one. */
async function use(action) {
  for (let tries = 1; ; tries++) {
    try {
      return await action(await connect());
    } catch (error) {
      // A full device or a refusal by the POS itself is not helped by trying again.
      if (!(error instanceof DOMException) || error.name === 'QuotaExceededError') throw error;
      const lost = await connection?.catch(() => {});
      connection = undefined;
      lost?.close();
      if (tries === 3) throw new Error('This device closed the storage of the page. Close this tab, open StallMate again and retry. Saved sales are not lost.');
      await new Promise(resolve => setTimeout(resolve, 150 * tries));
    }
  }
}

// The read and write share one transaction so concurrent tabs cannot deduct stale stock.
export function transaction(change) {
  return use(database => new Promise((resolve, reject) => {
    const tx = database.transaction('register', change ? 'readwrite' : 'readonly');
    const store = tx.objectStore('register');
    const request = store.get('state');
    let state;
    let error;
    request.onsuccess = () => {
      state = request.result ?? { products: [], sales: [], movements: [] };
      if (!change) return;
      try {
        change(state);
        store.put(state, 'state');
      } catch (cause) {
        error = cause;
        tx.abort();
      }
    };
    tx.oncomplete = () => resolve(state);
    tx.onabort = () => reject(error ?? tx.error ?? new DOMException('The change could not be saved.', 'AbortError'));
  }));
}

/** Saves a test entry, reads it back and removes it. It has its own place, away from the sales. */
export async function testStorage() {
  const step = (mode, action) => use(database => new Promise((resolve, reject) => {
    const tx = database.transaction('register', mode);
    const request = action(tx.objectStore('register'));
    tx.oncomplete = () => resolve(request.result);
    tx.onabort = () => reject(tx.error ?? new DOMException('The test entry could not be saved.', 'AbortError'));
  }));
  const entry = { text: 'x'.repeat(20000), id: crypto.randomUUID() };
  await step('readwrite', store => store.put(entry, 'storage-test'));
  const saved = await step('readonly', store => store.get('storage-test'));
  await step('readwrite', store => store.delete('storage-test'));
  if (saved?.id !== entry.id || saved.text !== entry.text) throw new Error('The device did not save the test entry.');
}
