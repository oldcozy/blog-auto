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
/** 맡길 때 안내(12-14 점검 3번): 뮤즈는 10분마다 읽어 가지만, 만드는 시간은 정해져 있지 않아 예상 시간을 적지 않는다. */
export const MUSE_ESTIMATE = "뮤즈가 10분 안쪽에 가져가고, 다 만들면 여기 보여요(만드는 시간은 그때그때 달라요).";
/** 이만큼 지나도 뮤즈가 안 가져가면(대기) 멈췄을 수 있다고 알린다. 뮤즈는 10분마다 읽는다. */
export const MUSE_WAITING_STALE_MIN = 30;
/** 가져간 뒤 이만큼 지나도 결과가 안 오면(만드는 중) 멈췄을 수 있다고 알리고 취소·다시 맡기기를 권한다. */
export const MUSE_TAKEN_STALE_MIN = 120;
/** 열어 둔 화면이 뮤즈 상태를 다시 읽는 간격: 맡긴 동안(대기·만드는 중)과 끝난 뒤(교체 알아채기). 탭으로 돌아오면 바로 읽는다. */
export const MUSE_OPEN_POLL_MS = 30_000;
export const MUSE_IDLE_POLL_MS = 60_000;

/** 진행 중(대기·만드는 중)인가. */
export function museOpen(request: Pick<MuseRequest, "status"> | null | undefined): boolean {
  return request?.status === "waiting" || request?.status === "taken";
}

/** 결과를 받은 시각: 결과 영상 행 중 가장 최근(교체하면 바뀐다). 결과가 없으면 요청 시각. */
export function museReceivedAt(request: Pick<MuseRequest, "results" | "updated_at">): string | null {
  const times = request.results.map((r) => r.updated_at).filter((t): t is string => Boolean(t));
  if (!times.length) return request.updated_at;
  return times.reduce((a, b) => (new Date(b).getTime() > new Date(a).getTime() ? b : a));
}

/** 진행 중인 요청이 시작된 시각(대기: 맡긴 시각, 만드는 중: 가져간 시각). */
export function museSince(request: MuseRequest): string | null {
  if (request.status === "waiting") return request.updated_at ?? request.created_at;
  if (request.status === "taken") return request.taken_at;
  return null;
}

/** 지난 시간 말: "3분", "1시간 20분", "2일". */
export function elapsedLabel(fromIso: string | null, now: number): string {
  if (!fromIso) return "";
  const minutes = Math.max(0, Math.floor((now - new Date(fromIso).getTime()) / 60000));
  if (minutes < 1) return "1분 안";
  if (minutes < 60) return `${minutes}분`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return minutes % 60 ? `${hours}시간 ${minutes % 60}분` : `${hours}시간`;
  return `${Math.floor(hours / 24)}일`;
}

/** 진행 중인 요청이 기준(대기 30분, 만드는 중 2시간)보다 오래됐는가. */
export function museStale(request: MuseRequest | null | undefined, now: number): boolean {
  if (!request || !museOpen(request)) return false;
  const since = museSince(request);
  if (!since) return false;
  const limit = request.status === "waiting" ? MUSE_WAITING_STALE_MIN : MUSE_TAKEN_STALE_MIN;
  return now - new Date(since).getTime() > limit * 60000;
}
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
