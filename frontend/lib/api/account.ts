// 계정, 로그인 상태, Codex 다시 로그인, 홈(메인 담당).
import { isNotFound, json, request } from "./core";

/* ───────── 계정 ───────── */

export type SessionUser = {
  id: number;
  username: string;
  display_name: string;
  is_admin: boolean;
  /** 체험단 신청·고르기에 쓸 Aside 브라우저 프로필이 연결됐는지. */
  has_aside_profile: boolean;
  /** 이 계정의 알림 받을 메일(비면 공용 주소). */
  notify_email?: string;
};

/**
 * locked: 로그인이 필요한 서버인지(false면 잠금 해제 개발 모드). setup_required: 계정이 하나도 없어 첫 관리자를 만들어야 함.
 * user: 로그인한 계정(계정 기능 이전 서버에는 없다).
 */
export type Session = { authenticated: boolean; locked?: boolean; setup_required?: boolean; user?: SessionUser | null };

/** 관리자 화면의 사용자 한 명. */
export type AdminUser = {
  id: number;
  username: string;
  display_name: string;
  is_admin: boolean;
  aside_profile: string | null;
  has_aside_profile?: boolean;
  notify_email?: string;
  disabled: boolean;
  created_at: string;
  updated_at: string;
};

/** 아이디 규칙(서버와 같게): 영어 소문자·숫자·밑줄 3~30자. */
export const USERNAME_PATTERN = /^[a-z0-9_]{3,30}$/;
/** 화면에서 먼저 막는 비밀번호 최소 길이. */
export const PASSWORD_MIN = 1; // 길이 제한 없음(빈 값만 막음)

export const userApi = {
  /** 관리자만. 아니면 403. */
  list: () => request<AdminUser[]>("/users", { cache: "no-store" }),
  create: (body: { username: string; display_name: string; password: string; aside_profile?: string | null }) =>
    request<AdminUser>("/users", json("POST", body)),
  /** password를 넣으면 비밀번호 재설정. aside_profile은 ""면 연결 해제(빼면 그대로). */
  update: (
    id: number,
    changes: { display_name?: string; password?: string; aside_profile?: string; disabled?: boolean; notify_email?: string },
  ) => request<AdminUser>(`/users/${id}`, json("PATCH", changes)),
};

export const meApi = {
  /** 내 이름 바꾸기, 또는 비밀번호 바꾸기(현재 비밀번호 확인). */
  update: (changes: { display_name?: string; current_password?: string; new_password?: string; notify_email?: string }) =>
    request<SessionUser>("/me", json("PATCH", changes)),
};

// ---------------------------------------------------------------- 로그인 상태(docs/tasks/login-state.md, 메인 담당)

export type LoginState = "ok" | "lost" | "unknown";
export type ServiceLoginView = {
  service: "musinsa" | "coupang" | "codex";
  label: string;
  global: boolean;
  href: string;
  state: LoginState;
  detail: string;
  pauses: string;
  how: string;
  checked_at: string | null;
  changed_at: string | null;
};

export const loginsApi = {
  list: () => request<{ items: ServiceLoginView[]; lost: string[] }>("/logins", { cache: "no-store" }),
};

// ---------------------------------------------------------------- 앱 화면에서 Codex 다시 로그인(기기 코드, 블로그 담당, 관리자만)

export type CodexLoginStatus = "idle" | "starting" | "waiting" | "done" | "failed" | "cancelled" | "expired";
export type CodexLoginView = {
  status: CodexLoginStatus;
  /** 기다리는 중(waiting)일 때만 들어 있다. */
  url: string;
  code: string;
  expires_at: string | null;
  message: string;
};

export const codexLoginApi = {
  get: () => request<CodexLoginView>("/codex/login", { cache: "no-store" }),
  start: () => request<CodexLoginView>("/codex/login", json("POST", { action: "start" })),
  cancel: () => request<CodexLoginView>("/codex/login", json("POST", { action: "cancel" })),
};

// ---------------------------------------------------------------- 홈 한눈에 보기(docs/tasks/home.md, 메인 담당)

export type HomeStat = { key: string; label: string; value: number | null; href: string | null; note?: string | null };
export type HomeTodo = {
  key: string;
  title: string;
  detail: string;
  href: string;
  action: string;
  due_days: number | null;
  priority: number;
};
export type HomeSummary = { stats: HomeStat[]; todos: HomeTodo[]; updated_at: string | null };
export type HomeArea = "trials" | "blog" | "clips" | "cards" | "shortforms"; // shortforms는 할 일만 있고 요약 카드는 없다

export const homeApi = {
  /** 기능별 요약. 아직 그 기능이 요약을 안 만든 서버면 null(카드에 숫자 없이 버튼만 보임). */
  summary: (area: HomeArea) =>
    request<HomeSummary>(`/home/${area}`).catch((e) => {
      if (isNotFound(e)) return null;
      throw e;
    }),
};
