"use client";

import { useEffect, useRef, useState } from "react";
import { trialApi, type TrialAgentStatus, type TrialSettings } from "@/lib/api";

const LABELS: Record<string, string> = {
  queued: "PC 전달 대기", starting: "시작 전 점검 중(Aside 로그인 확인)", running: "신청 진행 중", needs_review: "확인 필요 · 중단됨",
  completed: "처리 완료", cancelled: "중단됨", pending: "대기", applied: "신청 완료",
  already: "이미 신청", failed: "실패", skipped: "건너뜀", blocked: "접근 제한", unknown: "결과 미확인",
  preflight_failed: "시작 전 점검 실패 · 상품은 대기 유지",
};

type Props = {
  ids: number[];
  beforeStart: () => Promise<void>;
  onChanged: () => void;
  /** 신청 설정의 필수 동의 대행·배송 요청사항 표시용. */
  settings?: TrialSettings | null;
  /** 고른 것 중 옵션이 비어 신청할 수 없는 상품 수. */
  missingOptions?: number;
};

/** 앱의 명시적 신청 클릭만 작업으로 만든다. 서버는 대상 사이트 세션을 받지 않는다. */
export function TrialAgentPanel({ ids, beforeStart, onChanged, settings, missingOptions = 0 }: Props) {
  const [state, setState] = useState<TrialAgentStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [minimum, setMinimum] = useState(5);
  const [maximum, setMaximum] = useState(10);
  const [confirmedFor, setConfirmedFor] = useState("");
  const busyRef = useRef(false);
  const changedRef = useRef(onChanged);
  const lastVersion = useRef("");
  const requestRef = useRef<{ signature: string; id: string } | null>(null);
  changedRef.current = onChanged;

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const next = await trialApi.agentStatus();
        if (stopped) return;
        setState(next);
        if (next.execution && requestRef.current?.id === next.execution.id &&
            ["completed", "cancelled", "preflight_failed"].includes(next.execution.status)) requestRef.current = null;
        const version = next.execution ? `${next.execution.id}:${next.execution.updated_at}` : "";
        if (lastVersion.current && lastVersion.current !== version) changedRef.current();
        lastVersion.current = version;
      } catch {
        if (!stopped) setState((current) => current ? { ...current, connected: false } : null);
      } finally {
        if (!stopped) timer = setTimeout(refresh, 3000);
      }
    }
    void refresh();
    return () => { stopped = true; clearTimeout(timer); };
  }, []);

  const job = state?.execution;
  const active = job && !["completed", "cancelled", "preflight_failed"].includes(job.status);
  const limit = 100;
  const selectionKey = JSON.stringify(ids);
  const confirmed = confirmedFor === selectionKey;
  // 진행 중인 작업은 만들 때 복사한 값으로 동작한다. 그 외에는 지금 설정을 보여 준다.
  const policySource = active && job.apply_consent !== undefined ? job : settings;
  const consentLine = policySource?.apply_consent === undefined ? ""
    : `필수 동의 대행 ${policySource.apply_consent ? "켜짐" : "꺼짐"}${policySource.delivery_request ? ` · 배송 요청 "${policySource.delivery_request}"` : ""}${active ? " (이 작업 기준)" : " (신청 설정에서 바꿀 수 있어요)"}`;
  const validDelay = Number.isInteger(minimum) && Number.isInteger(maximum) && minimum >= 1 && maximum >= minimum && maximum <= 300;

  async function start() {
    if (busyRef.current || !ids.length || ids.length > limit || !state?.connected || active || !validDelay || !confirmed || missingOptions > 0) return;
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
        ids, request_id: requestRef.current!.id, delay_min_seconds: minimum, delay_max_seconds: maximum, pilot_confirmed: true,
      });
      setState((current) => current ? { ...current, execution } : current);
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
      setState((current) => current ? { ...current, execution } : current);
      changedRef.current();
      requestRef.current = null;
    } catch (e) {
      setError((e as Error).message);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="trial-agent-title">
      <h2 id="trial-agent-title">에이전트가 신청</h2>
      <p className="card-sub">체크한 AI 후보를 카드에 적힌 옵션으로 에이전트(Aside)가 실제 신청해요. PC의 Aside(무신사 로그인)와 연결기가 켜져 있어야 해요.</p>
      <p role="status">{state?.connected ? "PC 실행기 연결됨" : state?.enabled ? "PC 실행기 연결 안 됨" : "PC 실행기 설정 필요"}</p>
      {consentLine && <p className="card-sub">{consentLine}</p>}
      <div className="actions">
        <label>최소 대기(초) <input type="number" min={1} max={300} value={minimum} disabled={Boolean(active) || busy} onChange={(e) => setMinimum(e.target.valueAsNumber)} /></label>
        <label>최대 대기(초) <input type="number" min={minimum || 1} max={300} value={maximum} disabled={Boolean(active) || busy} onChange={(e) => setMaximum(e.target.valueAsNumber)} /></label>
      </div>
      <p className="card-sub">상품 사이에 이 범위에서 기다려요. 사람처럼 보이게 하는 기능이 아니며 자동화 감지나 계정 제재를 피한다고 보장하지 않아요. 로그인·보안 제한·결과 미확인 시 전체를 멈춰요.</p>
      <label><input type="checkbox" checked={confirmed} disabled={busy || Boolean(active) || !ids.length || ids.length > limit}
        onChange={(e) => setConfirmedFor(e.target.checked ? selectionKey : "")} />
        선택한 상품과 고를 옵션을 확인했으며 실제 신청에 동의해요. 한 묶음은 최대 {limit}개예요.
      </label>
      <div className="actions">
        <button type="button" className="btn primary" disabled={busy || !state?.connected || Boolean(active) || !ids.length || ids.length > limit || !validDelay || !confirmed || missingOptions > 0} onClick={start}>
          {busy ? "처리 중…" : ids.length ? `선택한 ${ids.length}개 실제 신청` : "신청할 상품을 체크하세요"}
        </button>
        {active && <button type="button" className="btn" disabled={busy || (job.cancel_requested && job.status !== "needs_review")} onClick={stop}>
          {job.status === "needs_review" ? "확인 필요 작업 종료" : job.cancel_requested ? "중단 요청됨" : "중단 요청"}
        </button>}
      </div>
      {ids.length > limit && <p className="notice warn">한 묶음은 최대 {limit}개까지 신청할 수 있어요.</p>}
      {missingOptions > 0 && <p className="notice warn">고른 것 중 {missingOptions}개는 고를 옵션이 비어 있어요. 카드에 옵션을 적거나 체크를 풀어 주세요.</p>}
      {error && <p className="notice error" role="alert">{error}</p>}
      {job && <div aria-live="polite">
        <p><strong>{LABELS[job.status]}</strong> · {job.items.filter((i) => !["pending", "running"].includes(i.status)).length}/{job.items.length}개 처리</p>
        {job.message && <p className="notice warn">{job.message}</p>}
        <details><summary>상품별 진행·결과</summary><ul>{job.items.map((item) => <li key={item.trial_id}>
          <strong>#{item.trial_id} {item.title}</strong> — {LABELS[item.status] || item.status}<br />
          {item.option}{item.detail && <p>{item.detail}</p>}{item.evidence && <p>{item.evidence}</p>}
        </li>)}</ul></details>
      </div>}
      {!state?.connected && <p className="card-sub">PC 연결 방법은 저장소의 docs/tasks/trials-agent.md를 확인해 주세요. 휴대폰에서는 이 화면으로 연결된 PC에 신청을 맡길 수 있어요.</p>}
    </section>
  );
}
