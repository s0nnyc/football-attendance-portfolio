// Keeps the demo's database in this browser (IndexedDB), so a reload doesn't lose your changes.
const open = () => new Promise((resolve, reject) => {
  const request = indexedDB.open("football-attendance-demo", 1);
  request.onupgradeneeded = () => request.result.createObjectStore("files");
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});

const run = async (mode, work) => {
  const db = await open();
  try {
    return await new Promise((resolve, reject) => {
      const transaction = db.transaction("files", mode);
      const request = work(transaction.objectStore("files"));
      transaction.oncomplete = () => resolve(request.result);
      transaction.onerror = () => reject(transaction.error);
    });
  } finally {
    db.close();
  }
};

// Storage can be switched off in the browser. The demo then simply starts fresh each time.
const orNothing = (promise) => promise.catch(() => undefined);

export const loadSaved = () => orNothing(run("readonly", (files) => files.get("attendance.db")));
export const save = (bytes) => orNothing(run("readwrite", (files) => files.put(bytes, "attendance.db")));
export const clearSaved = () => orNothing(run("readwrite", (files) => files.delete("attendance.db")));
