"use client";

import { useEffect, useRef, useState } from "react";

import { TRIAL_CATEGORY_LABEL, trialApi, type Trial } from "@/lib/api";
import { effectiveVerdict, openProductTab, optionToPick, type SequenceResult, type SequenceState } from "@/lib/trialSequence";

import styles from "./Trials.module.css";

const FAIL_REASONS = ["원하는 옵션 품절", "신청 마감", "조건이 안 맞음"];

type Props = {
  state: SequenceState;
  /** 목록의 최신 값(이름, 사진, 옵션을 여기서 찾는다). */
  trials: Trial[];
  /** 진행 상태를 바꾼다. null을 돌려주면 끝낸다. */
  onState: (update: (current: SequenceState) => SequenceState | null) => void;
  onUpdated: (trials: Trial[]) => void;
  /** 진행은 남겨 두고 패널만 닫는다. */
  onHide: () => void;
};

/**
 * 차례로 신청: 상품 페이지를 하나씩 새 탭으로 열고, 정해 둔 옵션을 크게 보여 준다.
 * 사용자가 무신사에서 직접 고르고 신청한 뒤 [신청함]/[건너뜀]/[실패]를 누르면 결과를 저장하고,
 * 같은 클릭 안에서 다음 상품 페이지를 연다(사용자 클릭 밖에서 열면 팝업 차단에 걸린다).
 * 건너뜀은 서버 상태를 바꾸지 않는다(목록에 그대로 남아 나중에 다시 신청할 수 있다).
 */
export function TrialSequencePanel({ state, trials, onState, onUpdated, onHide }: Props) {
  const [failing, setFailing] = useState(false);
  const [failReason, setFailReason] = useState("");
  const [error, setError] = useState("");
  const [retrying, setRetrying] = useState(false);
  const sheetRef = useRef<HTMLDivElement>(null);

  const total = state.ids.length;
  const done = state.index >= total;
  const currentId = done ? null : state.ids[state.index];
  const trial = currentId === null ? null : trials.find((t) => t.id === currentId) ?? null;

  useEffect(() => {
    setFailing(false);
    setFailReason("");
    sheetRef.current?.scrollTo({ top: 0 });
  }, [state.index]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onHide();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onHide]);

  async function save(id: number, result: SequenceResult, reason: string) {
    try {
      const updated = await trialApi.markTrialResult(id, result === "applied", reason);
      onUpdated([updated]);
      onState((current) => {
        const entry = current.results[id];
        return entry ? { ...current, results: { ...current.results, [id]: { ...entry, saved: true } } } : current;
      });
      return true;
    } catch (e) {
      setError(`#${id} 결과를 저장하지 못했어요: ${(e as Error).message}`);
      return false;
    }
  }

  function decide(result: SequenceResult) {
    if (currentId === null) return;
    const reason = result === "failed" ? failReason.trim() : "";
    // 다음 상품 페이지를 먼저 연다(이 클릭 안에서 열어야 막히지 않는다)
    const nextIndex = state.index + 1;
    const nextTrial = nextIndex < total ? trials.find((t) => t.id === state.ids[nextIndex]) : undefined;
    if (nextTrial) openProductTab(nextTrial.url);
    setError("");
    onState((current) => ({
      ...current,
      index: Math.max(current.index, nextIndex),
      results: {
        ...current.results,
        [currentId]: { result, ...(reason ? { reason } : {}), saved: result === "skipped" },
      },
    }));
    if (result !== "skipped") void save(currentId, result, reason);
  }

  function back() {
    setError("");
    onState((current) => ({ ...current, index: Math.max(0, current.index - 1) }));
  }

  async function retryUnsaved() {
    setRetrying(true);
    setError("");
    for (const [id, entry] of Object.entries(state.results)) {
      if (!entry.saved) await save(Number(id), entry.result, entry.reason ?? "");
    }
    setRetrying(false);
  }

  const entries = Object.values(state.results);
  const count = (result: SequenceResult) => entries.filter((e) => e.result === result).length;
  const unsaved = entries.filter((e) => !e.saved).length;

  return (
    <div className={styles.sheetBackdrop} role="presentation" onClick={(e) => e.target === e.currentTarget && onHide()}>
      <div className={styles.sheet} role="dialog" aria-modal="true" aria-labelledby="sequence-heading" ref={sheetRef}>
        <div className={styles.sheetHead}>
          <h2 id="sequence-heading">
            차례로 신청 <span className={styles.sheetCount}>{done ? `${total}개 끝` : `${state.index + 1} / ${total}`}</span>
          </h2>
          <button type="button" className="link-btn" onClick={onHide}>
            잠시 닫기
          </button>
        </div>
        <div className={styles.progress} aria-hidden="true">
          <span style={{ width: `${(Math.min(state.index, total) / Math.max(1, total)) * 100}%` }} />
        </div>

        {error && <p className="notice error">{error}</p>}

        {done ? (
          <div className={styles.summary}>
            <p className={styles.summaryLine}>
              신청 <strong>{count("applied")}</strong> · 건너뜀 <strong>{count("skipped")}</strong> · 실패 <strong>{count("failed")}</strong>
            </p>
            <p className="card-sub">
              신청한 것은 &apos;신청함&apos; 탭에 있어요. 건너뛴 것은 목록에 그대로 있어서 나중에 다시 신청할 수 있어요.
            </p>
            {unsaved > 0 && (
              <div className="notice warn">
                <p>결과 {unsaved}개를 아직 저장하지 못했어요.</p>
                <div className="actions">
                  <button type="button" className="btn grow" disabled={retrying} onClick={retryUnsaved}>
                    {retrying ? "저장하는 중…" : "다시 저장"}
                  </button>
                </div>
              </div>
            )}
            <div className="actions">
              <button type="button" className="btn" onClick={back}>
                이전
              </button>
              <button type="button" className="btn primary grow" onClick={() => onState(() => null)}>
                끝내기
              </button>
            </div>
          </div>
        ) : trial === null ? (
          <div className={styles.summary}>
            <p className="card-sub">#{currentId} 체험단을 목록에서 찾지 못했어요(지웠거나 아직 불러오는 중).</p>
            <div className="actions">
              <button type="button" className="btn primary grow" onClick={() => decide("skipped")}>
                건너뛰기
              </button>
            </div>
          </div>
        ) : (
          <SequenceItem
            trial={trial}
            previous={state.results[trial.id]?.result}
            failing={failing}
            failReason={failReason}
            onFailReason={setFailReason}
            onFailing={setFailing}
            onDecide={decide}
            onBack={state.index > 0 ? back : undefined}
          />
        )}
      </div>
    </div>
  );
}

const RESULT_LABEL: Record<SequenceResult, string> = { applied: "신청함", skipped: "건너뜀", failed: "실패" };

function SequenceItem({
  trial,
  previous,
  failing,
  failReason,
  onFailReason,
  onFailing,
  onDecide,
  onBack,
}: {
  trial: Trial;
  previous?: SequenceResult;
  failing: boolean;
  failReason: string;
  onFailReason: (value: string) => void;
  onFailing: (value: boolean) => void;
  onDecide: (result: SequenceResult) => void;
  onBack?: () => void;
}) {
  const [imageFailed, setImageFailed] = useState(false);
  const picked = optionToPick(trial);
  const needsCheck = effectiveVerdict(trial) === "check" && !trial.options.trim();

  return (
    <>
      <div className={styles.seqItem}>
        {trial.image_url && !imageFailed && (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            className={styles.seqThumb}
            src={trial.image_url}
            alt=""
            referrerPolicy="no-referrer"
            onError={() => setImageFailed(true)}
          />
        )}
        <div className={styles.body}>
          {trial.brand && <p className={styles.brand} style={{ margin: 0 }}>{trial.brand}</p>}
          <h3 className={styles.title}>{trial.title || trial.url}</h3>
          <p className={styles.meta} style={{ marginTop: 4 }}>
            {trial.category && <span className={styles.category}>{TRIAL_CATEGORY_LABEL[trial.category]}</span>}
            {previous && <span>앞서 {RESULT_LABEL[previous]}으로 표시함</span>}
          </p>
        </div>
      </div>

      <div className={`${styles.seqOption} ${needsCheck || !picked ? styles.seqOptionCheck : ""}`}>
        <span className={styles.pickLabel}>고를 옵션</span>
        <strong>{picked || "정해진 옵션이 없어요"}</strong>
        {(needsCheck || !picked) && (
          <span className={styles.seqOptionNote}>{trial.verdict_reason || "페이지에서 옵션을 보고 직접 골라 주세요."}</span>
        )}
      </div>

      <a className={`btn ${styles.seqOpen}`} href={trial.url} target="_blank" rel="noopener noreferrer">
        상품 페이지 열기 ↗
      </a>
      <p className="hint" style={{ margin: "6px 0 0" }}>
        무신사에서 옵션을 고르고 신청한 뒤 아래를 누르면 결과를 저장하고 다음 상품을 새 탭으로 열어요.
      </p>

      {failing ? (
        <div className={styles.seqFail}>
          <div className="chips" role="group" aria-label="실패 이유 고르기">
            {FAIL_REASONS.map((reason) => (
              <button
                key={reason}
                type="button"
                className="chip"
                aria-pressed={failReason === reason}
                onClick={() => onFailReason(failReason === reason ? "" : reason)}
              >
                {reason}
              </button>
            ))}
          </div>
          <input
            type="text"
            value={failReason}
            maxLength={300}
            onChange={(e) => onFailReason(e.target.value)}
            placeholder="실패 이유(선택)"
            aria-label="실패 이유"
          />
          <div className={styles.seqButtons}>
            <button type="button" className="btn danger solid" onClick={() => onDecide("failed")}>
              실패로 적고 다음
            </button>
            <button type="button" className="btn" onClick={() => onFailing(false)}>
              취소
            </button>
          </div>
        </div>
      ) : (
        <div className={styles.seqButtons}>
          <button type="button" className={`btn primary ${styles.seqMain}`} onClick={() => onDecide("applied")}>
            신청함 ✓
          </button>
          <button type="button" className="btn" onClick={() => onDecide("skipped")}>
            건너뜀
          </button>
          <button type="button" className="btn danger" onClick={() => onFailing(true)}>
            실패
          </button>
        </div>
      )}
      {onBack && (
        <button type="button" className="link-btn" onClick={onBack}>
          ← 이전 상품
        </button>
      )}
    </>
  );
}
