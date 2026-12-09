// Shared by all controllers on the same origin. Keep resolved records as tombstones.
export function createMeetingIntentStore({indexedDB = globalThis.indexedDB, databaseName = 'mimi-meeting-intents'} = {}) {
  if (!indexedDB || typeof indexedDB.open !== 'function') throw new Error('IndexedDB required for meeting intent recovery');
  let opening, connection, closing=false, leases=0, transactions=0;
  const closed=new WeakSet();
  function closeDB(db){if(db&&!closed.has(db)){closed.add(db);db.close();}}
  function drain(){if(closing && !leases && !transactions){closeDB(connection);connection=null;}}
  function retain(){if(closing)throw Error('Meeting intent store closed');leases++;let released=false;return ()=>{if(released)return;released=true;leases--;drain();};}
  function database() {
    if(closing && !leases)return Promise.reject(Error('Meeting intent store closed'));
    if (!opening) {
      opening = new Promise((resolve, reject) => {
        let request, blocked = false;
        try { request = indexedDB.open(databaseName, 1); } catch (error) { reject(error); return; }
        request.onupgradeneeded = () => {
          if (!request.result.objectStoreNames.contains('intents')) request.result.createObjectStore('intents');
        };
        request.onerror = () => reject(request.error || new Error('IndexedDB open failed'));
        request.onblocked = () => { blocked = true; reject(new Error('IndexedDB open blocked')); };
        request.onsuccess = () => {
          const db = request.result;
          if (blocked || (closing && !leases)) { closeDB(db); reject(Error('Meeting intent store closed')); return; }
          connection=db;
          db.onversionchange = () => { closing=true;closeDB(db);connection=null; };
          resolve(db);
        };
      }).catch(error => { opening = undefined; throw error; });
    }
    return opening;
  }
  async function transaction(mode, operation) {
    transactions++;
    try{const db = await database();
    return await new Promise((resolve, reject) => {
      let tx, result;
      try {
        tx = db.transaction('intents', mode);
        tx.oncomplete = () => resolve(result);
        tx.onabort = () => reject(tx.error || new Error('IndexedDB transaction aborted'));
        tx.onerror = () => {}; // abort reports the final failure
        operation(tx.objectStore('intents'), value => { result = value; });
      } catch (error) {
        if (tx) { try { tx.abort(); } catch {} }
        reject(error);
      }
    });}finally{transactions--;drain();}
  }
  return {
    retain,
    close(){closing=true;drain();},
    getItem(key) {
      return transaction('readonly', (store, done) => {
        const request = store.get(key);
        request.onsuccess = () => done(request.result === undefined ? null : request.result);
      });
    },
    compareAndSet(key, expected, replacement) {
      if ((expected !== null && typeof expected !== 'string') || (replacement !== null && typeof replacement !== 'string')) throw new TypeError('Expected and replacement must be strings or null');
      return transaction('readwrite', (store, done) => {
        const request = store.get(key);
        request.onsuccess = () => {
          const current = request.result === undefined ? null : request.result;
          if (current !== expected) { done(false); return; }
          if (replacement === null) store.delete(key); else store.put(replacement, key);
          done(true);
        };
      });
    }
  };
}
