import type { FieldSession } from '../types';

const DB_NAME = 'vsm-field-mobile-v1';
const DB_VERSION = 1;
const STORE_SESSIONS = 'sessions';
const STORE_BLOBS = 'blobs';

function openFieldDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_SESSIONS)) {
        db.createObjectStore(STORE_SESSIONS, { keyPath: 'id' });
      }
      if (!db.objectStoreNames.contains(STORE_BLOBS)) {
        db.createObjectStore(STORE_BLOBS);
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error ?? new Error('无法打开本地 IndexedDB 数据库'));
  });
}

function runTx<T>(
  storeName: string,
  mode: IDBTransactionMode,
  fn: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  return openFieldDb().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const tx = db.transaction(storeName, mode);
        const store = tx.objectStore(storeName);
        const req = fn(store);
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error ?? new Error('IndexedDB 读写失败'));
        tx.oncomplete = () => db.close();
        tx.onerror = () => db.close();
      }),
  );
}

export async function listSessions(): Promise<FieldSession[]> {
  const rows = await runTx<FieldSession[]>(STORE_SESSIONS, 'readonly', (s) => s.getAll());
  return [...rows].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
}

export function saveSession(session: FieldSession): Promise<IDBValidKey> {
  return runTx(STORE_SESSIONS, 'readwrite', (s) => s.put(session));
}

export function deleteSession(id: string): Promise<undefined> {
  return runTx(STORE_SESSIONS, 'readwrite', (s) => s.delete(id));
}

export function putBlob(id: string, blob: Blob): Promise<IDBValidKey> {
  return runTx(STORE_BLOBS, 'readwrite', (s) => s.put(blob, id));
}

export function getBlob(id: string): Promise<Blob | undefined> {
  return runTx<Blob | undefined>(STORE_BLOBS, 'readonly', (s) => s.get(id));
}

export function deleteBlob(id: string): Promise<undefined> {
  return runTx(STORE_BLOBS, 'readwrite', (s) => s.delete(id));
}
