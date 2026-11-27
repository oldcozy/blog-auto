"use client";

import { useEffect, useRef, useState } from "react";

import {
  isCheckActive,
  isPickActive,
  loginsApi,
  RESUMABLE_STATUSES,
  trialApi,
  type ServiceLoginView,
  type TrialAgentStatus,
  type TrialCheckState,
  type TrialExecution,
  type TrialLoginCheckState,
  type TrialPickState,
  type TrialSettings,
} from "@/lib/api";

import { LABELS, ResumeBox } from "./TrialAgentPanel";
import styles from "./Trials.module.css";

const EXEC_ACTIVE = ["queued", "starting", "running"];
const EXEC_LABEL: Record<string, string> = {
  queued: "신청: PC 전달 대기",
  starting: "신청: 시작 전 점검 중(Aside 로그인 확인)",
  running: "신청 진행 중",
};

/** 신청이 진행 중일 때 화면 곳곳(상태 줄·고르기 카드)에 보이는 안내. */
export const APPLY_BUSY_NOTE = "신청이 진행 중이에요 · 끝나면 다시 신청하거나 새로 고를 수 있어요";
/** 연결기에 넘어갔거나 기다리는 신청 작업 상태(이때는 새로 고르기도 막는다). */
export const EXEC_ACTIVE_STATUSES = EXEC_ACTIVE;

export type StripTarget = "pick" | "apply" | "check";

type Props = {
  /** 진행 중 작업이나 안내의 [보기]/[이어서]: 그 기능이 있는 탭으로 옮기고 그 카드로 스크롤한다. */
  onGo: (target: StripTarget) => void;
  /** 작업이 바뀌었을 때(목록을 다시 읽게). */
  onChanged?: () => void;
  /** 이어서 신청에 보여 줄 지금 설정. */
  settings?: TrialSettings | null;
  /** 내 계정에 Aside 프로필이 없어 신청할 수 없음. */
  blocked?: boolean;
  /** PC 실행기 연결 상태를 페이지 머리로 올린다. */
  onRunner?: (runner: { enabled: boolean; connected: boolean }) => void;
  /** 내 신청 작업이 바뀔 때(진행 중이면 화면이 신청·고르기 버튼과 체크 칸을 끈다). 새 폴링 없이 이 줄의 폴링을 같이 쓴다. */
  onExecution?: (job: TrialExecution | null) => void;
  /** 웹 실제 신청이 켜져 있는지(서버 TRIAL_WEB_APPLY). 꺼져 있으면 화면이 체크 칸·신청 막대를 숨긴다. */
  onWebApply?: (on: boolean) => void;
  /** 바뀌면 곧바로 한 번 다시 읽는다(신청 작업을 막 만들었을 때). */
  refreshKey?: number;
};

/**
 * 체험단 화면 맨 위 상태 줄: 진행 중인 작업(고르기·신청·결과 확인)과 무신사 로그인 풀림 안내.
 * 로그인 풀림은 서버의 service_logins만 본다(docs/tasks/login-state.md, 예전의 메시지 짐작은 없앰). 홈 빨간 줄과 같은 문구.
 * 어느 탭을 보고 있어도 보인다. 각 카드의 자세한 상태·버튼은 그 탭의 카드에 있다.
 */
export function TrialStatusStrip({ onGo, onChanged, settings, blocked = false, onRunner, onExecution, onWebApply, refreshKey = 0 }: Props) {
  const [agent, setAgent] = useState<TrialAgentStatus | null>(null);
  const [pick, setPick] = useState<TrialPickState | null>(null);
  const [check, setCheck] = useState<TrialCheckState | null>(null);
  const [login, setLogin] = useState<TrialLoginCheckState | null>(null);
  const [musinsa, setMusinsa] = useState<ServiceLoginView | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const refreshRef = useRef<() => void>(() => {});
  const changedRef = useRef(onChanged);
  changedRef.current = onChanged;
  const runnerRef = useRef(onRunner);
  runnerRef.current = onRunner;
  const executionRef = useRef(onExecution);
  executionRef.current = onExecution;
  const webApplyRef = useRef(onWebApply);
  webApplyRef.current = onWebApply;
  const lastSig = useRef("");

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      clearTimeout(timer);
      const [a, p, c, l, s] = await Promise.allSettled([
        trialApi.agentStatus(), trialApi.pickState(), trialApi.checkState(), trialApi.loginCheckState(), loginsApi.list(),
      ]);
      if (stopped) return;
      if (l.status === "fulfilled") setLogin(l.value);
      if (s.status === "fulfilled") setMusinsa(s.value.items.find((i) => i.service === "musinsa") ?? null);
      if (a.status === "fulfilled") {
        setAgent(a.value);
        executionRef.current?.(a.value.execution ?? null);
        // 예전 서버(칸 없음)는 웹 신청이 있던 때라 켜짐으로 본다
        webApplyRef.current?.(a.value.web_apply ?? true);
        runnerRef.current?.({ enabled: a.value.enabled, connected: a.value.connected });
      } else {
        runnerRef.current?.({ enabled: true, connected: false });
      }
      if (p.status === "fulfilled") setPick(p.value);
      if (c.status === "fulfilled") setCheck(c.value);
      // 작업이 바뀌면(끝남 등) 목록을 다시 읽는다. 그 작업 카드가 다른 탭이라 안 보일 때를 위해
      const sig = [
        a.status === "fulfilled" ? `${a.value.execution?.id}:${a.value.execution?.status}` : "",
        p.status === "fulfilled" ? `${p.value.pick?.id}:${p.value.pick?.status}` : "",
        c.status === "fulfilled" ? `${c.value.check?.id}:${c.value.check?.status}` : "",
        l.status === "fulfilled" ? `${l.value.state}:${l.value.check?.id}:${l.value.check?.status}` : "",
      ].join("|");
      if (lastSig.current && lastSig.current !== sig) changedRef.current?.();
      lastSig.current = sig;
      const busyNow =
        (a.status === "fulfilled" && EXEC_ACTIVE.includes(a.value.execution?.status ?? "")) ||
        (p.status === "fulfilled" && isPickActive(p.value.pick)) ||
        (c.status === "fulfilled" && isCheckActive(c.value.check)) ||
        (l.status === "fulfilled" && isCheckActive(l.value.check));
      timer = setTimeout(refresh, busyNow ? 5000 : 20000);
    }
    refreshRef.current = () => void refresh();
    void refresh();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, []);

  // 신청 작업을 막 만들었으면 다음 폴링(최대 20초)을 기다리지 않고 바로 다시 읽는다
  useEffect(() => {
    if (refreshKey) refreshRef.current();
  }, [refreshKey]);

  const job = agent?.execution ?? null;
  const pickJob = pick?.pick ?? null;
  const checkJob = check?.check ?? null;

  const running: { kind: StripTarget; text: string }[] = [];
  const doneCount = job ? job.items.filter((i) => !["pending", "running"].includes(i.status)).length : 0;
  if (job && EXEC_ACTIVE.includes(job.status)) {
    running.push({ kind: "apply", text: `${EXEC_LABEL[job.status] ?? "신청 진행 중"} · ${doneCount}/${job.items.length}개` });
  }
  // 멈춘 신청(확인 필요·중단·완료·점검 실패)에 남은 상품이 있으면 여기서 이어서 신청한다(예전 '에이전트가 신청' 카드)
  // 웹 신청이 꺼져 있으면(무신사 앱 전용) 이어서 신청은 보이지 않는다. 확인 필요 작업의 [작업 종료]·[중단]은 그대로
  const webApply = agent?.web_apply ?? true;
  const resumable = Boolean(
    webApply &&
    job &&
      RESUMABLE_STATUSES.includes(job.status) &&
      ((job.remaining ?? 0) > 0 || (job.retryable?.length ?? 0) > 0),
  );
  if (isPickActive(pickJob)) {
    running.push({ kind: "pick", text: pickJob!.status === "running" ? "AI가 후보를 고르는 중" : "고르기: PC 전달 대기" });
  }
  if (isCheckActive(checkJob)) {
    running.push({ kind: "check", text: checkJob!.status === "running" ? "선정 결과 확인 중" : "결과 확인: PC 전달 대기" });
  }

  // 로그인 풀림: service_logins가 lost일 때만. [다시 로그인했어요]는 Aside가 로그인만 확인하는 작업을 만든다
  const lost = (login?.state ?? musinsa?.state) === "lost";
  const loginChecking = isCheckActive(login?.check);
  const changedAt = login?.changed_at ? Date.parse(login.changed_at) : 0;
  const lastCheck = login?.check ?? null;
  // 풀린 뒤에 해 본 확인이 실패했으면 그 이유를 보여 준다
  const lastCheckFailed =
    lastCheck && lastCheck.status === "failed" && Date.parse(lastCheck.created_at) >= changedAt ? lastCheck.message : "";
  // 보안 확인 막힘(로그인 풀림이 아님): 자동 결과 확인·고르기를 쉰다. 같은 자리에 차분한 안내 띠와 [체크 통과했어요]
  const challenged = !lost && Boolean(login?.challenge_blocked);
  const challengeSince = login?.challenge_since ? Date.parse(login.challenge_since) : 0;
  const challengeCheckFailed =
    lastCheck && lastCheck.status === "failed" && Date.parse(lastCheck.created_at) >= challengeSince ? lastCheck.message : "";

  async function relogged() {
    setBusy(true);
    setError("");
    try {
      await trialApi.requestLoginCheck();
      refreshRef.current();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function stopJob() {
    if (!job) return;
    setBusy(true);
    setError("");
    try {
      const execution = await trialApi.cancelAgent(job.id);
      setAgent((current) => (current ? { ...current, execution } : current));
      onExecution?.(execution);
      onChanged?.();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function resumed(execution: TrialExecution) {
    setAgent((current) => (current ? { ...current, execution } : current));
    onExecution?.(execution);
    refreshRef.current();
    onChanged?.();
  }

  const needsReview = job?.status === "needs_review";
  if (!running.length && !lost && !challenged && !error && !resumable && !needsReview) return null;

  return (
    <div id="trial-strip" className={styles.strip} aria-live="polite">
      {lost && (
        <div className={`notice error ${styles.loginAlert}`} role="alert">
          <p>
            <strong>무신사 로그인이 풀렸어요.</strong> 멈춘 작업: {musinsa?.pauses ?? "체험단 자동 고르기·결과 확인·신청"}
          </p>
          <p>{musinsa?.how ?? "Aside에서 이 계정 프로필로 무신사에 다시 로그인해 주세요('로그인 상태 유지' 체크)."}</p>
          <p className="hint">로그인한 뒤 [다시 로그인했어요]를 누르면 Aside가 로그인만 확인하고(읽기만) 멈춘 작업을 이어 가요. 수동 고르기는 지금도 할 수 있어요.</p>
          {login?.detail && <p className="hint">확인한 내용: {login.detail}</p>}
          {lastCheckFailed && !loginChecking && <p className="hint">{lastCheckFailed}</p>}
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={busy || loginChecking} onClick={relogged}>
              {loginChecking ? "Aside가 로그인을 확인하는 중…" : busy ? "요청 중…" : "다시 로그인했어요"}
            </button>
          </div>
        </div>
      )}
      {challenged && (
        <div className={`notice ${styles.loginAlert}`}>
          <p>
            <strong>자동 결과 확인과 고르기를 쉬고 있어요.</strong> 무신사 보안 확인(사람인지 확인)에 막혔어요.
          </p>
          <p>무신사 당첨 알림을 받으면 카드에서 [선정됐어요]를 눌러 주세요.</p>
          <p className="hint">
            서버 노트북의 Aside 브라우저(이 계정 프로필)에서 무신사 체험단 내역을 열어 체크를 직접 누른 뒤 [체크 통과했어요]를 누르면 밀린 일을 한 번에 돌려요.
          </p>
          {challengeCheckFailed && !loginChecking && <p className="hint">{challengeCheckFailed}</p>}
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={busy || loginChecking} onClick={relogged}>
              {loginChecking ? "Aside가 확인하는 중…" : busy ? "요청 중…" : "체크 통과했어요"}
            </button>
          </div>
        </div>
      )}
      {error && <p className="notice error">{error}</p>}
      {running.map((r) =>
        r.kind === "apply" && job ? (
          <div key={r.kind} className={styles.stripRow}>
            <span className={styles.stripDot} aria-hidden />
            <span className={styles.stripText}>
              {r.text}
              {job.message && <span className={styles.stripSub}>{job.message}</span>}
              <span className={styles.stripSub}>{APPLY_BUSY_NOTE}</span>
            </span>
            <button type="button" className="btn small" disabled={busy || job.cancel_requested} onClick={stopJob}>
              {job.cancel_requested ? "중단 요청됨" : "중단"}
            </button>
          </div>
        ) : (
          <div key={r.kind} className={styles.stripRow}>
            <span className={styles.stripDot} aria-hidden />
            <span className={styles.stripText}>{r.text}</span>
            <button type="button" className="btn small" onClick={() => onGo(r.kind)}>
              보기
            </button>
          </div>
        ),
      )}
      {job && needsReview && (
        <div className={styles.stripRow}>
          <span className={styles.stripText}>
            <strong>{LABELS.needs_review}</strong> · {doneCount}/{job.items.length}개 처리
            {job.message && <span className={styles.stripSub}>{job.message}</span>}
            <span className={styles.stripSub}>
              {webApply
                ? "결과를 확인하고 [작업 종료]나 이어서 신청을 해야 새로 신청할 수 있어요."
                : "결과를 확인하고 [작업 종료]를 눌러 정리해 주세요. 신청은 무신사 앱에서 해요."}
            </span>
          </span>
          <button type="button" className="btn small" disabled={busy} onClick={stopJob}>
            작업 종료
          </button>
        </div>
      )}
      {job && resumable && (
        <ResumeBox
          key={job.id}
          job={job}
          settings={settings}
          connected={Boolean(agent?.connected)}
          blocked={blocked}
          onResumed={resumed}
        />
      )}
    </div>
  );
}
