// 체험단(체험단 담당).
import { json, request } from "./core";
import type { PostStatus } from "./posts";
import type { ReviewStatus } from "./reviews";

/* ───────── 체험단 ───────── */

/**
 * new AI 후보 → (planned 예전 '신청 대상', 후보와 같이 다룬다) → applying 신청 진행 중(에이전트 신청 중·결과 확인 전)
 * → applied 신청함 / failed 신청 실패 → selected 선정 / not_selected 미선정 → received 받음 → posted 후기 씀(무신사 후기 또는 블로그 글).
 * skipped 관심 없음(후보에서 뺀 것. 목록 기본값에서 빠지고 다음 고르기에서 제외).
 */
export type TrialStatus =
  | "new"
  | "planned"
  | "applying"
  | "applied"
  | "failed"
  | "selected"
  | "not_selected"
  | "received"
  | "posted"
  | "skipped";

export const TRIAL_STATUS_LABEL: Record<TrialStatus, string> = {
  new: "AI Pick",
  planned: "AI Pick",
  applying: "신청 진행·확인 중",
  applied: "신청완료",
  failed: "신청 실패",
  selected: "선정",
  not_selected: "미선정",
  received: "받음",
  posted: "후기 씀",
  skipped: "관심 없음",
};

/** 에이전트가 신청에 넣을 수 있는 상태(서버 규칙과 같게). */
/**
 * 고르기 결과 한 줄: '신규 N건 중 M건 골랐어요 · 전체 X건 중 Y건'. 첫 기록은 '처음 기록 · 전체 X건 중 Y건 골랐어요'.
 * 신규 수를 세지 않은 예전 고르기는 null(예전 문구를 쓴다).
 */
export function pickSummaryLine(result: TrialPick["result"] | undefined): string | null {
  if (!result || typeof result.added_new !== "number" || typeof result.added !== "number") return null;
  const total = typeof result.scanned === "number" ? `전체 ${result.scanned}건 중 ${result.added}건` : `후보 ${result.added}건`;
  if (result.baseline) return `처음 기록 · ${total} 골랐어요`;
  return `신규 ${result.new ?? 0}건 중 ${result.added_new}건 골랐어요 · ${total}`;
}

export const TRIAL_APPLICABLE: TrialStatus[] = ["new", "planned", "failed"];

/** 신청 마감(apply_end)이 지났는지. 서버 can_apply와 같은 기준(마감 시각 <= 지금). 마감을 모르면 false. */
export function isApplyClosed(t: Pick<Trial, "apply_end">, now: number = Date.now()): boolean {
  if (!t.apply_end) return false;
  const end = Date.parse(t.apply_end);
  return !Number.isNaN(end) && end <= now;
}

/** 체크해서 신청을 맡길 수 있는 후보인지(신청 전 상태이고 마감 전). */
export function canSelectTrial(t: Pick<Trial, "status" | "apply_end">, now: number = Date.now()): boolean {
  return TRIAL_APPLICABLE.includes(t.status) && !isApplyClosed(t, now);
}

export type Trial = {
  id: number;
  source: string; // "musinsa"(무신사 체험단). 예전에 링크로 넣은 것은 "manual"
  source_key: string;
  url: string;
  title: string;
  brand: string;
  image_url: string; // 외부 이미지 주소. 비면 ""
  option_hint: string;
  apply_start: string | null;
  apply_end: string | null;
  announce_at: string | null;
  status: TrialStatus;
  options: string; // 신청할 때 고를 옵션과 우선순위(AI가 제안, 사용자가 고칠 수 있음). 비면 신청할 수 없다
  note: string;
  last_error: string;
  applied_at: string | null;
  post_id: number | null;
  /** 이 후보를 고른 AI 고르기 작업과 고른 이유. 0020 이전 서버에는 없다. */
  pick_id?: number | null;
  pick_reason?: string;
  /**
   * 마지막 신청 결과(에이전트가 보고한 것). 결과가 없거나 예전 서버면 비어 있다.
   * status: applied 신청함 / already 이미 신청 / failed / skipped / blocked / unknown
   * detail: 신청함이면 옵션·동의·패널티 요약, 멈춤이면 이유. session: Aside 세션 id.
   */
  last_result_status?: string | null;
  last_result_detail?: string | null;
  last_result_session?: string | null;
  last_result_at?: string | null;
  created_at: string;
  updated_at: string;
  days_left: number | null; // 마감까지 남은 날. 오늘 마감 0, 지났으면 음수, 모르면 null
  /**
   * 아래는 0022(발표일·결과 확인·선정 이후) 서버부터. 예전 서버에는 없다(undefined).
   * announce_days_left: 발표일까지 남은 날(오늘 0, 지났으면 음수, 모르면 null).
   * received_at: '받음'으로 표시한 때. review_due: 후기 마감(받은 날 + 10일), review_days_left: 후기 마감까지 남은 날.
   * result_checked_at/result_note: 결과 확인(무신사 응모 내역 읽기) 때 본 시각과 문구.
   */
  announce_days_left?: number | null;
  received_at?: string | null;
  review_due?: string | null;
  review_days_left?: number | null;
  result_checked_at?: string | null;
  result_note?: string;
  /** 연결된 블로그 글. */
  post?: { id: number; title: string; status: PostStatus } | null;
  /**
   * 0033부터(docs/tasks/musinsa-trial-review.md). review_due_at: 무신사 당첨 카드에 보인 후기 마감(결과 확인이 채움).
   * 있으면 review_due·review_days_left도 이 날짜 기준. review: 이 체험단에 연결된 무신사 후기(가장 최근 것).
   */
  review_due_at?: string | null;
  review?: { id: number; status: ReviewStatus } | null;
};

/** 체험단 수정(PATCH). received_at은 "YYYY-MM-DD"도 된다. post_id null이면 글 연결을 뗀다. */
export type TrialChanges = {
  title?: string;
  options?: string;
  note?: string;
  status?: TrialStatus;
  received_at?: string | null;
  post_id?: number | null;
};

export type TrialCheckStatus = "queued" | "running" | "done" | "failed" | "cancelled";

/** incremental: 발표 난 것만. sync: 개수가 다른 탭만 차이만큼(차이만 맞추기). full: 세 탭 끝까지(전체 다시 맞추기·처음 가져오기). */
export type TrialCheckMode = "incremental" | "sync" | "full";

/** 결과 확인 작업: Aside가 그 계정의 무신사 체험단 응모 내역을 읽기만 해서 당첨/미당첨을 반영한다. */
export type TrialCheck = {
  id: number;
  status: TrialCheckStatus;
  trigger: "manual" | "daily";
  message: string;
  /** 응모 내역에서 읽은 줄 수 */
  found: number;
  /** 상태를 바꾼 체험단 수 */
  updated: number;
  /** 결과 요약(서버가 주면 쓴다. 없으면 found/updated/message만 보인다). */
  selected?: number;
  not_selected?: number;
  unmatched?: number;
  /** 결과 요약. musinsa_counts(무신사 응모 내역 탭 숫자)·app_counts(앱에서 같은 묶음으로 센 수), "전체" 등. */
  result?: {
    mode?: TrialCheckMode;
    /** sync: 연결기가 실제로 읽은 방식("sync" = 차이만, "full" = 예전 연결기가 세 탭을 다 읽음). */
    read_mode?: "sync" | "full";
    /** sync: 무신사에서 못 본 앱 카드(앱에만 있음, 자동으로 바꾸지 않음). */
    not_seen?: { id: number; history_id: string }[];
    musinsa_counts?: Record<string, number>;
    app_counts?: Record<string, number>;
    /** incremental: 발표일이 지났는데 당첨·종료 탭에서 못 찾은 대상 번호(다음 확인에서 다시 찾음). */
    missing_ids?: number[];
  };
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
};

export type TrialCheckState = {
  /** 마지막 확인 작업(없으면 null). */
  check: TrialCheck | null;
  has_aside_profile: boolean;
  /** 다음 하루 한 번 자동 확인 예정 시각(자동 확인 꺼짐·대상 없음이면 null). */
  next_daily_at: string | null;
  /** 이 계정의 무신사 체험단 기록 수. 0이면 [무신사 신청 내역 가져오기](full)를 보인다. 예전 서버에는 없다. */
  trial_count?: number;
  /** PC 연결기 상태(고르기 상태와 같은 모양, 서버가 주면). */
  enabled?: boolean;
  connected?: boolean;
};

/** 무신사 로그인 상태(service_logins)와 마지막 [다시 로그인했어요] 확인 작업(docs/tasks/login-state.md). */
export type TrialLoginCheckState = {
  state: "ok" | "lost" | "unknown";
  detail: string;
  changed_at: string | null;
  /** 마지막 로그인 확인 작업(trigger "login"). 없으면 null. */
  check: TrialCheck | null;
  connected: boolean;
  has_aside_profile: boolean;
  /** 무신사 보안 확인(사람인지 확인)에 막혀 자동 결과 확인·고르기를 쉬는 중인지. 예전 서버에는 없다. */
  challenge_blocked?: boolean;
  /** 막힘이 시작된 때. */
  challenge_since?: string | null;
};

export const isCheckActive = (check: TrialCheck | null | undefined) =>
  Boolean(check && (check.status === "queued" || check.status === "running"));

export type TrialSettings = {
  /** 에이전트가 신청할 때 필수 동의 대행(기본 꺼짐). */
  apply_consent?: boolean;
  /** 배송 요청사항 선택 칸에서 고를 문구(1~100자, 기본 "문 앞에 놔주세요"). */
  delivery_request?: string;
  /**
   * 옵션 고르는 기준(계정별, 최대 2000자). 있으면 옵션이 빈 후보도 AI가 이 기준으로 옵션을 정해 신청한다.
   * 예전 서버에는 없다(undefined).
   */
  option_criteria?: string;
  /** 하루 한 번 결과 자동 확인(기본 켜짐). 예전 서버에는 없다(undefined). */
  auto_check?: boolean;
  /**
   * 제외 조건(계정별, 최대 1000자). AI 고르기에서 빼고, 쉼표·줄바꿈으로 나눈 낱말이 상품명·브랜드에 있으면 앱이 한 번 더 거른다.
   * 예전 서버에는 없다(undefined).
   */
  exclude_criteria?: string;
  /** 하루 한 번 자동 고르기(매일 체험단 소식, 기본 켜짐). 예전 서버에는 없다(undefined). */
  auto_pick?: boolean;
  /** 자동 고르기 취향 문구(비우면 최근 취향 문구, 최대 2000자). 예전 서버에는 없다(undefined). */
  auto_pick_prompt?: string;
};

/** 매일 체험단 소식의 하루(한국 날짜). */
export type TrialDailyDay = {
  /** YYYY-MM-DD(한국 날짜) */
  date: string;
  /** 그날 처음 본 체험단 수. baseline 날은 '열려 있던 수'. */
  new: number;
  /** 그날 만든 고르기(수동·자동)로 앱에 추가된 후보 수. */
  picked: number;
  /** 그날 고른 후보 중 신규(그 고르기에서 처음 본 것) 수. 센 고르기가 없으면(예전 고르기) null. 예전 서버에는 없다. */
  picked_new?: number | null;
  /** '새로'의 기준: "어제 이후" 또는 "마지막 고르기(M/D) 이후". 앞선 기록이 없으면 "". 예전 서버는 없음. */
  since?: string;
  /** 그날 고르기들이 훑은 체험단 수 최대값(모르면 null). */
  scanned: number | null;
  /** 기록을 처음 시작한 날(새로 올라온 수로 보지 않는다). */
  baseline: boolean;
  /** 그날 본 번호를 기록한 고르기가 있는지. false면 new는 '기록 전'(0이 아님). 예전 서버에는 없다. */
  recorded?: boolean;
  pick_ids: number[];
  status: "done" | "running" | "queued" | "failed" | "none";
  message: string;
};

export type TrialDaily = {
  auto_pick: boolean;
  /** 자동 고르기 취향 문구 출처: 설정 / 최근 문구 / 없음 */
  prompt_source: "setting" | "recent" | "none";
  has_aside_profile: boolean;
  daily_pick_hour: number;
  /** 다음 자동 고르기 시각(지났으면 PC가 켜지는 대로). 자동 고르기를 안 하면 null. */
  next_daily_at: string | null;
  /** next_daily_at이 실패한 자동 고르기를 1시간 뒤 한 번 더 하는 시각인지. 예전 서버에는 없다. */
  next_daily_retry?: boolean;
  /** 무신사 로그인이 풀려 자동 고르기를 멈췄는지(service_logins). 예전 서버에는 없다. */
  login_lost?: boolean;
  /** 무신사 보안 확인에 막혀 자동 고르기를 쉬는 중인지. 예전 서버에는 없다. */
  challenge_blocked?: boolean;
  challenge_since?: string | null;
  no_prompt_message: string;
  today: TrialDailyDay;
  /** 오늘부터 과거로 */
  days: TrialDailyDay[];
};

/** 옵션 고르는 기준이 적혀 있는지. */
export const hasOptionCriteria = (settings: TrialSettings | null | undefined) => Boolean(settings?.option_criteria?.trim());

export type TrialPickStatus = "queued" | "running" | "done" | "failed" | "cancelled";

export type TrialPick = {
  id: number;
  prompt: string;
  max_count: number;
  status: TrialPickStatus;
  /** manual(버튼) / daily(하루 한 번 자동). 예전 서버에는 없다. */
  trigger?: "manual" | "daily";
  message: string;
  result: {
    added?: number; excluded?: number; duplicates?: number; invalid?: number; over?: number; scanned?: number; new?: number;
    /** 추가한 후보 중 이번 고르기에서 처음 본(신규) 수. 예전 고르기·본 번호를 안 보낸 연결기에는 없다. */
    added_new?: number;
    /** 이 계정의 첫 기록(모두 처음 본 것이라 신규 비교가 무의미). */
    baseline?: boolean;
  };
  aside_session: string;
  claimed_at: string | null;
  created_at: string;
  updated_at: string;
};

export type TrialPickState = {
  enabled: boolean;
  connected: boolean;
  pick: TrialPick | null;
  /** 최근에 쓴 취향 문구(앞이 최근, 최대 8개). */
  recent_prompts: string[];
  max_count: number;
};

export const isPickActive = (pick: TrialPick | null | undefined) =>
  Boolean(pick && (pick.status === "queued" || pick.status === "running"));

export const trialApi = {
  agentStatus: () => request<TrialAgentStatus>("/trials/executions", { cache: "no-store" }),
  startAgent: (body: { ids: number[]; request_id: string; delay_min_seconds: number; delay_max_seconds: number; pilot_confirmed: boolean }) =>
    request<TrialExecution>("/trials/executions", json("POST", body)),
  cancelAgent: (id: string) => request<TrialExecution>(`/trials/executions/${id}/cancel`, json("POST", {})),
  /**
   * 멈춘 작업의 남은 상품(pending)과 다시 시도로 고른 항목(retry_ids)으로 새 작업을 만든다.
   * 설정(동의 대행·배송·옵션 기준)은 지금 값, 대기 시간은 예전 작업 값. 확인 필요 작업은 서버가 먼저 닫는다.
   */
  resumeExecution: (jobId: string, body: { request_id: string; retry_ids: number[]; pilot_confirmed: boolean }) =>
    request<TrialExecution>(`/trials/executions/${jobId}/resume`, json("POST", body)),
  /** AI 고르기: Aside가 취향 문구로 후보를 고른다(신청하지 않음). 진행 중이면 409, PC 연결이 없으면 503. */
  startPick: (body: { prompt: string; max_count: number }) => request<TrialPick>("/trials/picks", json("POST", body)),
  pickState: () => request<TrialPickState>("/trials/picks/current", { cache: "no-store" }),
  cancelPick: (id: number) => request<TrialPick>(`/trials/picks/${id}/cancel`, json("POST", {})),
  /** 최근 취향 문구 기록 하나 지우기(문구 그대로). 남은 기록을 돌려준다. 없는 문구여도 200. */
  deleteRecentPrompt: (prompt: string) =>
    request<{ recent_prompts: string[] }>("/trials/picks/recent-prompts", json("DELETE", { prompt })),
  /** statuses를 비우면 관심 없음(skipped)을 뺀 전부. */
  listTrials: (statuses?: TrialStatus[]) =>
    request<Trial[]>(`/trials${statuses?.length ? `?status=${statuses.join(",")}` : ""}`, { cache: "no-store" }),
  updateTrial: (id: number, changes: TrialChanges) => request<Trial>(`/trials/${id}`, json("PATCH", changes)),
  deleteTrial: (id: number) => request<void>(`/trials/${id}`, json("DELETE")),
  /** 후보 목록 비우기: 신청 전 후보(new, planned)를 모두 지운다. 관심 없음과 신청 기록은 남는다. */
  clearTrials: () => request<{ deleted: number; kept: number }>("/trials/clear", json("POST")),
  /** 결과 확인 전(applying) 상품을 사용자가 확인하고 기록: ok면 신청함, 아니면 신청 실패(+이유). */
  markTrialResult: (id: number, ok: boolean, error = "") =>
    request<Trial>(`/trials/${id}/result`, json("POST", ok ? { ok } : { ok, error })),
  getTrialSettings: () => request<TrialSettings>("/trials/settings", { cache: "no-store" }),
  saveTrialSettings: (changes: {
    apply_consent?: boolean;
    delivery_request?: string;
    option_criteria?: string;
    exclude_criteria?: string;
    auto_check?: boolean;
    auto_pick?: boolean;
    auto_pick_prompt?: string;
  }) => request<TrialSettings>("/trials/settings", json("PUT", changes)),
  /** 매일 체험단 소식(최근 days일, 기본 7). */
  daily: (days = 7) => request<TrialDaily>(`/trials/daily?days=${days}`, { cache: "no-store" }),
  /** 결과 확인 시작. 진행 중이거나 Aside 프로필이 없으면 409. */
  /**
   * 결과 확인 시작. incremental(기본): 발표 지난 신청만, 당첨·종료 탭만 읽음(대상이 없으면 409 "발표가 지난 신청이 없어요…").
   * full: 세 탭 끝까지(무신사/앱 개수가 다를 때 전체 다시 맞추기).
   */
  startCheck: (mode: TrialCheckMode = "incremental") =>
    request<TrialCheck>("/trials/checks", json("POST", { mode })),
  checkState: () => request<TrialCheckState>("/trials/checks/current", { cache: "no-store" }),
  cancelCheck: (id: number) => request<TrialCheck>(`/trials/checks/${id}/cancel`, json("POST", {})),
  /** 무신사 로그인 상태와 마지막 로그인 확인 작업. */
  loginCheckState: () => request<TrialLoginCheckState>("/trials/checks/login", { cache: "no-store" }),
  /** [다시 로그인했어요]: Aside가 무신사 로그인만 확인한다(읽기만). 이미 확인 중이면 그 작업. */
  requestLoginCheck: () => request<TrialCheck>("/trials/checks/login", json("POST", {})),
};

export type TrialExecution = {
  id: string;
  status: "queued" | "starting" | "running" | "needs_review" | "completed" | "cancelled" | "preflight_failed";
  cancel_requested: boolean;
  message: string;
  updated_at: string;
  delay_min_seconds: number;
  delay_max_seconds: number;
  /** 작업을 만들 때 설정에서 복사한 값. */
  apply_consent?: boolean;
  delivery_request?: string;
  items: { trial_id: number; title: string; option: string; status: string; detail: string; evidence: string }[];
  /** 아직 신청하지 않은(pending) 항목 수. 예전 서버에는 없다(undefined). */
  remaining?: number;
  /** 다시 시도할 수 있는 항목(결과 미확인·접근 제한·실패). 예전 서버에는 없다(undefined). */
  retryable?: TrialRetryable[];
};
export type TrialRetryable = { trial_id: number; title: string; status: "unknown" | "blocked" | "failed"; detail: string };
/** 남은 상품을 이어서 신청할 수 있는 작업 상태. */
export const RESUMABLE_STATUSES: TrialExecution["status"][] = ["needs_review", "cancelled", "completed", "preflight_failed"];
export type TrialAgentStatus = {
  enabled: boolean;
  /** 웹에서 Aside로 실제 신청(서버 설정 TRIAL_WEB_APPLY). 2026-11-25 무신사 신청이 앱 전용이 돼 기본 false. 예전 서버는 없음 */
  web_apply?: boolean;
  /** 체험단 잠시 멈춤(서버 설정 TRIALS_PAUSED, 2026-12-03). 고르기·결과 확인·로그인 확인·신청을 모두 쉰다. 예전 서버는 없음 */
  paused?: boolean;
  connected: boolean;
  execution: TrialExecution | null;
  max_items: number;
};
