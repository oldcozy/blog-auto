// 뮤즈 피드(docs/tasks/muse-feed.md): 글을 뮤즈로 보내기·취소·다시 보내기, 피드 열쇠 만들기·바꾸기·끄기,
// 뮤즈가 돌려준 결과 영상 보기(2단계).
import { json, request } from "./core";

export type MuseStatus = "waiting" | "taken" | "done" | "cancelled";
export type MuseVariant = "with_subs" | "no_subs";
export type MuseResult = {
  id: number;
  variant: MuseVariant;
  seconds: number;
  size_bytes: number;
  width: number;
  height: number;
  updated_at: string | null;
};
export type MuseRequest = {
  id: number;
  post_id: number;
  status: MuseStatus;
  note: string;
  created_at: string | null;
  taken_at: string | null;
  updated_at: string | null;
  results: MuseResult[];
  /** 요청 목록(GET /muse/requests)에만 들어 있다. */
  post_title?: string;
};
export type MuseToken = {
  exists: boolean;
  enabled: boolean;
  created_at: string | null;
  last_read_at: string | null;
  /** 만들기·바꾸기 응답에만 한 번 들어 있다(피드 주소에는 열쇠가 들어가지 않는다). */
  token?: string;
  feed_path?: string;
};

export type MuseStatusId = {
  exists: boolean;
  created_at: string | null;
  /** 만들기·새로 만들기 응답에만 한 번 들어 있다. */
  status_id?: string;
  status_path?: string;
};

type One = { request: MuseRequest | null };
type Many = { requests: MuseRequest[] };

export const museApi = {
  /** 내 요청(대기·가져감·완료, 최근 것부터). 취소한 것은 빠진다. */
  list: () => request<Many>("/muse/requests", { cache: "no-store" }),
  get: (postId: number) => request<One>(`/posts/${postId}/muse`, { cache: "no-store" }),
  send: (postId: number, note: string) => request<One>(`/posts/${postId}/muse`, json("POST", { note })),
  cancel: (requestId: number) => request<One>(`/muse/requests/${requestId}/cancel`, json("POST")),
  resend: (requestId: number) => request<One>(`/muse/requests/${requestId}/resend`, json("POST")),
  token: () => request<MuseToken>("/muse/token", { cache: "no-store" }),
  makeToken: () => request<MuseToken>("/muse/token", json("POST")),
  disableToken: () => request<MuseToken>("/muse/token", json("DELETE")),
  statusId: () => request<MuseStatusId>("/muse/status-id", { cache: "no-store" }),
  makeStatusId: () => request<MuseStatusId>("/muse/status-id", json("POST")),
};

export const MUSE_NOTE_MAX = 200;
export const MUSE_STATUS_LABEL: Record<MuseStatus, string> = {
  waiting: "대기",
  taken: "가져감",
  done: "완료",
  cancelled: "취소",
};
export const MUSE_VARIANT_LABEL: Record<MuseVariant, string> = { with_subs: "자막 있음", no_subs: "자막 없음" };

/** 결과 영상 주소(로그인 필요). 같은 칸을 다시 받으면 id는 그대로라 updated_at을 붙여 새로 받게 한다. */
export function museResultUrl(result: MuseResult, download = false): string {
  const version = encodeURIComponent(result.updated_at ?? "");
  return `/api/muse/results/${result.id}/file?v=${version}${download ? "&download=1" : ""}`;
}
export const MUSE_FEED_PATH = "/api/muse/feed";
export const MUSE_RESULTS_PATH = "/api/muse/results";

export function museTime(value: string | null): string {
  if (!value) return "";
  return new Date(value).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" });
}
