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
  /** 3단계: 클립에서 맡긴 요청의 클립(클립을 지웠거나 예전 요청이면 null)과 장면표를 굳혔는지. */
  clip_id: number | null;
  has_spec: boolean;
  /** 12-12부터 뮤즈는 자막 있는 판 하나만 만든다. 새 요청이면 true(예전 no_subs 결과는 화면에서 숨김). */
  subs_only?: boolean;
  /** 뮤즈가 결과를 올리며 알려 준 바꾼 점(최근 것, 없으면 빈 값). */
  notes: string;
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
  /** 요청과 받은 결과 영상을 지운다(주인만, 대기·가져간 요청도 된다). */
  remove: (requestId: number) => request<void>(`/muse/requests/${requestId}`, json("DELETE")),
  cancel: (requestId: number) => request<One>(`/muse/requests/${requestId}/cancel`, json("POST")),
  resend: (requestId: number) => request<One>(`/muse/requests/${requestId}/resend`, json("POST")),
  token: () => request<MuseToken>("/muse/token", { cache: "no-store" }),
  makeToken: () => request<MuseToken>("/muse/token", json("POST")),
  disableToken: () => request<MuseToken>("/muse/token", json("DELETE")),
  statusId: () => request<MuseStatusId>("/muse/status-id", { cache: "no-store" }),
  makeStatusId: () => request<MuseStatusId>("/muse/status-id", json("POST")),
};

export const MUSE_NOTE_MAX = 200;
/** 진행 상태 말(써봄 영상 만들기와 같은 말투: 대기·만드는 중·완료·실패/취소). */
export const MUSE_STATUS_LABEL: Record<MuseStatus, string> = {
  waiting: "대기",
  taken: "만드는 중",
  done: "완료",
  cancelled: "취소",
};
/** 뮤즈에게 맡겼을 때 걸리는 대략의 시간(뮤즈가 10분마다 읽고 만든다). */
export const MUSE_ESTIMATE = "10분~1시간";
export const MUSE_NOT_CONNECTED = "뮤즈 연결 안 됨 — 계정 화면에서 열쇠를 만들어 주세요";
/** 뮤즈가 똑같이 따르기 어려운 설정(음악·효과 등) 옆에 붙이는 말. 피드에는 reference(참고용)로만 간다. */
export const MUSE_APPROX = "뮤즈는 비슷하게만 맞춤";
export const MUSE_VARIANT_LABEL: Record<MuseVariant, string> = { with_subs: "뮤즈 영상", no_subs: "예전 자막 없는 판" };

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
