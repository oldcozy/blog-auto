/**
 * 새 글 화면(/new)에 적던 내용을 이 기기에 임시 저장한다(올리기 실패, 로그인 풀림, 새로고침 대비).
 * 글자는 localStorage, 고른 사진 파일은 IndexedDB에 둔다. 저장소가 막힌 환경(사생활 보호 모드 등)에서는
 * 조용히 실패하고 화면은 저장 없이 동작해야 한다.
 */
import type { Decor } from "@/lib/api";
import { readJson, removeKey, writeJson } from "@/lib/storage";

export type MemoFields = { place: string; impression: string; highlights: string; direction: string; extra_request: string };

export type NewDraft = {
  v: 1;
  saved_at: number;
  memo: MemoFields;
  decor: Decor;
  // 목록 순서대로. 파일은 IndexedDB에 key로. blur_faces는 예전 임시 저장에는 없다
  photos: { key: number; note: string; name: string; blur_faces?: boolean }[];
  /** 체험단 후기로 쓰는 글이면 그 체험단 id(체험단 화면의 [블로그 글 쓰기]로 들어온 경우). */
  trial_id?: number | null;
};

const DRAFT_KEY = "blog-auto:new-draft";
const KEEP_DAYS = 7;
const DB_NAME = "blog-auto";
const STORE = "new-draft-photos";

// ───────── 글자(localStorage) ─────────

/** 남아 있는 임시 저장. 7일이 지났으면 지우고 null. */
export function readDraft(): NewDraft | null {
  const draft = readJson<NewDraft>(DRAFT_KEY);
  if (!draft || draft.v !== 1 || !Array.isArray(draft.photos) || typeof draft.memo !== "object") return null;
  if (Date.now() - draft.saved_at > KEEP_DAYS * 86400000) {
    void clearDraft();
    return null;
  }
  return draft;
}

export const writeDraft = (draft: NewDraft) => writeJson(DRAFT_KEY, draft);

/** 글자와 사진 임시 저장을 모두 지운다. */
export async function clearDraft(): Promise<void> {
  removeKey(DRAFT_KEY);
  await clearPhotos();
}

// ───────── 사진(IndexedDB) ─────────

let dbPromise: Promise<IDBDatabase | null> | null = null;

function openDb(): Promise<IDBDatabase | null> {
  if (!dbPromise) {
    dbPromise = new Promise((resolve) => {
      try {
        if (typeof indexedDB === "undefined") return resolve(null);
        const req = indexedDB.open(DB_NAME, 1);
        req.onupgradeneeded = () => {
          if (!req.result.objectStoreNames.contains(STORE)) req.result.createObjectStore(STORE);
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => resolve(null);
        req.onblocked = () => resolve(null);
      } catch {
        resolve(null);
      }
    });
  }
  return dbPromise;
}

/** 한 번의 트랜잭션으로 작업하고 끝나면 true. 실패하면 false(던지지 않는다). */
async function withStore(
  mode: IDBTransactionMode,
  work: (store: IDBObjectStore) => void,
): Promise<boolean> {
  const db = await openDb();
  if (!db) return false;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE, mode);
      tx.oncomplete = () => resolve(true);
      tx.onerror = () => resolve(false);
      tx.onabort = () => resolve(false);
      work(tx.objectStore(STORE));
    } catch {
      resolve(false);
    }
  });
}

type StoredPhoto = { blob: Blob; name: string; type: string; lastModified: number };

/** 고른 사진 파일을 저장한다. 용량이 모자라는 등 실패하면 false. */
export function savePhotos(items: { key: number; file: File }[]): Promise<boolean> {
  if (items.length === 0) return Promise.resolve(true);
  return withStore("readwrite", (store) => {
    for (const { key, file } of items) {
      const value: StoredPhoto = { blob: file, name: file.name, type: file.type, lastModified: file.lastModified };
      store.put(value, key);
    }
  });
}

/** keep에 없는 사진을 지운다(목록에서 뺀 사진 정리). */
export async function prunePhotos(keep: number[]): Promise<void> {
  const keepSet = new Set(keep);
  await withStore("readwrite", (store) => {
    const req = store.getAllKeys();
    req.onsuccess = () => {
      for (const key of req.result) if (!keepSet.has(key as number)) store.delete(key);
    };
  });
}

export async function clearPhotos(): Promise<void> {
  await withStore("readwrite", (store) => store.clear());
}

/** 저장된 사진을 key별로 불러온다. 못 찾은 key는 결과에 없다. */
export async function loadPhotos(keys: number[]): Promise<Map<number, File>> {
  const found = new Map<number, File>();
  await withStore("readonly", (store) => {
    for (const key of keys) {
      const req = store.get(key);
      req.onsuccess = () => {
        const value = req.result as StoredPhoto | undefined;
        if (!value?.blob) return;
        found.set(key, new File([value.blob], value.name, { type: value.type, lastModified: value.lastModified }));
      };
    }
  });
  return found;
}
