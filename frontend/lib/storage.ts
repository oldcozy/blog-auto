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
