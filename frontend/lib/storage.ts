/**
 * 브라우저 저장소(localStorage) 읽기/쓰기. 사생활 보호 모드나 저장소가 막힌 환경에서는 조용히 실패하고
 * 화면은 저장소 없이도 동작해야 한다. 여기 두는 것은 편의 기능(체크 표시, 고르던 탭, 임시 보관)뿐이다.
 */
export function readJson<T>(key: string): T | null {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export function writeJson(key: string, value: unknown): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // 저장소를 못 쓰면 그냥 넘어간다
  }
}

export function removeKey(key: string): void {
  try {
    window.localStorage.removeItem(key);
  } catch {
    // 위와 같음
  }
}

/** 저장하지 못한 편집 내용(로그인 풀림, 새로고침, 화면 이탈 대비). */
export type EditStash = {
  title: string;
  body: string;
  tags: string;
  base: string; // 고치기 시작할 때 글의 updated_at
  saved_at: number;
};

const STASH_DAYS = 7;
const stashKey = (postId: number) => `blog-auto:edit:${postId}`;

export function readStash(postId: number): EditStash | null {
  const stash = readJson<EditStash>(stashKey(postId));
  if (!stash || typeof stash.body !== "string") return null;
  if (Date.now() - stash.saved_at > STASH_DAYS * 86400000) {
    removeKey(stashKey(postId));
    return null;
  }
  return stash;
}

export const writeStash = (postId: number, stash: EditStash) => writeJson(stashKey(postId), stash);
export const clearStash = (postId: number) => removeKey(stashKey(postId));

/**
 * 저장하지 못한 채 편집 칸에서 밀려난 내용(다른 곳의 수정과 겹침, 이어서 고치기 대신 새로 고치기).
 * 위의 임시 보관은 지금 고치는 내용이 덮어쓰므로 따로 둔다. 저장 성공(다시 채워 저장)·버리기 때만 지운다.
 */
export type KeptDraft = Pick<EditStash, "title" | "body" | "tags" | "saved_at">;

const KEPT_MAX = 5;
const keptKey = (postId: number) => `blog-auto:edit-kept:${postId}`;

export const sameKept = (a: Omit<KeptDraft, "saved_at">, b: Omit<KeptDraft, "saved_at">) =>
  a.title === b.title && a.body === b.body && a.tags === b.tags;

/** 새 것이 앞. 같은 내용은 한 번만 남긴다. */
export const addKept = (list: KeptDraft[], item: KeptDraft) =>
  [item, ...list.filter((other) => !sameKept(other, item))].slice(0, KEPT_MAX);

export function readKept(postId: number): KeptDraft[] {
  const list = readJson<KeptDraft[]>(keptKey(postId));
  if (!Array.isArray(list)) return [];
  return list.filter((item) => typeof item?.body === "string" && Date.now() - item.saved_at <= STASH_DAYS * 86400000);
}

export const writeKept = (postId: number, list: KeptDraft[]) =>
  list.length > 0 ? writeJson(keptKey(postId), list) : removeKey(keptKey(postId));

/**
 * 블로그 밖의 편집 화면(클립·카드뉴스·올리기 글)의 임시 보관. 글과 고른 값만 둔다(사진·파일은 넣지 않는다).
 * 블로그와 같은 기한(7일)이고 계정별이다. orig는 고치기 시작할 때 서버에 있던 값: 그사이 서버가 바뀌었는지 이것으로 본다.
 */
export type LeftEdit<T> = { value: T; orig: T; saved_at: number };

const LEFT_PREFIX = /^blog-auto:edit(-kept)?:(clip|collection|upload-[a-z]+):/;
const liveKey = (where: string) => `blog-auto:edit:${where}`;
const leftKey = (where: string) => `blog-auto:edit-kept:${where}`;
const fresh = (item: LeftEdit<unknown> | null | undefined) =>
  Boolean(item?.value && item.orig && Date.now() - item.saved_at <= STASH_DAYS * 86400000);

export const writeLive = <T>(where: string, edit: LeftEdit<T>) => writeJson(liveKey(where), edit);
export const clearLive = (where: string) => removeKey(liveKey(where));

export function readLive<T>(where: string): LeftEdit<T> | null {
  const edit = readJson<LeftEdit<T>>(liveKey(where));
  return fresh(edit) ? edit : null;
}

export function readLeft<T>(where: string): LeftEdit<T>[] {
  const list = readJson<LeftEdit<T>[]>(leftKey(where));
  return Array.isArray(list) ? list.filter(fresh) : [];
}

export const writeLeft = <T>(where: string, list: LeftEdit<T>[]) =>
  list.length > 0 ? writeJson(leftKey(where), list.slice(0, KEPT_MAX)) : removeKey(leftKey(where));

/** 지운 클립·카드뉴스처럼 다시 열 일이 없는 보관도 기한이 지나면 치운다. */
export function sweepLeft(): void {
  try {
    for (const key of Object.keys(window.localStorage)) {
      if (!LEFT_PREFIX.test(key)) continue;
      const value = readJson<LeftEdit<unknown> | LeftEdit<unknown>[]>(key);
      if (!(Array.isArray(value) ? value.some(fresh) : fresh(value))) removeKey(key);
    }
  } catch {
    // 저장소를 못 쓰면 그냥 넘어간다
  }
}
