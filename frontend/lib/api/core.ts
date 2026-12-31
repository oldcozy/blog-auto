// 공통: 요청 보내기, 오류, 로그인으로 보내기, 워커 상태. 다른 api 파일이 가져다 쓴다(메인 담당).
import type { PostStatus } from "./posts";

/** 서버가 돌려준 오류. status로 409(다른 곳에서 먼저 고침), 401(로그인 풀림) 등을 구분한다. */
export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

export const isConflict = (e: unknown) => e instanceof ApiError && e.status === 409;

let redirectingToLogin = false;
/** 로그인이 풀려 로그인 화면으로 넘어가는 중인지. 이때는 "나가시겠어요?" 확인을 띄우지 않는다. */
export const isRedirectingToLogin = () => redirectingToLogin;

/** 글을 쓰는 프로그램(워커) 상태. alive는 마지막 신호가 30초 이내인지. */
export type WorkerStatus = {
  alive: boolean;
  state: "idle" | "working" | "paused" | "unknown";
  message: string; // paused일 때 쉬운 이유(예: Codex 로그인이 풀림)
  post_id: number | null;
  last_seen_at: string | null;
};

export type AppStatus = {
  backend: string;
  db: string;
  ai_provider: string;
  worker?: WorkerStatus; // 예전 백엔드 응답에는 없다
};

export const isWorking = (status: PostStatus) => status === "queued" || status === "generating";

export function loginDestination(): string {
  return `/login?next=${encodeURIComponent(window.location.pathname + window.location.search + window.location.hash)}`;
}

export function returnDestination(value: string | null): string {
  try {
    const url = new URL(value ?? "/", window.location.origin);
    return url.origin === window.location.origin && !url.pathname.startsWith("/login")
      ? url.pathname + url.search + url.hash : "/";
  } catch {
    return "/";
  }
}

const FIELD_LABEL: Record<string, string> = {
  title: "제목",
  body: "본문",
  tags: "태그",
  place: "장소",
  impression: "한 줄 감상",
  highlights: "강조할 점",
  direction: "글 방향",
  extra_request: "기타 요청",
  visit: "방문 시간·인원",
  downside: "아쉬운 점",
  parking: "주차",
  payment: "결제",
  store_name: "가게 이름",
  store_address: "주소",
  store_phone: "전화번호",
  store_hours: "영업시간",
  store_transit: "찾아가는 길",
  store_parking: "주차",
  instruction: "수정 요청",
  target: "고른 부분",
  url: "주소",
  password: "비밀번호",
  username: "아이디",
  display_name: "이름",
  current_password: "현재 비밀번호",
  new_password: "새 비밀번호",
  aside_profile: "Aside 프로필",
  post_ids: "고른 글",
  caption: "캡션",
  hashtags: "해시태그",
};

/** FastAPI 검증 오류 목록([{loc, msg, type}])을 쉬운 한국어 한 줄로 바꾼다. */
function validationMessage(items: unknown[]): string {
  const lines = items.map((item) => {
    const { loc, type } = (item ?? {}) as { loc?: unknown[]; type?: string };
    const key = Array.isArray(loc) ? loc.filter((part) => typeof part === "string").at(-1) : undefined;
    const field = typeof key === "string" && FIELD_LABEL[key] ? `${FIELD_LABEL[key]}: ` : "";
    if (type?.endsWith("too_long")) return `${field}입력한 내용이 너무 길어요.`;
    if (type?.endsWith("too_short")) return `${field}입력한 내용이 너무 짧아요.`;
    if (type === "missing") return `${field}빠진 입력이 있어요.`;
    return `${field}입력한 내용을 확인해 주세요.`;
  });
  return [...new Set(lines)].join(" ") || "입력한 내용을 확인해 주세요.";
}

/** 서버가 까닭을 주지 않은 실패에 붙이는 다음 할 일. */
const RETRY_HINT = "잠시 뒤 다시 눌러 주세요.";
const CONNECT_FAILED = `서버에 연결할 수 없습니다. ${RETRY_HINT}`;

/** 실패한 응답을 ApiError로 바꾼다. 401이면 로그인 화면으로 보낸다(fetch, XMLHttpRequest 공용). */
function failure(path: string, status: number, text: string): ApiError {
  if (status === 401 && path !== "/login" && typeof window !== "undefined") {
    redirectingToLogin = true;
    // 화면이 편집 내용을 임시 보관할 수 있게 알린다(글 화면, 새 글 화면이 듣는다)
    window.dispatchEvent(new Event("blog-auto:logged-out"));
    window.location.replace(loginDestination());
  }
  let detail = `요청 실패 (${status}). ${RETRY_HINT}`;
  if (status === 413) detail = "보내는 사진 용량이 너무 커요. 사진 수를 줄여서 다시 올려 주세요.";
  else if (status === 502 || status === 503 || status === 504) detail = "서버가 잠시 응답하지 않아요. 잠시 뒤 다시 눌러 주세요.";
  try {
    const data = JSON.parse(text);
    if (typeof data.detail === "string") detail = data.detail;
    else if (Array.isArray(data.detail)) detail = validationMessage(data.detail);
  } catch {
    // 본문이 JSON이 아니면 기본 메시지를 쓴다
  }
  return new ApiError(detail, status);
}

/**
 * 파일 올리기. fetch는 올리는 진행률을 알려 주지 않아서 XMLHttpRequest를 쓴다.
 * onProgress는 0~1(보낸 양 / 전체). 오류 처리는 request와 같다.
 */
export function upload<T>(path: string, form: FormData, onProgress?: (ratio: number) => void): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api${path}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress?.(event.loaded / event.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(xhr.status === 204 || !xhr.responseText ? (undefined as T) : (JSON.parse(xhr.responseText) as T));
        } catch {
          reject(new ApiError(`서버 응답을 읽지 못했어요. ${RETRY_HINT}`, xhr.status));
        }
      } else {
        reject(failure(path, xhr.status, xhr.responseText));
      }
    };
    xhr.onerror = () => reject(new ApiError(CONNECT_FAILED, 0));
    xhr.onabort = () => reject(new ApiError(CONNECT_FAILED, 0));
    xhr.send(form);
  });
}

/** 요청 하나를 기다리는 가장 긴 시간. 응답이 오지 않는 요청이 다시 읽기를 멈춰 세우지 않게 한다(2026-12-03).
 * 카드·대표 이미지 그리기처럼 오래 걸릴 수 있는 요청은 부르는 쪽이 더 길게 준다(LONG_REQUEST_MS). */
export const REQUEST_TIMEOUT_MS = 60_000;
export const LONG_REQUEST_MS = 300_000;
const TIMED_OUT = "서버 응답이 너무 늦어요. 잠시 뒤 다시 눌러 주세요.";

export async function request<T>(path: string, init?: RequestInit, timeoutMs: number = REQUEST_TIMEOUT_MS): Promise<T> {
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  // 부르는 쪽이 따로 멈출 수 있게 넘긴 signal도 따른다
  const outer = init?.signal;
  if (outer) {
    if (outer.aborted) controller.abort();
    else outer.addEventListener("abort", () => controller.abort(), { once: true });
  }
  let res: Response;
  try {
    res = await fetch(`/api${path}`, { ...init, signal: controller.signal });
  } catch {
    clearTimeout(timer);
    throw new ApiError(timedOut ? TIMED_OUT : CONNECT_FAILED, 0);
  }
  clearTimeout(timer);
  if (!res.ok) {
    let text = "";
    try {
      text = await res.text();
    } catch {
      // 본문을 못 읽으면 기본 메시지를 쓴다
    }
    throw failure(path, res.status, text);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: body === undefined ? undefined : { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});


export const isNotFound = (e: unknown) => e instanceof ApiError && e.status === 404;

/** 목록 범위: 전체(다른 사람 것은 보기만) / 내 것. others(다른 사람 것만)는 서버가 아직 받지만 화면에서는 쓰지 않는다. */
export type Scope = "all" | "mine" | "others";

export const scopeQuery = (scope?: Scope) => (scope && scope !== "mine" ? `?scope=${scope}` : "");
