"use client";

import { useState } from "react";

import { isCheckActive, isPickActive, RESUMABLE_STATUSES, trialApi, type TrialExecution, type TrialSettings } from "@/lib/api";

import { applyLabel, LABELS, ResumeBox } from "./TrialAgentPanel";
import { EXEC_ACTIVE_STATUSES as EXEC_ACTIVE, type TrialJobs } from "./TrialJobs";
import styles from "./Trials.module.css";

/** 신청이 진행 중일 때 화면 곳곳(상태 줄·고르기 카드)에 보이는 안내. */
export const APPLY_BUSY_NOTE = "신청이 진행 중이에요 · 끝나면 다시 신청하거나 새로 고를 수 있어요";

export type StripTarget = "pick" | "apply" | "check";

/** 체험단 잠시 멈춤 동안 대기 작업 문구(서버가 연결기에 내주지 않고 그대로 둔다. 풀면 이어 감). */
const PAUSED_WAIT = "멈춤 동안 대기";

/**
 * 체험단 잠시 멈춤 안내(서버 TRIALS_PAUSED, 2026-12-03 사용자 결정). 체험단 화면 맨 위, 보안 확인 막힘 띠와 같은 모양.
 * 멈춘 동안 무신사에 닿는 버튼(고르기·결과 확인·[다시 로그인했어요]·[체크 통과했어요]·신청)은 보이지 않는다.
 */
export function TrialPauseNotice() {
  return (
    <div className={`notice ${styles.loginAlert}`} role="note">
      <p>
        <strong>체험단은 잠시 멈췄어요.</strong> 무신사 보안 확인이 강해져 고르기, 결과 확인, 로그인 확인을 모두 쉬어요.
      </p>
      <p>무신사 당첨 알림을 받으면 카드에서 [선정됐어요]를 눌러 기록해 주세요. 당첨 관리와 후기 마감은 그대로예요.</p>
    </div>
  );
}

type Props = {
  /** 작업 상태(페이지의 useTrialJobs가 한 번 읽어 나눠 준다. 목록 다시 읽기도 그쪽이 작업이 바뀔 때 한 번 한다). */
  jobs: TrialJobs;
  /** 진행 중 작업이나 안내의 [보기]/[이어서]: 그 기능이 있는 탭으로 옮기고 그 카드로 스크롤한다. */
  onGo: (target: StripTarget) => void;
  /** 이어서 신청에 보여 줄 지금 설정. */
  settings?: TrialSettings | null;
  /** 내 계정에 Aside 프로필이 없어 신청할 수 없음. */
  blocked?: boolean;
};

/**
 * 체험단 화면 맨 위 상태 줄: 진행 중인 작업(고르기·신청·결과 확인)과 무신사 로그인 풀림 안내.
 * 로그인 풀림은 서버의 service_logins만 본다(docs/tasks/login-state.md, 예전의 메시지 짐작은 없앰). 홈 빨간 줄과 같은 문구.
 * 어느 탭을 보고 있어도 보인다. 각 카드의 자세한 상태·버튼은 그 탭의 카드에 있다.
 */
export function TrialStatusStrip({ jobs, onGo, settings, blocked = false }: Props) {
  const { agent, pick, check, login, musinsa, paused } = jobs;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const job = agent?.execution ?? null;
  const pickJob = pick?.pick ?? null;
  const checkJob = check?.check ?? null;

  const running: { kind: StripTarget; text: string }[] = [];
  const doneCount = job ? job.items.filter((i) => !["pending", "running"].includes(i.status)).length : 0;
  // 멈춤 동안 대기(queued)는 [보기]·[중단] 없이 한 줄로만 보인다
  const waiting: string[] = [];
  if (job && EXEC_ACTIVE.includes(job.status)) {
    if (paused && job.status === "queued") waiting.push(`신청: ${PAUSED_WAIT} · ${job.items.length}개`);
    else running.push({ kind: "apply", text: `${applyLabel(job.status)} · ${doneCount}/${job.items.length}개` });
  }
  // 멈춘 신청(확인 필요·중단·완료·점검 실패)에 남은 상품이 있으면 여기서 이어서 신청한다(예전 '에이전트가 신청' 카드)
  // 웹 신청이 꺼져 있으면(무신사 앱 전용) 이어서 신청은 보이지 않는다. 확인 필요 작업의 [작업 종료]·[중단]은 그대로
  const webApply = agent?.web_apply ?? true;
  const resumable = Boolean(
    webApply &&
    !paused &&
    job &&
      RESUMABLE_STATUSES.includes(job.status) &&
      ((job.remaining ?? 0) > 0 || (job.retryable?.length ?? 0) > 0),
  );
  if (paused && pickJob?.status === "queued") waiting.push(`고르기: ${PAUSED_WAIT}`);
  else if (isPickActive(pickJob)) {
    running.push({ kind: "pick", text: pickJob!.status === "running" ? "AI가 후보를 고르는 중" : "고르기: PC 전달 대기" });
  }
  if (paused && checkJob?.status === "queued") waiting.push(`결과 확인: ${PAUSED_WAIT}`);
  else if (isCheckActive(checkJob)) {
    running.push({ kind: "check", text: checkJob!.status === "running" ? "선정 결과 확인 중" : "결과 확인: PC 전달 대기" });
  }

  // 로그인 풀림: service_logins가 lost일 때만. [다시 로그인했어요]는 Aside가 로그인만 확인하는 작업을 만든다
  // 멈춤 동안은 로그인 풀림·보안 확인 띠와 그 버튼을 감춘다(로그인 확인도 무신사 작업이라 쉰다)
  const lost = !paused && (login?.state ?? musinsa?.state) === "lost";
  const loginChecking = isCheckActive(login?.check);
  const loginWaiting = paused && login?.check?.status === "queued";
  const changedAt = login?.changed_at ? Date.parse(login.changed_at) : 0;
  const lastCheck = login?.check ?? null;
  // 풀린 뒤에 해 본 확인이 실패했으면 그 이유를 보여 준다
  const lastCheckFailed =
    lastCheck && lastCheck.status === "failed" && Date.parse(lastCheck.created_at) >= changedAt ? lastCheck.message : "";
  // 보안 확인 막힘(로그인 풀림이 아님): 자동 결과 확인·고르기를 쉰다. 같은 자리에 차분한 안내 띠와 [체크 통과했어요]
  const challenged = !paused && !lost && Boolean(login?.challenge_blocked);
  const challengeSince = login?.challenge_since ? Date.parse(login.challenge_since) : 0;
  const challengeCheckFailed =
    lastCheck && lastCheck.status === "failed" && Date.parse(lastCheck.created_at) >= challengeSince ? lastCheck.message : "";

  async function relogged() {
    setBusy(true);
    setError("");
    try {
      await trialApi.requestLoginCheck();
      jobs.refresh();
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
      jobs.setExecution(await trialApi.cancelAgent(job.id));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function resumed(execution: TrialExecution) {
    jobs.setExecution(execution);
  }

  const needsReview = job?.status === "needs_review";
  if (!paused && !running.length && !lost && !challenged && !error && !resumable && !needsReview) return null;

  return (
    <div id="trial-strip" className={styles.strip} aria-live="polite">
      {paused && <TrialPauseNotice />}
      {loginWaiting && (
        <div className={styles.stripRow}>
          <span className={styles.stripText}>로그인 확인: {PAUSED_WAIT}</span>
        </div>
      )}
      {waiting.map((text) => (
        <div key={text} className={styles.stripRow}>
          <span className={styles.stripText}>{text}</span>
        </div>
      ))}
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
