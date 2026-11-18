"use client";

import { useEffect, useRef, useState } from "react";

import {
  isCheckActive,
  isPickActive,
  RESUMABLE_STATUSES,
  trialApi,
  type TrialAgentStatus,
  type TrialCheckState,
  type TrialExecution,
  type TrialPickState,
  type TrialSettings,
} from "@/lib/api";
import { readJson, writeJson } from "@/lib/storage";

import { LABELS, ResumeBox } from "./TrialAgentPanel";
import styles from "./Trials.module.css";

/** 닫은 로그인 안내(같은 일로는 다시 띄우지 않는다). */
const DISMISSED_KEY = "blog-auto:trials-login-dismissed";

/** 로그인이 풀려 멈춘 것으로 보이는 메시지. 연결기가 남기는 문구: "로그인·인증 확인 필요" 등. */
const LOGIN_RE = /로그인|본인\s*인증/;
/** 신청의 시작 전 점검은 Aside가 '로그인 안 됨'으로 답했을 때만 이 문구다(시간 초과·크레딧 부족은 아님, 서버 routes.py와 같게). */
const PREFLIGHT_LOGIN_LOST = "무신사 로그인 풀림";

const EXEC_ACTIVE = ["queued", "starting", "running"];
const EXEC_LABEL: Record<string, string> = {
  queued: "신청: PC 전달 대기",
  starting: "신청: 시작 전 점검 중(Aside 로그인 확인)",
  running: "신청 진행 중",
};

export type StripTarget = "pick" | "apply" | "check";

type Issue = { key: string; kind: StripTarget; at: number; text: string };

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
};

const time = (iso: string | null | undefined) => (iso ? Date.parse(iso) || 0 : 0);

/**
 * 체험단 화면 맨 위 상태 줄: 진행 중인 작업(고르기·신청·결과 확인)과 'Aside 무신사 로그인 풀림' 안내.
 * 어느 탭을 보고 있어도 보인다. 각 카드의 자세한 상태·버튼은 그 탭의 카드에 있다.
 */
export function TrialStatusStrip({ onGo, onChanged, settings, blocked = false, onRunner }: Props) {
  const [agent, setAgent] = useState<TrialAgentStatus | null>(null);
  const [pick, setPick] = useState<TrialPickState | null>(null);
  const [check, setCheck] = useState<TrialCheckState | null>(null);
  const [dismissed, setDismissed] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const refreshRef = useRef<() => void>(() => {});
  const changedRef = useRef(onChanged);
  changedRef.current = onChanged;
  const runnerRef = useRef(onRunner);
  runnerRef.current = onRunner;
  const lastSig = useRef("");

  useEffect(() => {
    setDismissed(readJson<string>(DISMISSED_KEY) ?? "");
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      clearTimeout(timer);
      const [a, p, c] = await Promise.allSettled([trialApi.agentStatus(), trialApi.pickState(), trialApi.checkState()]);
      if (stopped) return;
      if (a.status === "fulfilled") {
        setAgent(a.value);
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
      ].join("|");
      if (lastSig.current && lastSig.current !== sig) changedRef.current?.();
      lastSig.current = sig;
      const busyNow =
        (a.status === "fulfilled" && EXEC_ACTIVE.includes(a.value.execution?.status ?? "")) ||
        (p.status === "fulfilled" && isPickActive(p.value.pick)) ||
        (c.status === "fulfilled" && isCheckActive(c.value.check));
      timer = setTimeout(refresh, busyNow ? 5000 : 20000);
    }
    refreshRef.current = () => void refresh();
    void refresh();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, []);

  const job = agent?.execution ?? null;
  const pickJob = pick?.pick ?? null;
  const checkJob = check?.check ?? null;

  const running: { kind: StripTarget; text: string }[] = [];
  const doneCount = job ? job.items.filter((i) => !["pending", "running"].includes(i.status)).length : 0;
  if (job && EXEC_ACTIVE.includes(job.status)) {
    running.push({ kind: "apply", text: `${EXEC_LABEL[job.status] ?? "신청 진행 중"} · ${doneCount}/${job.items.length}개` });
  }
  // 멈춘 신청(확인 필요·중단·완료·점검 실패)에 남은 상품이 있으면 여기서 이어서 신청한다(예전 '에이전트가 신청' 카드)
  const resumable = Boolean(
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

  // 로그인 풀림: 진행 중인 작업이 없을 때, 끝난 작업 중 가장 최근 것이 로그인 문제로 멈췄으면 안내한다
  // (그 뒤에 다른 작업이 잘 끝났으면 로그인이 돌아온 것이다)
  let issue: Issue | null = null;
  if (!running.length) {
    const finished: (Issue & { login: boolean })[] = [];
    if (job && !EXEC_ACTIVE.includes(job.status)) {
      finished.push({
        key: `exec:${job.id}:${job.updated_at}`, kind: "apply", at: time(job.updated_at),
        login: (job.status === "preflight_failed" && job.message.includes(PREFLIGHT_LOGIN_LOST))
          || (job.status === "needs_review" && LOGIN_RE.test(job.message)),
        text: "신청",
      });
    }
    if (pickJob && !isPickActive(pickJob)) {
      finished.push({
        key: `pick:${pickJob.id}:${pickJob.updated_at}`, kind: "pick", at: time(pickJob.updated_at),
        login: (pickJob.status === "failed" || pickJob.status === "done") && LOGIN_RE.test(pickJob.message) && !pickJob.result?.added,
        text: "AI 고르기",
      });
    }
    if (checkJob && !isCheckActive(checkJob)) {
      finished.push({
        key: `check:${checkJob.id}:${checkJob.finished_at ?? checkJob.created_at}`, kind: "check",
        at: time(checkJob.finished_at ?? checkJob.started_at ?? checkJob.created_at),
        login: checkJob.status === "failed" && LOGIN_RE.test(checkJob.message),
        text: "결과 확인",
      });
    }
    const latest = finished.sort((x, y) => y.at - x.at)[0];
    // 사흘 넘은 일은 안내하지 않는다
    if (latest?.login && Date.now() - latest.at < 3 * 86400_000 && latest.key !== dismissed) issue = latest;
  }

  function dismiss() {
    if (!issue) return;
    setDismissed(issue.key);
    writeJson(DISMISSED_KEY, issue.key);
  }

  async function retry() {
    if (!issue) return;
    if (issue.kind !== "check") {
      onGo(issue.kind);
      return;
    }
    setBusy(true);
    setError("");
    try {
      await trialApi.startCheck();
      refreshRef.current();
      onChanged?.();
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
      onChanged?.();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function resumed(execution: TrialExecution) {
    setAgent((current) => (current ? { ...current, execution } : current));
    refreshRef.current();
    onChanged?.();
  }

  const needsReview = job?.status === "needs_review";
  if (!running.length && !issue && !error && !resumable && !needsReview) return null;

  return (
    <div id="trial-strip" className={styles.strip} aria-live="polite">
      {issue && (
        <div className={`notice error ${styles.loginAlert}`} role="alert">
          <p>
            <strong>Aside 브라우저에서 무신사 로그인이 풀렸어요.</strong> ({issue.text}이 로그인 화면에서 멈춤)
          </p>
          <p>Aside 브라우저에서 무신사에 다시 로그인한 뒤(&apos;자동 로그인&apos; 체크) 다시 시도해 주세요.</p>
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={busy} onClick={retry}>
              {busy ? "요청 중…" : issue.kind === "check" ? "결과 확인 다시 시도" : issue.kind === "apply" ? "아래에서 이어서 신청" : "고르기로 가기"}
            </button>
            <button type="button" className="btn" onClick={dismiss}>
              닫기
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
