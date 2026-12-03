"use client";

/**
 * 신청 공용 조각(2026-11-17부터 '에이전트가 신청' 카드 대신): 상태 이름, 이어서 신청 상자(ResumeBox, 맨 위 상태 줄에서 씀),
 * 요청 번호, 설정 요약. 신청 시작은 TrialApplyDock, 진행 상태·중단은 TrialStatusStrip, 설정은 /trials/settings.
 */
import { useRef, useState } from "react";

import { hasOptionCriteria, trialApi, type TrialExecution, type TrialSettings } from "@/lib/api";

import { DEFAULT_DELIVERY_REQUEST } from "./TrialTools";
import styles from "./Trials.module.css";

export const LABELS: Record<string, string> = {
  queued: "PC 전달 대기", starting: "시작 전 점검 중(Aside 로그인 확인)", running: "신청 진행 중", needs_review: "확인 필요 · 중단됨",
  completed: "처리 완료", cancelled: "중단됨", pending: "대기", applied: "신청 완료",
  already: "이미 신청", failed: "실패", skipped: "건너뜀", blocked: "접근 제한", unknown: "결과 미확인",
  preflight_failed: "시작 전 점검 실패 · 상품은 대기 유지",
};

/** 맨 위 상태 줄에 보이는 신청 작업 이름("신청: PC 전달 대기" 등). 이름표는 LABELS 한 벌만 쓴다. */
export const applyLabel = (status: string) =>
  status === "running" ? LABELS.running : `신청: ${LABELS[status] ?? LABELS.running}`;

export const FINISHED = ["completed", "cancelled", "preflight_failed"];

/** 응답이 유실되어도 같은 요청 번호로 다시 보내 중복 실행을 막는다. */
export const newRequestId = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");

const shorten =(text: string, limit = 12) => (text.length > limit ? `${text.slice(0, limit)}…` : text);

/** 동의 대행·배송 요청 한 줄 요약. */
export function policyText(source: { apply_consent?: boolean; delivery_request?: string } | null | undefined, short = false) {
  if (!source || source.apply_consent === undefined) return "";
  const delivery = source.delivery_request ?? DEFAULT_DELIVERY_REQUEST;
  return `동의 대행 ${source.apply_consent ? "켜짐" : "꺼짐"} · 배송 "${short ? shorten(delivery) : delivery}"`;
}

type ResumeProps = {
  job: TrialExecution;
  settings?: TrialSettings | null;
  connected: boolean;
  /** Aside 프로필이 없어 신청할 수 없음(안내는 패널 아래에 따로 보인다). */
  blocked: boolean;
  onResumed: (execution: TrialExecution) => void;
};

/**
 * 멈춘 작업(확인 필요·중단·완료·점검 실패)의 남은 상품을 새 작업으로 이어서 신청한다.
 * 설정은 서버가 지금 값으로 새로 읽고, 대기 시간은 지난 작업 값을 그대로 쓴다.
 */
export function ResumeBox({ job, settings, connected, blocked, onResumed }: ResumeProps) {
  const remaining = job.remaining ?? 0;
  const retryable = job.retryable ?? [];
  const [open, setOpen] = useState(false);
  // 기본: 결과 미확인(Aside 실행 실패·크레딧 부족 등)은 다시 시도, 접근 제한·실패는 그대로 둔다.
  const [retryIds, setRetryIds] = useState<number[]>(() =>
    retryable.filter((r) => r.status === "unknown").map((r) => r.trial_id),
  );
  const [agreed, setAgreed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const busyRef = useRef(false);
  const requestRef = useRef<{ signature: string; id: string } | null>(null);

  const total = remaining + retryIds.length;
  const label = remaining > 0 ? `남은 ${remaining}개 이어서 신청` : `확인 필요 ${retryable.length}개 다시 신청`;
  const criteriaLine =
    settings?.option_criteria === undefined ? "" : hasOptionCriteria(settings) ? "옵션 기준 있음" : "옵션 기준 없음";
  const settingsSummary = [criteriaLine, policyText(settings)].filter(Boolean).join(" · ");
  const canResume = !blocked && connected && !busy && agreed && total > 0;

  function toggleRetry(id: number, checked: boolean) {
    setRetryIds((current) => (checked ? [...current.filter((x) => x !== id), id] : current.filter((x) => x !== id)));
    // 고른 상품이 바뀌면 동의를 다시 받는다.
    setAgreed(false);
  }

  async function resume() {
    if (busyRef.current || !canResume) return;
    busyRef.current = true;
    setBusy(true);
    setError("");
    try {
      const ordered = retryable.map((r) => r.trial_id).filter((id) => retryIds.includes(id));
      const signature = JSON.stringify([job.id, ordered]);
      if (requestRef.current?.signature !== signature) requestRef.current = { signature, id: newRequestId() };
      const execution = await trialApi.resumeExecution(job.id, {
        request_id: requestRef.current.id,
        retry_ids: ordered,
        pilot_confirmed: true,
      });
      onResumed(execution);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  const leftParts = [
    remaining > 0 ? `아직 신청하지 않은 상품 ${remaining}개` : "",
    retryable.length > 0 ? `확인이 필요한 상품 ${retryable.length}개` : "",
  ].filter(Boolean);

  if (!open) {
    return (
      <div className={styles.resumeBox}>
        <p>지난 신청이 끝까지 가지 못했어요. {leftParts.join(", ")}가 남았어요.</p>
        <div className="actions">
          <button type="button" className="btn primary grow" disabled={blocked} onClick={() => setOpen(true)}>
            {label}
          </button>
        </div>
      </div>
    );
  }

  const titleId = `resume-${job.id}`;
  return (
    <div className={styles.resumeBox} role="group" aria-labelledby={titleId}>
      <p id={titleId}>
        <strong>이어서 신청</strong> · 남은 {remaining}개{retryable.length > 0 && ` + 다시 시도 ${retryIds.length}개`}
      </p>
      <ul className={styles.resumeSummary}>
        <li>지금 설정으로 신청해요: {settingsSummary || "설정을 불러오지 못했어요"}</li>
        <li>
          대기 시간은 지난 작업 그대로 {job.delay_min_seconds}~{job.delay_max_seconds}초예요.
        </li>
        <li className="hint">
          설정을 바꾸려면 &apos;체험단 설정&apos;에서 고친 뒤 이어서 신청하세요. 이미 신청됐거나 마감된 상품은 빠져요.
        </li>
      </ul>

      {retryable.length > 0 && (
        <>
          <p className="hint" style={{ margin: "12px 0 0" }}>
            다시 시도할 상품을 체크하세요. 체크하지 않은 상품은 그대로 둬요.
          </p>
          <ul className={styles.retryList}>
            {retryable.map((item) => (
              <li key={item.trial_id}>
                <label className={styles.retryRow}>
                  <input
                    type="checkbox"
                    checked={retryIds.includes(item.trial_id)}
                    disabled={busy}
                    onChange={(e) => toggleRetry(item.trial_id, e.target.checked)}
                  />
                  <span className={styles.retryText}>
                    <span className={styles.retryTitle}>
                      {item.title} <span className="hint">· {LABELS[item.status] ?? item.status}</span>
                    </span>
                    {item.detail && (
                      <span className={styles.retryDetail} title={item.detail}>
                        {item.detail}
                      </span>
                    )}
                    {item.status === "unknown" && (
                      <span className={styles.retryWarn}>
                        실제로 신청됐을 수 있어요. 무신사 응모 내역에서 확인한 뒤 다시 시도하세요.
                      </span>
                    )}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </>
      )}

      <label className={styles.resumeAgree}>
        <input
          type="checkbox"
          checked={agreed}
          disabled={busy || total === 0}
          onChange={(e) => setAgreed(e.target.checked)}
        />
        <span>고른 상품을 확인했고 실제 신청에 동의해요</span>
      </label>
      <div className="actions">
        <button type="button" className="btn" disabled={busy} onClick={() => setOpen(false)}>
          닫기
        </button>
        <button type="button" className="btn primary grow" disabled={!canResume} onClick={resume}>
          {busy ? "처리 중…" : total > 0 ? `${total}개 이어서 신청` : "이어서 할 상품이 없어요"}
        </button>
      </div>
      {!connected && <p className="hint">PC 실행기가 연결되면 이어서 신청할 수 있어요.</p>}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
