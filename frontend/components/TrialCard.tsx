"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { REVIEW_STATUS_LABEL, STATUS_LABEL, TRIAL_STATUS_LABEL, reviewApi, trialApi, type Trial, type TrialStatus } from "@/lib/api";

import styles from "./Trials.module.css";

/** 상태 표시 색(globals.css의 .badge 모양을 빌려 쓴다). */
const BADGE: Record<TrialStatus, string> = {
  new: "",
  planned: "",
  applying: "queued",
  applied: "approved",
  failed: "failed",
  selected: "published",
  not_selected: "failed",
  received: "published",
  posted: "published",
  skipped: "",
};

/** 마감 표시. 마감일을 모르면 null. */
export function ddayLabel(daysLeft: number | null): { text: string; tone: "" | "soon" | "today" | "over" } | null {
  if (daysLeft === null || daysLeft === undefined) return null;
  if (daysLeft < 0) return { text: "마감 지남", tone: "over" };
  if (daysLeft === 0) return { text: "오늘 마감", tone: "today" };
  return { text: `D-${daysLeft}`, tone: daysLeft <= 3 ? "soon" : "" };
}

const dateLabel = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString("ko-KR", { month: "long", day: "numeric" }) : "";

/** "11/24" 모양 짧은 날짜. */
const shortDate = (iso: string | null | undefined) => {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : `${d.getMonth() + 1}/${d.getDate()}`;
};

/** 날짜 입력 칸 값(YYYY-MM-DD, 이 기기 시간대). */
const toDateInput = (iso: string | null | undefined) => {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

/** 오늘부터 그 날까지 남은 날(서버 값이 없을 때만 쓰는 대체 계산). */
function daysFromToday(iso: string | null | undefined, plusDays = 0): number | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const target = new Date(d.getFullYear(), d.getMonth(), d.getDate() + plusDays).getTime();
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  return Math.round((target - today) / 86400000);
}

type Tone = "" | "soon" | "today" | "over";

/** 신청함 카드의 발표일 표시. 발표일을 모르면 null. */
function announceLabel(trial: Trial): { text: string; tone: Tone } | null {
  if (!trial.announce_at) return null;
  const days = trial.announce_days_left !== undefined ? trial.announce_days_left : daysFromToday(trial.announce_at);
  const date = shortDate(trial.announce_at);
  if (days === null) return { text: `발표 ${date}`, tone: "" };
  if (days < 0) return { text: "발표 완료 · 결과 확인 전", tone: "soon" };
  if (days === 0) return { text: `오늘 발표 (${date})`, tone: "today" };
  return { text: `발표 ${date} · D-${days}`, tone: "" };
}

/** 후기 마감 남은 날: 무신사가 보여 준 마감(review_due_at), 없으면 받은 날 + 10일. 둘 다 모르면 null. */
function reviewDaysLeft(trial: Trial): number | null {
  if (trial.review_days_left !== undefined) return trial.review_days_left;
  if (trial.review_due_at) return daysFromToday(trial.review_due_at);
  return daysFromToday(trial.received_at, 10);
}

function reviewLabel(days: number): { text: string; tone: Tone } {
  if (days < 0) return { text: `마감 ${-days}일 지남`, tone: "over" };
  if (days === 0) return { text: "오늘 마감", tone: "today" };
  return { text: `D-${days}`, tone: days <= 3 ? "soon" : "" };
}

const timeLabel = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";

/** 마지막 신청 결과 종류(에이전트가 보고한 값). */
const RESULT_LABEL: Record<string, string> = {
  applied: "신청 완료",
  already: "이미 신청돼 있었어요",
  failed: "신청하지 못했어요",
  skipped: "건너뛰었어요",
  blocked: "접근 제한으로 멈췄어요",
  unknown: "결과를 확인하지 못했어요",
};
const RESULT_OK = ["applied", "already"];

/** 체험단 카드 아래 마지막 신청 결과 한두 줄. 신청함이면 옵션·동의·패널티 요약, 멈췄으면 이유. */
function LastResult({ trial }: { trial: Trial }) {
  const [open, setOpen] = useState(false);
  const status = trial.last_result_status;
  if (!status) return null;
  const ok = RESULT_OK.includes(status);
  const detail = (trial.last_result_detail ?? "").trim();
  const session = (trial.last_result_session ?? "").trim();
  const at = timeLabel(trial.last_result_at);
  return (
    <div className={`${styles.lastResult} ${ok ? styles.lastOk : styles.lastStop}`}>
      <p className={styles.lastHead}>
        <strong>{ok ? "신청완료" : "멈춤"}</strong> · {RESULT_LABEL[status] ?? status}
        {at && <span className={styles.lastMeta}> · {at}</span>}
        {session && (
          <span className={styles.lastMeta} title={`Aside 세션 ${session}`}>
            {" "}
            · 세션 {session.length > 10 ? `${session.slice(0, 10)}…` : session}
          </span>
        )}
      </p>
      {detail && (
        <p className={open ? undefined : styles.lastDetail} style={open ? { margin: "2px 0 0", color: "var(--muted)" } : undefined}>
          {ok ? detail : `이유: ${detail}`}
        </p>
      )}
      {detail.length > 60 && (
        <button type="button" className="link-btn" style={{ fontSize: 13 }} onClick={() => setOpen((v) => !v)}>
          {open ? "접기" : "더 보기"}
        </button>
      )}
    </div>
  );
}

/** 결과 확인(무신사 응모 내역 읽기) 때 본 문구와 확인 시각 한 줄. */
function CheckedNote({ trial }: { trial: Trial }) {
  const note = (trial.result_note ?? "").trim();
  const at = timeLabel(trial.result_checked_at);
  if (!note && !at) return null;
  return (
    <p className={styles.checkedNote}>
      결과 확인{at && ` ${at}`}
      {note && <>: {note}</>}
    </p>
  );
}

/** 연결된 블로그 글 링크와 상태. */
function LinkedPost({ trial, busy, onUnlink }: { trial: Trial; busy: boolean; onUnlink: () => void }) {
  const post = trial.post;
  if (!post) return null;
  return (
    <p className={styles.postLink}>
      <span className="muted">연결된 글</span>
      <Link href={`/posts/${post.id}`}>{post.title.trim() || "제목 없는 글"}</Link>
      <span className={`badge ${post.status}`}>{STATUS_LABEL[post.status] ?? post.status}</span>
      <button type="button" className="link-btn" disabled={busy} onClick={onUnlink}>
        연결 끊기
      </button>
    </p>
  );
}

/**
 * 체험단 상세를 여는 주소 두 가지. 아니면 null(버튼을 숨긴다).
 * - web: 체험단 상세(https://www.musinsa.com/preuser/events/<번호>). 무신사 체험단은 번호로 다시 만들고, 그 밖에는 저장된
 *   주소가 상세 모양일 때만.
 * - app: 무신사 앱의 그 체험단 화면 `musinsaad://web?link=<인코딩한 web>`. 무신사 웹의 [체험단 신청]이 스스로 쓰는 앱 주소
 *   (2026-11-25 무신사 웹에서 관찰, 추적 값 dl_id·af_*는 뺌). www.musinsa.com에는 apple-app-site-association이 없어
 *   https 링크로는 앱이 바로 안 열린다. 공식 앱을 그 화면으로 여는 것일 뿐이고 신청은 사람이 앱에서 한다(docs/tasks/trials-flow.md).
 */
const EVENT_URL = /^https:\/\/www\.musinsa\.com\/preuser\/events\/\d{1,18}(?:[?#].*)?$/;
export function musinsaLinks(trial: Pick<Trial, "source" | "source_key" | "url">): { web: string; app: string } | null {
  const web =
    trial.source === "musinsa" && /^\d{1,18}$/.test(trial.source_key)
      ? `https://www.musinsa.com/preuser/events/${trial.source_key}`
      : EVENT_URL.test(trial.url ?? "")
        ? trial.url
        : null;
  return web ? { web, app: `musinsaad://web?link=${encodeURIComponent(web)}` } : null;
}

/** 손가락으로 누르는 기기(휴대폰·태블릿)인지. 무신사 체험단 신청은 앱에서만 돼서 PC에서는 안내만 바꾼다.
 *  사용자 에이전트는 보지 않는다(흉내·우회 없음). 서버 렌더 첫 화면은 휴대폰으로 둔다. */
function useTouchDevice() {
  const [touch, setTouch] = useState(true);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const query = window.matchMedia("(pointer: coarse)");
    const update = () => setTouch(query.matches);
    update();
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);
  return touch;
}

/** 신청 전 후보 상태(AI 후보 탭). */
export const CANDIDATE_STATUSES: TrialStatus[] = ["new", "planned"];
/** 선정결과 탭 상태: 결과 배지를 상품명 오른쪽에 둔다. */
const RESULT_STATUSES: TrialStatus[] = ["selected", "not_selected", "received", "posted"];

type Props = {
  trial: Trial;
  /** 체크 칸을 보여 줄지(에이전트 신청에 넣을 수 있는 상태일 때만). */
  selectable: boolean;
  /** 신청 마감이 지났음: 체크 칸을 끄고(이유를 보이고) 마감 표시를 '마감 지남'으로 한다. */
  closed?: boolean;
  /** 체크 칸을 끄는 다른 이유(예: 신청이 진행 중). 마우스를 올리면 보인다. */
  lockedReason?: string;
  /** 진행 중인 신청 작업에 들어 있어 차례를 기다리는 상품: '신청 대기 중' 배지를 보인다. */
  queued?: boolean;
  checked: boolean;
  onToggle: (id: number) => void;
  onChange: (trial: Trial) => void;
  onRemove: (id: number) => void;
  /** 후보에서 뺐을 때(되돌리기 안내용). */
  onSkipped: (trial: Trial, previous: TrialStatus) => void;
  onError: (message: string) => void;
  /** 옵션 저장 요청을 알린다(신청 전에 저장이 끝나기를 기다리려고). */
  trackSave: (pending: Promise<unknown>) => void;
  /** 웹 실제 신청이 켜져 있음(TRIAL_WEB_APPLY). 꺼져 있으면 옵션은 앱에서 고를 때 참고하는 메모라 '옵션을 적어야 신청' 경고를 숨긴다. */
  webApply?: boolean;
  /** 옵션 고르는 기준이 있음: 옵션이 비어도 AI가 기준으로 정해 신청할 수 있다. */
  hasCriteria?: boolean;
};

/**
 * 체험단 한 줄: 체크, 사진, 이름, 브랜드, 마감 D-day, AI가 고른 이유, 고를 옵션(고칠 수 있음), 메뉴(⋯), 상태별 결과 버튼.
 * 옵션은 칸을 벗어날 때 저장한다. 옵션이 비면 신청할 수 없다.
 */
export function TrialCard({ trial, selectable, closed = false, lockedReason = "", queued = false, checked, onToggle, onChange, onRemove, onSkipped, onError, trackSave, hasCriteria = false, webApply = false }: Props) {
  const [titleOpen, setTitleOpen] = useState(false);
  const [options, setOptions] = useState(trial.options);
  const [savedAt, setSavedAt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [failing, setFailing] = useState(false);
  const [failReason, setFailReason] = useState("");
  const [imageFailed, setImageFailed] = useState(false);
  const [editingDate, setEditingDate] = useState(false);
  const [receivedDate, setReceivedDate] = useState("");
  const [opening, setOpening] = useState(false);
  const router = useRouter();
  const menuRef = useRef<HTMLDivElement>(null);

  // 서버 값이 바뀌면 입력 칸도 따라간다
  useEffect(() => setOptions(trial.options), [trial.options]);

  useEffect(() => {
    if (!menuOpen) return;
    const close = (event: Event) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) setMenuOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", onKey);
    };
  }, [menuOpen]);

  async function run(action: () => Promise<Trial | void>) {
    setBusy(true);
    try {
      const result = await action();
      if (result) onChange(result);
      return true;
    } catch (e) {
      onError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function saveOptions() {
    const value = options.trim();
    if (value === trial.options.trim()) return;
    const pending = run(() => trialApi.updateTrial(trial.id, { options: value }));
    trackSave(pending);
    if (await pending) setSavedAt(Date.now());
  }

  async function setStatus(status: TrialStatus) {
    setMenuOpen(false);
    const previous = trial.status;
    await run(async () => {
      const updated = await trialApi.updateTrial(trial.id, { status });
      if (status === "skipped") onSkipped(updated, previous);
      return updated;
    });
  }

  async function remove() {
    setBusy(true);
    try {
      await trialApi.deleteTrial(trial.id);
      onRemove(trial.id);
    } catch (e) {
      onError((e as Error).message);
      setBusy(false);
    }
  }

  async function saveReceivedAt() {
    if (!receivedDate) return;
    if (await run(() => trialApi.updateTrial(trial.id, { received_at: receivedDate }))) setEditingDate(false);
  }

  // [무신사 후기 쓰기]: 연결된 무신사 후기를 열거나 새로 만들어 후기 화면으로(docs/tasks/musinsa-trial-review.md)
  async function openMusinsaReview() {
    setOpening(true);
    try {
      const { review } = await reviewApi.fromTrial(trial.id);
      router.push(`/reviews/${review.id}`);
    } catch (e) {
      onError((e as Error).message);
      setOpening(false);
    }
  }

  async function mark(ok: boolean) {
    if (await run(() => trialApi.markTrialResult(trial.id, ok, ok ? "" : failReason.trim()))) {
      setFailing(false);
      setFailReason("");
    }
  }

  // 신청 마감 D-day는 신청 전에만 의미가 있다(신청함 이후에는 발표일·후기 마감을 보인다)
  // 마감 시각이 지났으면 같은 날(오늘 마감)이어도 '마감 지남'으로 보인다(체크 칸 비활성과 같은 기준)
  const dday = ["applied", "selected", "not_selected", "received", "posted"].includes(trial.status)
    ? null
    : closed
      ? ddayLabel(-1)
      : ddayLabel(trial.days_left);
  const announce = trial.status === "applied" || trial.status === "applying" ? announceLabel(trial) : null;
  // 후기 마감: 받음 카드, 그리고 무신사가 마감을 보여 준 선정 카드(받기 전에도 마감이 정해져 있다)
  const showReviewBox = trial.status === "received" || (trial.status === "selected" && Boolean(trial.review_due_at));
  const reviewDays = showReviewBox ? reviewDaysLeft(trial) : null;
  const review = reviewDays === null ? null : reviewLabel(reviewDays);
  const reviewDue =
    trial.review_due ??
    trial.review_due_at ??
    (trial.received_at ? new Date(new Date(trial.received_at).getTime() + 10 * 86400000).toISOString() : null);
  const musinsaDue = Boolean(trial.review_due_at);
  const linkedReview = trial.review ?? null;
  const canMusinsaReview = trial.source === "musinsa" && (trial.status === "selected" || trial.status === "received");
  const showImage = Boolean(trial.image_url) && !imageFailed;
  const status = trial.status;
  const candidate = CANDIDATE_STATUSES.includes(status);
  const optionsEditable = ["new", "planned", "failed", "skipped"].includes(status);
  const emptyOption = (candidate || status === "failed") && !options.trim();
  const missingOption = webApply && emptyOption && !hasCriteria;
  const links = musinsaLinks(trial);
  const touch = useTouchDevice();
  const itemClass = [styles.item, !selectable && styles.noCheck, !showImage && styles.noImage, checked && styles.checked]
    .filter(Boolean)
    .join(" ");

  const resultStatus = RESULT_STATUSES.includes(status);
  // 체크 칸을 끄는 이유: 마감 지남이 먼저, 그다음 신청 진행 중 등(바깥에서 준 이유)
  const lockText = closed ? "신청 마감이 지나 고를 수 없어요" : queued ? "신청 차례를 기다리는 중이에요" : lockedReason;

  return (
    <li className={itemClass}>
      {selectable && (
        <label
          className={`${styles.check} ${lockText ? styles.checkClosed : ""}`}
          aria-label={lockText ? `${trial.title}: ${lockText}` : `${trial.title} 고르기`}
          title={lockText || undefined}
        >
          <input
            type="checkbox"
            checked={checked && !lockText}
            disabled={Boolean(lockText)}
            onChange={() => onToggle(trial.id)}
          />
        </label>
      )}
      {showImage && (
        // 외부 이미지라 next/image 대신 img. 주소를 넘기지 않게 referrer를 뺀다
        // eslint-disable-next-line @next/next/no-img-element
        <img
          className={styles.thumb}
          src={trial.image_url}
          alt=""
          loading="lazy"
          referrerPolicy="no-referrer"
          onError={() => setImageFailed(true)}
        />
      )}
      <div className={styles.body}>
        <div className={styles.headRow}>
          {/* 긴 상품명은 한 줄로 자르고(…) 마우스를 올리면 전체(title). 휴대폰은 제목을 누르면 전체를 펼친다 */}
          <h3
            className={`${styles.title} ${titleOpen ? styles.titleOpen : styles.titleCut}`}
            title={trial.title || trial.url}
            onClick={() => setTitleOpen((open) => !open)}
          >
            {trial.title || trial.url}
          </h3>
          {resultStatus && (
            // 선정결과 카드: 결과 배지와 신청일을 상품명 오른쪽 위에(휴대폰에서는 배지 아래 날짜를 작게)
            <span className={styles.headAside}>
              <span className={`badge ${BADGE[status]}`}>{TRIAL_STATUS_LABEL[status]}</span>
              {trial.applied_at && <span className={styles.headDate}>신청 {dateLabel(trial.applied_at)}</span>}
            </span>
          )}
          <div className={styles.menuWrap} ref={menuRef}>
            <button
              type="button"
              className={styles.menuBtn}
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-label="메뉴"
              onClick={() => setMenuOpen((open) => !open)}
            >
              ⋯
            </button>
            {menuOpen && (
              <ul className={styles.menu} role="menu">
                {status === "skipped" && (
                  <li role="none">
                    <button type="button" role="menuitem" disabled={busy} onClick={() => setStatus("new")}>
                      다시 후보로
                    </button>
                  </li>
                )}
                {(candidate || status === "failed") && (
                  <li role="none">
                    <button type="button" role="menuitem" disabled={busy} onClick={() => setStatus("skipped")}>
                      후보에서 빼기(관심 없음)
                    </button>
                  </li>
                )}
                <li role="none">
                  <a role="menuitem" href={trial.url} target="_blank" rel="noreferrer" onClick={() => setMenuOpen(false)}>
                    원래 페이지 열기
                  </a>
                </li>
                <li role="none">
                  <button
                    type="button"
                    role="menuitem"
                    className={styles.danger}
                    disabled={busy}
                    onClick={() => {
                      setMenuOpen(false);
                      setConfirmDelete(true);
                    }}
                  >
                    삭제
                  </button>
                </li>
              </ul>
            )}
          </div>
        </div>
        {trial.brand && <p className={styles.brand}>{trial.brand}</p>}
        <div className={styles.meta}>
          {queued && candidate && <span className="badge queued">신청 대기 중</span>}
          {!candidate && !resultStatus && <span className={`badge ${BADGE[status]}`}>{TRIAL_STATUS_LABEL[status]}</span>}
          {dday && <span className={`${styles.dday} ${dday.tone ? styles[dday.tone] : ""}`}>{dday.text}</span>}
          {trial.apply_end && dday && <span>{dateLabel(trial.apply_end)}까지</span>}
          {announce ? (
            <span className={`${styles.dday} ${announce.tone ? styles[announce.tone] : ""}`}>{announce.text}</span>
          ) : (
            trial.announce_at && <span>발표 {dateLabel(trial.announce_at)}</span>
          )}
          {trial.applied_at && status !== "applying" && !resultStatus && <span>신청 {dateLabel(trial.applied_at)}</span>}
        </div>

        {showReviewBox && (
          <div className={`${styles.reviewBox} ${review?.tone ? styles[review.tone] : ""}`}>
            {review ? (
              <p className={styles.reviewHead}>
                <span>{musinsaDue ? "무신사 후기 마감" : "후기 마감"}</span>
                <strong className={styles.reviewDays}>{review.text}</strong>
                {reviewDue && <span className={styles.reviewDate}>{shortDate(reviewDue)}까지</span>}
              </p>
            ) : (
              <p className={styles.reviewHead}>
                <span>받은 날을 적으면 후기 마감(받은 날부터 10일)을 알려 줘요.</span>
              </p>
            )}
            {status !== "received" ? null : editingDate ? (
              <div className={styles.dateEdit}>
                <input
                  type="date"
                  aria-label="받은 날"
                  value={receivedDate}
                  max={toDateInput(new Date().toISOString())}
                  onChange={(e) => setReceivedDate(e.target.value)}
                />
                <button type="button" className="btn small soft" disabled={busy || !receivedDate} onClick={saveReceivedAt}>
                  저장
                </button>
                <button type="button" className="btn small" disabled={busy} onClick={() => setEditingDate(false)}>
                  취소
                </button>
              </div>
            ) : (
              <p className={styles.reviewMeta}>
                {trial.received_at ? `받은 날 ${shortDate(trial.received_at)}` : "받은 날 모름"}
                {" · "}
                <button
                  type="button"
                  className="link-btn"
                  disabled={busy}
                  onClick={() => {
                    setReceivedDate(toDateInput(trial.received_at ?? new Date().toISOString()));
                    setEditingDate(true);
                  }}
                >
                  날짜 고치기
                </button>
              </p>
            )}
            {review && review.tone === "over" && (
              <p className={styles.reviewWarn}>
                {musinsaDue ? "무신사 후기 마감이 지났어요." : "후기 기한(받은 날부터 10일)이 지났어요."} 다음 선정이 제한될 수 있어요.
              </p>
            )}
          </div>
        )}

        {trial.pick_reason && (candidate || status === "skipped") && (
          <p className={styles.optionHint}>고른 이유: {trial.pick_reason}</p>
        )}

        {optionsEditable ? (
          <div className={styles.optionField}>
            <label htmlFor={`trial-options-${trial.id}`} className={styles.optionLabel}>
              <span>고를 옵션{hasCriteria ? " (선택)" : ""}</span>
              {savedAt > 0 && !busy && <span className={styles.saved}>저장됨</span>}
            </label>
            <input
              id={`trial-options-${trial.id}`}
              type="text"
              value={options}
              maxLength={300}
              placeholder={
                !webApply
                  ? "앱에서 고를 옵션 메모. 예: 사이즈 M, 없으면 L"
                  : hasCriteria
                    ? "비우면 옵션 고르는 기준으로 AI가 골라요"
                    : "예: 사이즈 M, 없으면 L / 색상 블랙"
              }
              onChange={(e) => {
                setOptions(e.target.value);
                setSavedAt(0);
              }}
              onBlur={saveOptions}
              onKeyDown={(e) => {
                if (e.key === "Enter") (e.target as HTMLInputElement).blur();
              }}
            />
          </div>
        ) : (
          trial.options && <p className={styles.optionHint}>고른 옵션: {trial.options}</p>
        )}
        {webApply && emptyOption && hasCriteria && <p className={styles.optionHint}>옵션: 기준으로 AI가 판단</p>}
        {missingOption && (
          <p className={`${styles.reason} ${styles.reasonCheck}`}>⚠ 고를 옵션을 적어야 신청할 수 있어요. 원래 페이지에서 옵션을 확인하거나, 체험단 설정에 옵션 고르는 기준을 적어 주세요.</p>
        )}

        <LastResult trial={trial} />
        {status !== "applying" && <CheckedNote trial={trial} />}
        {linkedReview && (status === "selected" || status === "received" || status === "posted") && (
          <p className={styles.postLink}>
            <span className="muted">후기: {REVIEW_STATUS_LABEL[linkedReview.status] ?? linkedReview.status}</span>
            <Link href={`/reviews/${linkedReview.id}`}>무신사 후기 보기</Link>
          </p>
        )}
        {(status === "received" || status === "posted" || status === "selected") && (
          <LinkedPost trial={trial} busy={busy} onUnlink={() => void run(() => trialApi.updateTrial(trial.id, { post_id: null }))} />
        )}

        {/* 마지막 결과의 이유와 같으면 두 번 보이지 않는다 */}
        {status === "failed" && trial.last_error && trial.last_error.trim() !== (trial.last_result_detail ?? "").trim() && (
          <p className={styles.errorText}>실패 이유: {trial.last_error}</p>
        )}

        {/* 상태별 결과 표시 버튼 */}
        {status === "applying" && !failing && (
          <div className={styles.rowActions}>
            <button type="button" className="btn small soft" disabled={busy} onClick={() => mark(true)}>
              신청됨
            </button>
            <button type="button" className="btn small danger" disabled={busy} onClick={() => setFailing(true)}>
              실패
            </button>
          </div>
        )}
        {status === "applying" && failing && (
          <div className={styles.failRow}>
            <input
              type="text"
              value={failReason}
              maxLength={300}
              onChange={(e) => setFailReason(e.target.value)}
              placeholder="실패 이유(선택). 예: 옵션 품절"
              aria-label="실패 이유"
              autoFocus
            />
            <button type="button" className="btn small danger solid" disabled={busy} onClick={() => mark(false)}>
              실패로
            </button>
            <button type="button" className="btn small" disabled={busy} onClick={() => setFailing(false)}>
              취소
            </button>
          </div>
        )}
        {/* 2026-11-25 무신사 신청이 앱 전용이 돼(인계 기록 17-6) 휴대폰에서 직접 신청하고 표시한다.
            누르면 신청일이 오늘이 된다. 깜빡해도 결과 확인이 응모 내역 줄을 제목 닮음으로 이 후보에 맞춘다.
            휴대폰: 무신사 앱 주소(같은 탭, 앱으로 넘어가도 써봄 화면은 남는다). [웹에서 보기]는 2026-11-25 사용자 요청으로 뺐다.
            PC: 웹 상세(새 탭) + '휴대폰에서' 안내 */}
        {(candidate || status === "failed") && (
          <div className={styles.rowActions}>
            {links && touch && (
              <a href={links.app} className="btn small">
                무신사 앱에서 열기
              </a>
            )}
            {links && !touch && (
              <a href={links.web} target="_blank" rel="noreferrer" className="btn small">
                무신사에서 열기
              </a>
            )}
            <button type="button" className="btn small primary" disabled={busy} onClick={() => setStatus("applied")}>
              앱에서 신청함
            </button>
            <span className={styles.actionHint}>
              {touch
                ? "앱에서 신청하고 눌러 주세요(아이폰은 열기 확인 창이 한 번 떠요). 깜빡해도 결과 확인이 맞춰요."
                : "신청은 휴대폰 무신사 앱에서만 돼요. 휴대폰에서 써봄을 열어 눌러 주세요."}
            </span>
          </div>
        )}
        {status === "applied" && (
          <div className={styles.rowActions}>
            <button type="button" className="btn small primary" disabled={busy} onClick={() => setStatus("selected")}>
              선정됐어요
            </button>
            <button type="button" className="btn small" disabled={busy} onClick={() => setStatus("not_selected")}>
              미선정
            </button>
          </div>
        )}
        {/* 선정·받음: 주 버튼은 [무신사 후기 쓰기](연결된 후기가 있으면 이어 쓰기). 블로그 글은 작은 링크로
            (써봄 흐름: 체험단 → 블로그 → 카드뉴스, docs/tasks/musinsa-trial-review.md) */}
        {(status === "selected" || status === "received") && (
          <div className={styles.rowActions}>
            {canMusinsaReview &&
              (linkedReview ? (
                <Link href={`/reviews/${linkedReview.id}`} className="btn small primary">
                  무신사 후기 이어 쓰기
                </Link>
              ) : (
                <button type="button" className="btn small primary" disabled={busy || opening} onClick={openMusinsaReview}>
                  {opening ? "여는 중…" : "무신사 후기 쓰기"}
                </button>
              ))}
            {status === "selected" && (
              <button
                type="button"
                className={`btn small ${canMusinsaReview ? "soft" : "primary"}`}
                disabled={busy}
                onClick={() => setStatus("received")}
              >
                받았어요
              </button>
            )}
            {status === "received" && (
              <button type="button" className="btn small soft" disabled={busy} onClick={() => setStatus("posted")}>
                후기 썼어요
              </button>
            )}
            {status === "selected" && <span className={styles.actionHint}>[받았어요]는 오늘 받은 것으로 적혀요. 날짜는 나중에 고칠 수 있어요.</span>}
            {status === "received" && !trial.post && (
              <Link href={`/new?trial=${trial.id}`} className="link-btn">
                블로그 글 쓰기
              </Link>
            )}
          </div>
        )}
        {(status === "not_selected" || status === "received" || status === "selected" || status === "posted") && (
          <div style={{ marginTop: 4 }}>
            <button
              type="button"
              className="link-btn"
              disabled={busy}
              onClick={() => setStatus(status === "posted" ? "received" : status === "received" ? "selected" : "applied")}
            >
              {status === "posted" ? "후기 씀 표시 취소" : status === "received" ? "받음 표시 취소" : "결과 표시 취소"}
            </button>
          </div>
        )}

        {confirmDelete && (
          <div className="confirm" role="alert">
            <p>
              이 체험단을 목록에서 지울까요? 되돌릴 수 없고, 지우면 다음 고르기에서 다시 후보로 나올 수 있어요. 다시 보고 싶지 않을 뿐이면
              &apos;후보에서 빼기&apos;를 쓰세요.
            </p>
            <div className="actions">
              <button type="button" className="btn danger solid grow" disabled={busy} onClick={remove}>
                삭제하기
              </button>
              <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirmDelete(false)}>
                그만두기
              </button>
            </div>
          </div>
        )}
      </div>
    </li>
  );
}
