const connection = new Promise((resolve, reject) => {
  const request = indexedDB.open('slowlife-stall-pos', 1);
  request.onupgradeneeded = () => request.result.createObjectStore('register');
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});

// The read and write share one transaction so concurrent tabs cannot deduct stale stock.
export async function transaction(change) {
  const database = await connection;
  return new Promise((resolve, reject) => {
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
    tx.onabort = () => reject(error ?? tx.error ?? new Error('The change could not be saved.'));
  });
}

/** Saves a test entry, reads it back and removes it. It has its own place, away from the sales. */
export async function testStorage() {
  const database = await connection;
  const use = (mode, action) => new Promise((resolve, reject) => {
    const tx = database.transaction('register', mode);
    const request = action(tx.objectStore('register'));
    tx.oncomplete = () => resolve(request.result);
    tx.onabort = () => reject(tx.error ?? new Error('The device did not save the test entry.'));
  });
  const entry = { text: 'x'.repeat(20000), id: crypto.randomUUID() };
  await use('readwrite', store => store.put(entry, 'storage-test'));
  const saved = await use('readonly', store => store.get('storage-test'));
  await use('readwrite', store => store.delete('storage-test'));
  if (saved?.id !== entry.id || saved.text !== entry.text) throw new Error('The device did not save the test entry.');
}
