"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import {
  hasOptionCriteria,
  RESUMABLE_STATUSES,
  trialApi,
  type TrialAgentStatus,
  type TrialExecution,
  type TrialSettings,
} from "@/lib/api";

import { DEFAULT_DELIVERY_REQUEST, TrialSettingsForm, type TrialRunner } from "./TrialTools";
import styles from "./Trials.module.css";

const LABELS: Record<string, string> = {
  queued: "PC 전달 대기", starting: "시작 전 점검 중(Aside 로그인 확인)", running: "신청 진행 중", needs_review: "확인 필요 · 중단됨",
  completed: "처리 완료", cancelled: "중단됨", pending: "대기", applied: "신청 완료",
  already: "이미 신청", failed: "실패", skipped: "건너뜀", blocked: "접근 제한", unknown: "결과 미확인",
  preflight_failed: "시작 전 점검 실패 · 상품은 대기 유지",
};

const FINISHED = ["completed", "cancelled", "preflight_failed"];

/** 응답이 유실되어도 같은 요청 번호로 다시 보내 중복 실행을 막는다. */
const newRequestId = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");

const shorten =(text: string, limit = 12) => (text.length > limit ? `${text.slice(0, limit)}…` : text);

/** 동의 대행·배송 요청 한 줄 요약. */
function policyText(source: { apply_consent?: boolean; delivery_request?: string } | null | undefined, short = false) {
  if (!source || source.apply_consent === undefined) return "";
  const delivery = source.delivery_request ?? DEFAULT_DELIVERY_REQUEST;
  return `동의 대행 ${source.apply_consent ? "켜짐" : "꺼짐"} · 배송 "${short ? shorten(delivery) : delivery}"`;
}

type Props = {
  ids: number[];
  beforeStart: () => Promise<void>;
  onChanged: () => void;
  /** 신청 설정(필수 동의 대행·배송 요청사항). 접는 영역에서 보고 고친다. */
  settings?: TrialSettings | null;
  onSettings: (settings: TrialSettings) => void;
  /** 고른 것 중 옵션이 비어 신청할 수 없는 상품 수. */
  missingOptions?: number;
  /** PC 실행기 연결 상태를 페이지 위 상태 줄로 올린다. */
  onRunner?: (runner: TrialRunner) => void;
  /** 내 계정에 Aside 프로필이 연결되지 않음: 신청 버튼 대신 안내를 보인다. */
  noProfile?: ReactNode;
  /** 신청 설정 위에 넣는 한 줄(신청함 탭의 선정 결과 확인). */
  checkSlot?: ReactNode;
};

/**
 * 앱의 명시적 신청 클릭만 작업으로 만든다. 서버는 대상 사이트 세션을 받지 않는다.
 * 진행 상황은 처리 수(n/N), 상태, 전체 메시지, 중단만 보인다. 상품별 결과는 각 체험단 카드에 남는다.
 */
export function TrialAgentPanel({
  ids,
  beforeStart,
  onChanged,
  settings,
  onSettings,
  missingOptions = 0,
  onRunner,
  noProfile,
  checkSlot,
}: Props) {
  const [state, setState] = useState<TrialAgentStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [minimum, setMinimum] = useState(1);
  const [maximum, setMaximum] = useState(5);
  const [confirmedFor, setConfirmedFor] = useState("");
  const busyRef = useRef(false);
  const changedRef = useRef(onChanged);
  const runnerRef = useRef(onRunner);
  const lastVersion = useRef("");
  const requestRef = useRef<{ signature: string; id: string } | null>(null);
  changedRef.current = onChanged;
  runnerRef.current = onRunner;

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const next = await trialApi.agentStatus();
        if (stopped) return;
        setState(next);
        runnerRef.current?.({ enabled: next.enabled, connected: next.connected });
        if (next.execution && requestRef.current?.id === next.execution.id && FINISHED.includes(next.execution.status))
          requestRef.current = null;
        const version = next.execution ? `${next.execution.id}:${next.execution.updated_at}` : "";
        if (lastVersion.current && lastVersion.current !== version) changedRef.current();
        lastVersion.current = version;
      } catch {
        if (stopped) return;
        setState((current) => (current ? { ...current, connected: false } : null));
        runnerRef.current?.({ enabled: true, connected: false });
      } finally {
        if (!stopped) timer = setTimeout(refresh, 3000);
      }
    }
    void refresh();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, []);

  const job = state?.execution ?? null;
  const active = Boolean(job && !FINISHED.includes(job.status));
  const limit = 100;
  const selectionKey = JSON.stringify(ids);
  const confirmed = confirmedFor === selectionKey;
  const validDelay =
    Number.isInteger(minimum) && Number.isInteger(maximum) && minimum >= 1 && maximum >= minimum && maximum <= 300;
  const criteriaLine =
    settings?.option_criteria === undefined ? "" : hasOptionCriteria(settings) ? "옵션 기준 있음" : "옵션 기준 없음";
  const settingsLine = [criteriaLine, policyText(settings, true), validDelay ? `대기 ${minimum}~${maximum}초` : "대기 시간 확인 필요"]
    .filter(Boolean)
    .join(" · ");
  const canStart =
    !noProfile &&
    !busy &&
    Boolean(state?.connected) &&
    !active &&
    ids.length > 0 &&
    ids.length <= limit &&
    validDelay &&
    confirmed &&
    missingOptions === 0;

  async function start() {
    if (busyRef.current || !canStart) return;
    busyRef.current = true;
    setBusy(true);
    setError("");
    try {
      await beforeStart();
      const signature = JSON.stringify([ids, minimum, maximum]);
      // 응답이 유실되어도 같은 요청 번호로 보내 중복 실행을 막는다.
      if (requestRef.current?.signature !== signature) {
        requestRef.current = { signature, id: newRequestId() };
      }
      const execution = await trialApi.startAgent({
        ids,
        request_id: requestRef.current!.id,
        delay_min_seconds: minimum,
        delay_max_seconds: maximum,
        pilot_confirmed: true,
      });
      setState((current) => (current ? { ...current, execution } : current));
      changedRef.current();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      busyRef.current = false;
    }
  }

  async function stop() {
    if (!job || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError("");
    try {
      const execution = await trialApi.cancelAgent(job.id);
      setState((current) => (current ? { ...current, execution } : current));
      changedRef.current();
      requestRef.current = null;
    } catch (e) {
      setError((e as Error).message);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  function resumed(execution: TrialExecution) {
    setState((current) => (current ? { ...current, execution } : current));
    requestRef.current = null;
    changedRef.current();
  }

  const resumable = Boolean(
    job &&
      RESUMABLE_STATUSES.includes(job.status) &&
      ((job.remaining ?? 0) > 0 || (job.retryable?.length ?? 0) > 0),
  );

  const doneCount =job ? job.items.filter((i) => !["pending", "running"].includes(i.status)).length : 0;
  const jobPolicy = job ? policyText(job) : "";

  return (
    <section id="trial-agent" className="card" aria-labelledby="trial-agent-title">
      <h2 id="trial-agent-title">에이전트가 신청</h2>
      <p className="card-sub">체크한 후보를 카드에 적힌 옵션으로 Aside가 실제 신청해요.</p>

      {job && active && (
        <div className="notice warn" aria-live="polite">
          <p>
            <strong>{LABELS[job.status]}</strong> · {doneCount}/{job.items.length}개 처리
          </p>
          {jobPolicy && (
            <p className="hint">
              이 작업 설정: {jobPolicy} · 대기 {job.delay_min_seconds}~{job.delay_max_seconds}초
            </p>
          )}
          {job.message && <p>{job.message}</p>}
          <p className="hint">상품별 결과는 아래 각 체험단 카드에 나와요.</p>
          <div className="actions">
            <button
              type="button"
              className="btn grow"
              disabled={busy || (job.cancel_requested && job.status !== "needs_review")}
              onClick={stop}
            >
              {job.status === "needs_review" ? "확인 필요 작업 종료" : job.cancel_requested ? "중단 요청됨" : "중단 요청"}
            </button>
          </div>
        </div>
      )}

      {job && resumable && (
        <ResumeBox
          key={job.id}
          job={job}
          settings={settings}
          connected={Boolean(state?.connected)}
          blocked={Boolean(noProfile)}
          onResumed={resumed}
        />
      )}

      {checkSlot}

      <details className="fold">
        <summary>
          <span className={styles.foldTitle}>
            신청 설정
            {settingsLine && <span className="hint">{settingsLine}</span>}
          </span>
        </summary>
        {settings ? (
          <TrialSettingsForm settings={settings} onSaved={onSettings} />
        ) : (
          <p className="notice warn">설정을 불러오지 못했어요. 잠시 뒤 다시 열어 주세요.</p>
        )}
        <div className={styles.delayRow}>
          <label>
            최소 대기(초)
            <input
              type="number"
              min={1}
              max={300}
              value={Number.isNaN(minimum) ? "" : minimum}
              disabled={active || busy}
              onChange={(e) => setMinimum(e.target.valueAsNumber)}
            />
          </label>
          <label>
            최대 대기(초)
            <input
              type="number"
              min={minimum || 1}
              max={300}
              value={Number.isNaN(maximum) ? "" : maximum}
              disabled={active || busy}
              onChange={(e) => setMaximum(e.target.valueAsNumber)}
            />
          </label>
        </div>
        <p className="hint">
          상품 사이에 이 범위에서 기다려요(이 화면에서만 쓰는 값). 자동화 감지나 계정 제재를 막아 주지는 않아요. 로그인·보안 제한·결과
          미확인이 나오면 전체를 멈춰요.
        </p>
      </details>

      {noProfile ? (
        <div id="trial-apply" className={styles.applyBox}>
          <div className="notice warn" role="note" style={{ margin: 0 }}>
            {noProfile}
          </div>
        </div>
      ) : !ids.length && !active ? (
        // 체크한 것이 없으면 동의 칸·버튼 대신 한 줄만(화면을 짧게)
        <p className={styles.cardLine}>아래 목록에서 신청할 후보를 체크하면 여기서 신청해요.</p>
      ) : (
        <div id="trial-apply" className={styles.applyBox}>
          <label className={styles.settingRow}>
            <input
              type="checkbox"
              checked={confirmed}
              disabled={busy || active || !ids.length || ids.length > limit}
              onChange={(e) => setConfirmedFor(e.target.checked ? selectionKey : "")}
            />
            {ids.length
              ? `고른 ${ids.length}개와 옵션을 확인했고, 실제 신청에 동의해요`
              : "아래 목록에서 신청할 후보를 체크하세요"}
          </label>
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={!canStart} onClick={start}>
              {busy && !active ? "처리 중…" : ids.length ? `${ids.length}개 실제 신청` : "신청할 상품을 체크하세요"}
            </button>
          </div>
          {active && <p className="hint">진행 중인 신청이 끝나야 새로 신청할 수 있어요.</p>}
          {!active && ids.length > 0 && state && !state.connected && (
            <p className="hint">PC 실행기가 연결되면 신청할 수 있어요.</p>
          )}
        </div>
      )}
      {ids.length > limit && <p className="notice warn">한 묶음은 최대 {limit}개까지 신청할 수 있어요.</p>}
      {missingOptions > 0 && (
        <p className="notice warn">
          고른 것 중 {missingOptions}개는 고를 옵션이 비어 있어요. 카드에 옵션을 적거나, 위 신청 설정에 옵션 고르는 기준을 적거나, 체크를 풀어 주세요.
        </p>
      )}
      {!validDelay && <p className="notice warn">신청 설정의 대기 시간을 1~300초로, 최소가 최대보다 크지 않게 적어 주세요.</p>}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      {job && !active && (
        <details className="fold">
          <summary>
            <span className={styles.foldTitle}>
              지난 신청
              <span className="hint">
                {LABELS[job.status]} · {doneCount}/{job.items.length}개 처리
              </span>
            </span>
          </summary>
          {jobPolicy && (
            <p className="hint">
              설정: {jobPolicy} · 대기 {job.delay_min_seconds}~{job.delay_max_seconds}초
            </p>
          )}
          {job.message && <p className="notice warn">{job.message}</p>}
          <p className="hint">상품별 결과는 각 체험단 카드에 나와요.</p>
        </details>
      )}
    </section>
  );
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
function ResumeBox({ job, settings, connected, blocked, onResumed }: ResumeProps) {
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
          설정을 바꾸려면 아래 &apos;신청 설정&apos;에서 고친 뒤 이어서 신청하세요. 이미 신청됐거나 마감된 상품은 빠져요.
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
