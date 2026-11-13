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
