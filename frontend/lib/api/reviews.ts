// 상품 후기(후기 담당).
import { isNotFound, json, request, upload } from "./core";
import type { TrialStatus } from "./trials";
import type { LoginState } from "./account";

// ───────── 상품 후기(docs/tasks/product-reviews.md, 후기 담당) ─────────

export type ReviewStatus =
  | "todo"
  | "draft"
  | "polishing"
  | "polished"
  | "approved"
  | "posting"
  | "posted"
  | "failed"
  | "needs_review";

export const REVIEW_STATUS_LABEL: Record<ReviewStatus, string> = {
  todo: "작성할 상품",
  draft: "작성 중",
  polishing: "첨삭 중",
  polished: "확인 대기",
  approved: "등록 대기",
  posting: "등록 중",
  posted: "등록 완료",
  failed: "실패",
  needs_review: "확인 필요",
};

/** 목록 배지 색: 공용 .badge.<상태> 중 가까운 것을 쓴다. */
export const REVIEW_BADGE: Record<ReviewStatus, string> = {
  todo: "draft",
  draft: "draft",
  polishing: "generating",
  polished: "approved",
  approved: "queued",
  posting: "generating",
  posted: "published",
  failed: "failed",
  needs_review: "failed",
};

export type ReviewPlatform = "coupang" | "musinsa";
export const REVIEW_PLATFORM_LABEL: Record<ReviewPlatform, string> = { coupang: "쿠팡", musinsa: "무신사" };

/** answers: 쇼핑몰 문항 답·빠른 체크. seller는 쿠팡 판매자 만족도(없으면 등록 때 건드리지 않음). */
export type ReviewAnswers = {
  seller?: "up" | "down";
  usage_period?: string;
  checks?: string[];
  size_fit?: string;
  recommend_for?: string;
  deadline?: string; // 쇼핑몰 화면의 리뷰 작성 기한('YYYY-MM-DD' 또는 화면 문구). 가져오기가 채운다
  /** 무신사 체험단 후기: 작성 화면의 만족도 질문(필수, 5단계)과 고른 칸. docs/tasks/musinsa-trial-review.md */
  survey?: ReviewSurveyItem[];
  /** 무신사 체험단 필수 미션 '나만의 팁'(사용자가 적은 것만 본문에 들어감) */
  tip?: string;
};

/** 쇼핑몰·후기 종류별 규칙(서버 app/reviews/rules.py의 ReviewRules 그대로). 화면은 글자 수·문구·분기를 이 값으로만 정한다.
 *  후기 응답의 rules로 오고, 아직 후기가 없는 새 후기 화면은 reviewApi.rules()로 표 전체를 받는다. */
export type ReviewField = "seller" | "size_fit" | "usage_period" | "survey" | "tip";
export type ReviewRules = {
  platform: ReviewPlatform;
  kind: "purchase" | "trial";
  platform_name: string;
  /** 앱(PC의 Aside)이 대신 등록한다. false면 복사해 직접 올리고 [직접 등록했어요] */
  agent_post: boolean;
  /** [이대로 등록]에 별점이 꼭 있어야 한다 */
  rating_required: boolean;
  /** 한줄 요약 최대 글자 수. 0이면 한줄 요약 칸이 없다 */
  title_max: number;
  /** 끝에 붙는 무상 제공 문구(체험단이 아니면 빈 값) */
  notice: string;
  text_min: number;
  target_min: number | null;
  target_max: number;
  text_max: number;
  /** 쇼핑몰 칸의 글자 수가 text_min~text_max로 정해져 있다: 문구까지 넣어 세고 등록 전에 범위를 검사한다 */
  fixed_box: boolean;
  /** 후기 틀. musinsa_trial이면 무신사 '체험단 후기 작성' 화면 순서대로 안내한다 */
  form: "standard" | "musinsa_trial";
  body_info: boolean;
  /** '리뷰 쓸 상품' 가져오기 / 다른 구매자 리뷰·상품 정보 읽기를 하는 쇼핑몰인지 */
  sync: boolean;
  peers: boolean;
  /** 이 경우에만 보이는 입력 칸 */
  fields: ReviewField[];
  /** 만족도 기본 질문(fields에 survey가 있을 때) */
  survey_default: ReviewSurveyItem[];
  tip_max: number;
  /** 초안이 이보다 짧으면 '조금만 더 적어 주시면 좋아요' 질문을 보여 준다 */
  draft_help_chars: number;
};

/** 무신사 만족도 한 줄. step: 1 = 왼쪽 끝(left) ~ 5 = 오른쪽 끝(right), 무신사 화면의 동그라미 순서 그대로. 안 골랐으면 없음 */
export type ReviewSurveyItem = { key: string; question: string; left: string; right: string; step?: number };

export type ReviewPhoto = {
  id: number;
  position: number;
  url: string;
  width: number;
  height: number;
  blur_faces: boolean;
  original_name: string;
};

export type Review = {
  id: number;
  platform: ReviewPlatform;
  kind: "purchase" | "trial";
  trial_id: number | null;
  product_url: string;
  product_name: string;
  option_text: string;
  purchased_at: string | null;
  rating: number | null;
  answers: ReviewAnswers;
  draft: string;
  polished: string;
  final_text: string;
  title: string;
  status: ReviewStatus;
  error: string;
  source_key: string | null;
  review_url: string;
  image_url: string;
  delivered_at: string | null;
  /** 쿠팡 '리뷰 쓸 수 있는 상품' 목록에서 사라진 때(가져오기가 끝까지 읽었을 때만 채움). 다시 보이면 null */
  missing_since?: string | null;
  post_detail: string;
  posted_at: string | null;
  created_at: string;
  updated_at: string;
  photos: ReviewPhoto[];
  /** 첨삭 말투 샘플(상세·첨삭 요청 응답에만): 다른 구매자 리뷰 → 블로그 문체 샘플 → 없음 */
  style_ref?: {
    source: "peers" | "blog" | "none";
    count: number;
    peer_count?: number;
    topics?: string[];
    peer_read_at?: string | null; // 상품 페이지(상품 정보·다른 구매자 리뷰)를 마지막으로 읽은 때(없으면 아직 안 읽음)
    product_info?: string; // 상품 페이지에서 읽은 판매자 설명 요약(없으면 빈 값)
  } | null;
  /** 연결된 체험단(없거나 예전 서버면 null/undefined). review_due: 무신사가 보여 준 후기 마감, 없으면 받은 날 + 10일 */
  trial?: ReviewTrialInfo | null;
  /** 이 후기의 쇼핑몰·종류 규칙 */
  rules: ReviewRules;
  /** 지금 상태에서 할 수 있는 일(서버가 상태로 정한다): 글·사진 고치기, 첨삭 받기, 등록(이대로 등록·직접 등록했어요),
   *  다른 구매자 리뷰·상품 정보 다시 읽기 */
  can_edit: boolean;
  can_polish: boolean;
  can_approve: boolean;
  can_refresh_peers: boolean;
};

export type ReviewTrialInfo = {
  id: number;
  title: string;
  status: TrialStatus;
  source: string;
  review_due: string | null;
  review_days_left: number | null;
};

export type ReviewChanges = Partial<
  Pick<Review, "platform" | "kind" | "product_url" | "product_name" | "option_text" | "answers" | "draft" | "final_text" | "title">
> & { purchased_at?: string; rating?: number; clear_rating?: boolean };

export type ReviewSettings = {
  height_cm: number | null;
  weight_kg: number | null;
  usual_size: string;
  /** 쿠팡 리뷰 상품 하루 한 번 자동 가져오기(없으면 예전 서버: 보내지 않는다) */
  auto_sync?: boolean;
  /** 자동 가져오기 시각(한국 시간, 서버가 정함. 화면 안내용) */
  daily_sync_hour?: number;
};

/** 쿠팡 '리뷰 쓸 상품' 가져오기 작업(서버·연결기는 체험단 담당). */
export type ReviewSyncStatus = "queued" | "running" | "done" | "failed" | "cancelled";
export type ReviewSync = {
  id: number;
  platform: ReviewPlatform;
  status: ReviewSyncStatus;
  message: string;
  found: number;
  added: number;
  /** manual(버튼) / daily(하루 한 번 자동) / login_check([다시 로그인했어요] 확인 작업) */
  trigger?: "manual" | "daily" | "login_check";
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
};
export type ReviewSyncState = {
  sync: ReviewSync | null;
  connected?: boolean;
  has_aside_profile?: boolean;
  auto_sync?: boolean;
  daily_sync_hour?: number;
  /** 다음 자동 가져오기 시각(자동을 하지 않는 계정이면 null). 지났으면 PC 연결기가 켜지는 대로 */
  next_daily_at?: string | null;
  /** 쿠팡 로그인 상태(service_logins). lost면 자동 가져오기·등록이 멈춰 있다 */
  coupang_login?: LoginState;
};
export const isSyncActive = (sync: ReviewSync | null | undefined) =>
  !!sync && (sync.status === "queued" || sync.status === "running");

/** 서버·화면이 비교하는 글자 수(서버 review_length): 칸이 정해진 후기는 문구까지, 그 밖에는 무상 제공 문구를 뺀 본문 */
export const reviewLength = (text: string, rules: ReviewRules) =>
  (rules.fixed_box || !rules.notice ? text : text.replace(rules.notice, "")).trim().length;
export const REVIEW_MAX_PHOTOS = 10;

/** 무신사 체험단 응모 내역 당첨 탭(후기 작성 버튼이 있는 곳). 휴대폰은 앱 주소로 연다(체험단 카드와 같은 방식) */
export const MUSINSA_TRIAL_HISTORY_URL = "https://www.musinsa.com/preuser/history?tab=win";
export const MUSINSA_TRIAL_HISTORY_APP_URL = `musinsaad://web?link=${encodeURIComponent(MUSINSA_TRIAL_HISTORY_URL)}`;
export const REVIEW_MIN_DRAFT = 10;
/** 예전 가져오기가 '쿠팡 목록에서 사라짐'으로 실패 처리한 후기(서버 review_agent.VANISHED 문구). */
export const REVIEW_VANISHED = "쿠팡 리뷰 작성 목록에서 사라졌어요(작성 기간이 지났거나 이미 작성됨)";
/** 서버가 사라짐(missing_since)을 표시하는 등록 전 상태(review_agent.MISSING_STATUSES) */
const REVIEW_MISSING_STATUSES: ReviewStatus[] = ["todo", "draft", "polishing", "polished"];
export const REVIEW_MISSING_NOTE = "쿠팡 '리뷰 쓸 수 있는 상품'에서 사라졌어요. 기간이 지났거나 이미 리뷰를 썼을 수 있어요.";
/** 기간 지남: 쿠팡 목록에서 사라진 등록 전 후기(다시 나타나면 서버가 표시를 지운다). */
export const isReviewVanished = (review: Pick<Review, "status" | "error" | "missing_since">) =>
  (!!review.missing_since && REVIEW_MISSING_STATUSES.includes(review.status)) ||
  (review.status === "failed" && review.error.trim() === REVIEW_VANISHED);

/** 작성 기한 표시. 날짜면 D-3·D-day·기간 지남(7일 이내·지남은 urgent), 날짜가 아니면 화면 문구 그대로. */
export function reviewDeadline(deadline: string | undefined, today: Date = new Date()): { text: string; urgent: boolean } | null {
  const value = (deadline ?? "").trim();
  if (!value) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return { text: value, urgent: false };
  const due = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const days = Math.round((due.getTime() - start.getTime()) / 86400000);
  if (days < 0) return { text: "기간 지남", urgent: true };
  if (days === 0) return { text: "D-day", urgent: true };
  return { text: `D-${days}`, urgent: days <= 7 };
}

export const isReviewWorking = (status: ReviewStatus) => status === "polishing" || status === "posting";

export const reviewApi = {
  list: (statuses?: ReviewStatus[]) =>
    request<Review[]>(`/reviews${statuses?.length ? `?status=${statuses.join(",")}` : ""}`, { cache: "no-store" }),
  get: (id: number) => request<Review>(`/reviews/${id}`, { cache: "no-store" }),
  create: (form: FormData, onProgress?: (ratio: number) => void) => upload<Review>("/reviews", form, onProgress),
  update: (id: number, changes: ReviewChanges) => request<Review>(`/reviews/${id}`, json("PATCH", changes)),
  remove: (id: number) => request<void>(`/reviews/${id}`, { method: "DELETE" }),
  polish: (id: number) => request<Review>(`/reviews/${id}/polish`, { method: "POST" }),
  approve: (id: number, final_text: string, title: string) =>
    request<Review>(`/reviews/${id}/approve`, json("POST", { final_text, title })),
  /** 무신사처럼 앱이 올리지 못하는 쇼핑몰: 사용자가 직접 올린 뒤 등록됨으로 */
  manualPosted: (id: number, final_text: string, title: string) =>
    request<Review>(`/reviews/${id}/manual-posted`, json("POST", { final_text, title })),
  /** 체험단 카드의 [무신사 후기 쓰기]: 그 체험단에 연결된 무신사 후기를 열거나(created false) 새로 만든다(true) */
  fromTrial: (trialId: number) =>
    request<{ review: Review; created: boolean }>(`/reviews/from-trial/${trialId}`, { method: "POST" }),
  cancel: (id: number) => request<Review>(`/reviews/${id}/cancel`, { method: "POST" }),
  resolve: (id: number, posted: boolean) => request<Review>(`/reviews/${id}/resolve`, json("POST", { posted })),
  addPhotos: (id: number, form: FormData, onProgress?: (ratio: number) => void) =>
    upload<Review>(`/reviews/${id}/photos`, form, onProgress),
  removePhoto: (id: number, photoId: number) => request<Review>(`/reviews/${id}/photos/${photoId}`, { method: "DELETE" }),
  reorderPhotos: (id: number, photoIds: number[]) =>
    request<Review>(`/reviews/${id}/photos/order`, json("PUT", { photo_ids: photoIds })),
  setPhotoBlur: (id: number, photoId: number, blur_faces: boolean) =>
    request<Review>(`/reviews/${id}/photos/${photoId}`, json("PATCH", { blur_faces })),
  /** 쇼핑몰·후기 종류별 규칙 표 전체(새 후기 화면용. 후기가 있으면 review.rules를 쓴다) */
  rules: () => request<ReviewRules[]>("/reviews/rules", { cache: "no-store" }),
  settings: () => request<ReviewSettings>("/reviews/settings", { cache: "no-store" }),
  saveSettings: (settings: ReviewSettings) => request<ReviewSettings>("/reviews/settings", json("PUT", settings)),
  /** 쿠팡에서 가져오기. 서버에 아직 기능이 없으면 null. */
  currentSync: () =>
    request<ReviewSyncState>("/reviews/syncs/current", { cache: "no-store" }).catch((e) => {
      if (isNotFound(e)) return null;
      throw e;
    }),
  startSync: (platform: ReviewPlatform = "coupang") => request<ReviewSync>("/reviews/syncs", json("POST", { platform })),
  /** [다시 로그인했어요]: 리뷰관리 화면이 로그인 상태로 열리는지 읽기만 하는 짧은 확인 작업 */
  loginCheck: () => request<{ sync: ReviewSync }>("/reviews/syncs/login-check", json("POST")),
  /** [다른 구매자 리뷰 다시 읽기]: 이 후기를 안 읽음으로 돌리고 쿠팡 가져오기를 시작한다. */
  refreshPeers: (id: number) =>
    request<{ review: Review; started: boolean; message: string }>(`/reviews/${id}/peers/refresh`, { method: "POST" }),
  cancelSync: (id: number) => request<ReviewSync>(`/reviews/syncs/${id}/cancel`, { method: "POST" }),
};
