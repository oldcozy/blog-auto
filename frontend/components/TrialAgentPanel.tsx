"use client";

import { useEffect, useRef, useState } from "react";

import { trialApi, type TrialAgentStatus, type TrialExecution, type TrialSettings } from "@/lib/api";

import { DEFAULT_DELIVERY_REQUEST, TrialSettingsForm, type TrialRunner } from "./TrialTools";
import styles from "./Trials.module.css";

const LABELS: Record<string, string> = {
  queued: "PC 전달 대기", starting: "시작 전 점검 중(Aside 로그인 확인)", running: "신청 진행 중", needs_review: "확인 필요 · 중단됨",
  completed: "처리 완료", cancelled: "중단됨", pending: "대기", applied: "신청 완료",
  already: "이미 신청", failed: "실패", skipped: "건너뜀", blocked: "접근 제한", unknown: "결과 미확인",
  preflight_failed: "시작 전 점검 실패 · 상품은 대기 유지",
};

const FINISHED = ["completed", "cancelled", "preflight_failed"];

const shorten = (text: string, limit = 12) => (text.length > limit ? `${text.slice(0, limit)}…` : text);

/** 동의 대행·배송 요청 한 줄 요약. */
function policyText(source: { apply_consent?: boolean; delivery_request?: string } | null | undefined, short = false) {
  if (!source || source.apply_consent === undefined) return "";
  const delivery = source.delivery_request ?? DEFAULT_DELIVERY_REQUEST;
  return `동의 대행 ${source.apply_consent ? "켜짐" : "꺼짐"} · 배송 "${short ? shorten(delivery) : delivery}"`;
}

/** 지금 작업이나 지난 작업의 상품별 진행·결과. */
function ItemList({ job }: { job: TrialExecution }) {
  return (
    <ul className={styles.jobItems}>
      {job.items.map((item) => (
        <li key={item.trial_id}>
          <strong>
            #{item.trial_id} {item.title}
          </strong>{" "}
          — {LABELS[item.status] || item.status}
          {item.option && (
            <>
              <br />
              {item.option}
            </>
          )}
          {item.detail && <p>{item.detail}</p>}
          {item.evidence && <p>{item.evidence}</p>}
        </li>
      ))}
    </ul>
  );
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
};

/** 앱의 명시적 신청 클릭만 작업으로 만든다. 서버는 대상 사이트 세션을 받지 않는다. */
export function TrialAgentPanel({ ids, beforeStart, onChanged, settings, onSettings, missingOptions = 0, onRunner }: Props) {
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
  const settingsLine = [policyText(settings, true), validDelay ? `대기 ${minimum}~${maximum}초` : "대기 시간 확인 필요"]
    .filter(Boolean)
    .join(" · ");
  const canStart =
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
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        requestRef.current = { signature, id: Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("") };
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

  const doneCount = job ? job.items.filter((i) => !["pending", "running"].includes(i.status)).length : 0;
  const jobPolicy = job ? policyText(job) : "";

  return (
    <section className="card" aria-labelledby="trial-agent-title">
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
          {/* 목록이 길어 기본은 접어 둔다(진행 n/N과 중단 버튼은 늘 보임) */}
          <details>
            <summary>상품별 진행</summary>
            <ItemList job={job} />
          </details>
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
      {ids.length > limit && <p className="notice warn">한 묶음은 최대 {limit}개까지 신청할 수 있어요.</p>}
      {missingOptions > 0 && (
        <p className="notice warn">
          고른 것 중 {missingOptions}개는 고를 옵션이 비어 있어요. 카드에 옵션을 적거나 체크를 풀어 주세요.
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
          <ItemList job={job} />
        </details>
      )}
    </section>
  );
}
