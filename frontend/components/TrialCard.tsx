"use client";

import { useEffect, useRef, useState } from "react";

import { TRIAL_CATEGORY_LABEL, TRIAL_STATUS_LABEL, trialApi, type Trial, type TrialStatus } from "@/lib/api";
import { effectiveVerdict, optionToPick } from "@/lib/trialSequence";

import styles from "./Trials.module.css";

/** 상태 표시 색(globals.css의 .badge 모양을 빌려 쓴다). */
const BADGE: Record<TrialStatus, string> = {
  new: "",
  planned: "draft",
  applying: "queued",
  applied: "approved",
  failed: "failed",
  selected: "published",
  not_selected: "",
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

type Props = {
  trial: Trial;
  defaultOptions: string;
  /** 체크 칸을 보여 줄지(차례로 신청에 넣을 수 있는 상태일 때만). */
  selectable: boolean;
  checked: boolean;
  onToggle: (id: number) => void;
  onChange: (trial: Trial) => void;
  onRemove: (id: number) => void;
  /** 관심 없음으로 보냈을 때(되돌리기 안내용). */
  onSkipped: (trial: Trial, previous: TrialStatus) => void;
  onError: (message: string) => void;
  /** 옵션 저장 요청을 알린다(일괄 신청 전에 저장이 끝나기를 기다리려고). */
  trackSave: (pending: Promise<unknown>) => void;
};

/**
 * 체험단 상품 한 줄: 체크, 사진, 이름, 브랜드, 마감 D-day, 고를 옵션, 메뉴(⋯), 상태별 결과 버튼.
 * 신청 전(new, planned, skipped)에는 분류(추천/확인 필요/제외)에 따라 모양이 다르다.
 * - 추천: 규칙으로 정한 옵션을 크게. [바꾸기]로 이 상품만 다른 옵션을 적는다.
 * - 확인 필요: 이유와 옵션 입력 칸.
 * - 제외: 이유와 "그래도 신청 대상에 넣기".
 * 옵션은 칸을 벗어날 때 저장한다.
 */
export function TrialCard({ trial, defaultOptions, selectable, checked, onToggle, onChange, onRemove, onSkipped, onError, trackSave }: Props) {
  const [options, setOptions] = useState(trial.options);
  const [savedAt, setSavedAt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [failing, setFailing] = useState(false);
  const [failReason, setFailReason] = useState("");
  const [imageFailed, setImageFailed] = useState(false);
  const [editingOption, setEditingOption] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  // 서버 값이 바뀌면(결과 붙여넣기 등) 입력 칸도 따라간다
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

  /** 제외된 것을 그래도 신청 대상에 넣는다(적은 옵션이 있으면 같이 저장). */
  async function include() {
    const value = options.trim();
    await run(() =>
      trialApi.updateTrial(trial.id, { status: "planned", ...(value !== trial.options.trim() ? { options: value } : {}) }),
    );
  }

  async function mark(ok: boolean) {
    if (await run(() => trialApi.markTrialResult(trial.id, ok, ok ? "" : failReason.trim()))) {
      setFailing(false);
      setFailReason("");
    }
  }

  const dday = ddayLabel(trial.days_left);
  const showImage = Boolean(trial.image_url) && !imageFailed;
  const status = trial.status;
  const beforeApply = status === "new" || status === "planned" || status === "skipped";
  const verdict = status === "skipped" ? "exclude" : effectiveVerdict(trial);
  const picked = optionToPick(trial);
  const optionsEditable = ["new", "planned", "failed", "applying", "skipped"].includes(status);
  // 추천 카드는 옵션을 크게 보여 주고, [바꾸기]를 눌렀을 때만 입력 칸을 연다
  const showOptionInput =
    optionsEditable && (!beforeApply || verdict !== "recommend" || editingOption || !picked);
  const reason =
    status === "skipped" ? "관심 없음으로 뺐어요" : verdict !== "recommend" ? trial.verdict_reason || (verdict === "check" ? "옵션을 확인해 주세요" : "") : "";
  const itemClass = [styles.item, !selectable && styles.noCheck, !showImage && styles.noImage, checked && styles.checked]
    .filter(Boolean)
    .join(" ");

  return (
    <li className={itemClass}>
      {selectable && (
        <label className={styles.check} aria-label={`${trial.title} 고르기`}>
          <input type="checkbox" checked={checked} onChange={() => onToggle(trial.id)} />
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
          <h3 className={styles.title}>{trial.title || trial.url}</h3>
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
                {status === "planned" && (
                  <li role="none">
                    <button type="button" role="menuitem" disabled={busy} onClick={() => setStatus("new")}>
                      규칙대로 다시 나누기
                    </button>
                  </li>
                )}
                {status === "skipped" && (
                  <li role="none">
                    <button type="button" role="menuitem" disabled={busy} onClick={() => setStatus("new")}>
                      관심 없음 풀기
                    </button>
                  </li>
                )}
                {status !== "skipped" && (
                  <li role="none">
                    <button type="button" role="menuitem" disabled={busy} onClick={() => setStatus("skipped")}>
                      관심 없음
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
          {status !== "new" && status !== "skipped" && <span className={`badge ${BADGE[status]}`}>{TRIAL_STATUS_LABEL[status]}</span>}
          {beforeApply && trial.category && <span className={styles.category}>{TRIAL_CATEGORY_LABEL[trial.category]}</span>}
          {dday && <span className={`${styles.dday} ${dday.tone ? styles[dday.tone] : ""}`}>{dday.text}</span>}
          {trial.apply_end && <span>{dateLabel(trial.apply_end)}까지</span>}
          {trial.announce_at && <span>발표 {dateLabel(trial.announce_at)}</span>}
          {trial.applied_at && status !== "applying" && <span>신청 {dateLabel(trial.applied_at)}</span>}
        </div>

        {trial.option_hint && <p className={styles.optionHint}>고를 수 있는 것: {trial.option_hint}</p>}

        {beforeApply && reason && (
          <p className={`${styles.reason} ${verdict === "check" ? styles.reasonCheck : ""}`}>
            {verdict === "check" ? "⚠ " : "⊘ "}
            {reason}
          </p>
        )}

        {beforeApply && verdict === "recommend" && picked && !editingOption && (
          <div className={styles.pickBox}>
            <span className={styles.pickLabel}>고를 옵션</span>
            <strong className={styles.pickText}>{picked}</strong>
            <button type="button" className="link-btn" onClick={() => setEditingOption(true)}>
              바꾸기
            </button>
          </div>
        )}

        {showOptionInput ? (
          <div className={styles.optionField}>
            <label htmlFor={`trial-options-${trial.id}`} className={styles.optionLabel}>
              <span>{beforeApply && verdict === "check" ? "고를 옵션 적기" : "옵션과 우선순위"}</span>
              {savedAt > 0 && !busy && <span className={styles.saved}>저장됨</span>}
            </label>
            <input
              id={`trial-options-${trial.id}`}
              type="text"
              autoFocus={editingOption}
              value={options}
              maxLength={300}
              placeholder={
                trial.planned_option && !trial.options
                  ? `비우면 규칙대로: ${trial.planned_option}`
                  : defaultOptions
                    ? `비우면 기본: ${defaultOptions}`
                    : "예: 사이즈 M, 없으면 L / 색상 블랙"
              }
              onChange={(e) => {
                setOptions(e.target.value);
                setSavedAt(0);
              }}
              onBlur={async () => {
                await saveOptions();
                setEditingOption(false);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") (e.target as HTMLInputElement).blur();
              }}
            />
          </div>
        ) : (
          !beforeApply && picked && <p className={styles.optionHint}>고른 옵션: {picked}</p>
        )}

        {beforeApply && verdict === "exclude" && (
          <div className={styles.rowActions}>
            <button type="button" className="btn small soft" disabled={busy} onClick={include}>
              그래도 신청 대상에 넣기
            </button>
          </div>
        )}

        {status === "failed" && trial.last_error && <p className={styles.errorText}>실패 이유: {trial.last_error}</p>}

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
        {status === "applied" && (
          <div className={styles.rowActions}>
            <button type="button" className="btn small soft" disabled={busy} onClick={() => setStatus("selected")}>
              선정됐어요
            </button>
            <button type="button" className="btn small" disabled={busy} onClick={() => setStatus("not_selected")}>
              미선정
            </button>
          </div>
        )}
        {status === "selected" && (
          <div className={styles.rowActions}>
            <button type="button" className="btn small soft" disabled={busy} onClick={() => setStatus("received")}>
              받았어요
            </button>
            <button type="button" className="btn small" disabled title="다음 업데이트에서 열려요">
              블로그 글 만들기(준비 중)
            </button>
          </div>
        )}
        {status === "received" && (
          <div className={styles.rowActions}>
            <button type="button" className="btn small" disabled title="다음 업데이트에서 열려요">
              블로그 글 만들기(준비 중)
            </button>
          </div>
        )}
        {(status === "not_selected" || status === "received" || status === "selected") && (
          <div style={{ marginTop: 4 }}>
            <button
              type="button"
              className="link-btn"
              disabled={busy}
              onClick={() => setStatus(status === "received" ? "selected" : "applied")}
            >
              {status === "received" ? "받음 표시 취소" : "결과 표시 취소"}
            </button>
          </div>
        )}

        {confirmDelete && (
          <div className="confirm" role="alert">
            <p>이 체험단을 목록에서 지울까요? 되돌릴 수 없어요. 다시 보고 싶지 않을 뿐이면 &apos;관심 없음&apos;을 쓰세요.</p>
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
