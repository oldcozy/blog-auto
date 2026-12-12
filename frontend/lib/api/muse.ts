// 뮤즈 피드(docs/tasks/muse-feed.md): 글을 뮤즈로 보내기·취소·다시 보내기, 피드 열쇠 만들기·바꾸기·끄기.
import { json, request } from "./core";

export type MuseStatus = "waiting" | "taken" | "done" | "cancelled";
export type MuseRequest = {
  id: number;
  post_id: number;
  status: MuseStatus;
  note: string;
  created_at: string | null;
  taken_at: string | null;
  updated_at: string | null;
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

type One = { request: MuseRequest | null };

export const museApi = {
  get: (postId: number) => request<One>(`/posts/${postId}/muse`, { cache: "no-store" }),
  send: (postId: number, note: string) => request<One>(`/posts/${postId}/muse`, json("POST", { note })),
  cancel: (requestId: number) => request<One>(`/muse/requests/${requestId}/cancel`, json("POST")),
  resend: (requestId: number) => request<One>(`/muse/requests/${requestId}/resend`, json("POST")),
  token: () => request<MuseToken>("/muse/token", { cache: "no-store" }),
  makeToken: () => request<MuseToken>("/muse/token", json("POST")),
  disableToken: () => request<MuseToken>("/muse/token", json("DELETE")),
};

export const MUSE_NOTE_MAX = 200;
export const MUSE_FEED_PATH = "/api/muse/feed";

export function museTime(value: string | null): string {
  if (!value) return "";
  return new Date(value).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" });
}
