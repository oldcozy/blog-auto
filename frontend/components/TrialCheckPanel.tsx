"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { isCheckActive, isNotFound, trialApi, type TrialCheck, type TrialCheckMode, type TrialCheckState } from "@/lib/api";
import { NO_ASIDE_PROFILE } from "@/lib/session";

import styles from "./Trials.module.css";

const STATUS_TEXT: Record<TrialCheck["status"], string> = {
  queued: "기다리는 중(PC 연결기가 받으면 시작해요)",
  running: "응모 내역 읽는 중",
  done: "확인 끝",
  failed: "확인 실패",
  cancelled: "그만둠",
};

const timeLabel = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";

/** "당첨 N · 미당첨 M · 못 맞춘 줄 K". 서버가 나눠 주지 않으면 읽은 줄·바꾼 수로. */
function summary(check: TrialCheck): string {
  if (check.selected !== undefined || check.not_selected !== undefined || check.unmatched !== undefined) {
    return `당첨 ${check.selected ?? 0} · 미당첨 ${check.not_selected ?? 0} · 못 맞춘 줄 ${check.unmatched ?? 0}`;
  }
  return `응모 내역 ${check.found}줄 읽음 · 결과 반영 ${check.updated}개`;
}

type Props = {
  /** 내 계정에 Aside 프로필이 없을 때 보일 안내(페이지와 같은 문구). */
  noProfile: ReactNode;
  /** 신청 설정의 하루 한 번 자동 확인(예전 서버면 undefined). */
  autoCheck: boolean | undefined;
  /** 확인이 끝나 목록을 다시 받아야 할 때. */
  onChanged: () => void;
  /** 신청 카드 안 한 줄(버튼만, 자세한 숫자·자동 확인 안내는 접힌 '자세히'). */
  compact?: boolean;
};

const TAB_NAMES = ["전체", "신청", "당첨", "종료"] as const;

/**
 * "무신사 134/앱 134 일치". 전체가 같아도 탭별(신청·당첨·종료) 숫자가 다르면 그 탭을 붙여 "다름"
 * (예: "무신사 206/앱 206 · 신청 133/135 · 종료 73/71 다름"). 숫자가 없으면 "".
 */
function countLine(check: TrialCheck): string {
  const musinsa = check.result?.musinsa_counts ?? {};
  const app = check.result?.app_counts ?? {};
  const total = musinsa["전체"];
  const appTotal = app["전체"];
  if (typeof total !== "number" || typeof appTotal !== "number") return "";
  const diffs = TAB_NAMES.slice(1)
    .filter((name) => typeof musinsa[name] === "number" && musinsa[name] !== (app[name] ?? 0))
    .map((name) => ` · ${name} ${musinsa[name]}/${app[name] ?? 0}`);
  const same = total === appTotal && diffs.length === 0;
  return `무신사 ${total}/앱 ${appTotal}${diffs.join("")} ${same ? "일치" : "다름"}`;
}

/**
 * 개수가 다를 때 고칠 방법: 먼저 [차이만 맞추기](sync, 다른 탭만 차이만큼 읽음), 그걸 하고도 다르면 [전체 다시 맞추기](full).
 */
function fixMode(check: TrialCheck): "sync" | "full" {
  return check.result?.mode === "sync" ? "full" : "sync";
}

const FIX_LABEL: Record<"sync" | "full", string> = { sync: "차이만 맞추기", full: "전체 다시 맞추기" };

/** 개수가 다를 때 안내: 못 찾은 대상·무신사에서 못 본 앱 카드 번호와 고칠 버튼 안내. */
function mismatchNote(check: TrialCheck): string {
  const missing = check.result?.missing_ids ?? [];
  const ids = missing.length
    ? ` 이번에 못 찾은 신청 ${missing.length}개(${missing.slice(0, 10).map((id) => `#${id}`).join(", ")}${missing.length > 10 ? " 등" : ""})는 다음 확인에서 다시 찾아요.`
    : "";
  const notSeen = check.result?.not_seen ?? [];
  const extra = notSeen.length
    ? ` 무신사에서 못 본 앱 카드 ${notSeen.length}장(${notSeen.slice(0, 10).map((row) => `#${row.id}`).join(", ")}${notSeen.length > 10 ? " 등" : ""})은 자동으로 바꾸지 않았어요.`
    : "";
  return fixMode(check) === "sync"
    ? `무신사와 앱의 개수가 달라요.${ids}${extra} [차이만 맞추기]로 개수가 다른 탭만 차이만큼 읽어 맞춰요.`
    : `차이만 맞추기로도 개수가 달라요.${ids}${extra} [전체 다시 맞추기]로 맞출 수 있어요(세 탭을 끝까지 읽어 오래 걸려요).`;
}

/** 체험단 기록이 하나도 없는 계정(서버 이전 직후, 앱 밖에서만 신청)의 처음 가져오기 안내. */
export const FIRST_IMPORT_NOTE = "서버를 옮겼거나 앱 밖에서 신청한 내역을 가져와요. 세 탭을 끝까지 읽어 오래 걸려요.";

/** 기록이 0건이면 결과 확인(incremental)은 할 것이 없으니 [무신사 신청 내역 가져오기](full)를 보인다. */
export function needsFirstImport(state: TrialCheckState | null): boolean {
  return state?.trial_count === 0;
}

/**
 * 신청함 위 결과 확인: Aside가 내 무신사 체험단 응모 내역을 읽기만 해서 당첨/미당첨을 반영한다.
 * 진행 중이면 4초, 아니면 30초마다 상태를 본다. 예전 서버(404)면 아무것도 보이지 않는다.
 */
export function TrialCheckPanel({ noProfile, autoCheck, onChanged, compact = false }: Props) {
  const [state, setState] = useState<TrialCheckState | null>(null);
  const [unsupported, setUnsupported] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const changedRef = useRef(onChanged);
  changedRef.current = onChanged;
  const lastVersion = useRef("");
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const refreshRef = useRef<() => void>(() => {});

  useEffect(() => {
    let stopped = false;
    async function refresh() {
      if (timerRef.current) clearTimeout(timerRef.current);
      let active = false;
      try {
        const next = await trialApi.checkState();
        if (stopped) return;
        setState(next);
        active = isCheckActive(next.check);
        const check = next.check;
        const version = check ? `${check.id}:${check.status}` : "";
        // 진행 중이던 확인이 끝나면 목록을 다시 받는다(처음 열었을 때는 부르지 않는다)
        if (lastVersion.current && lastVersion.current !== version && check && !isCheckActive(check)) changedRef.current();
        lastVersion.current = version;
      } catch (e) {
        if (stopped) return;
        if (isNotFound(e)) {
          setUnsupported(true);
          return;
        }
      }
      if (!stopped) timerRef.current = setTimeout(refresh, active ? 4000 : 30000);
    }
    refreshRef.current = () => void refresh();
    void refresh();
    return () => {
      stopped = true;
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  if (unsupported) return null;

  const check = state?.check ?? null;
  const active = isCheckActive(check);
  const profileMissing = Boolean(noProfile) || state?.has_aside_profile === false;
  const firstImport = needsFirstImport(state);
  const importButton = (
    <button type="button" className="btn small primary" disabled={busy || !state} onClick={() => void start("full")}>
      {busy ? "요청 중…" : "무신사 신청 내역 가져오기"}
    </button>
  );

  async function start(mode: TrialCheckMode = "incremental") {
    setBusy(true);
    setError("");
    try {
      const created = await trialApi.startCheck(mode);
      setState((current) => (current ? { ...current, check: created } : current));
      lastVersion.current = `${created.id}:${created.status}`;
      refreshRef.current();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    if (!check) return;
    setBusy(true);
    setError("");
    try {
      const cancelled = await trialApi.cancelCheck(check.id);
      setState((current) => (current ? { ...current, check: cancelled } : current));
      refreshRef.current();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const finishedAt = check ? timeLabel(check.finished_at ?? check.started_at ?? check.created_at) : "";

  if (compact) {
    const counts = check && check.status === "done" ? countLine(check) : "";
    const mismatch = counts.endsWith("다름");
    const last = check
      ? `마지막 ${finishedAt}${check.trigger === "daily" ? "(자동)" : ""}${
          check.status === "done" ? (counts ? ` (${counts})` : "") : ` · ${STATUS_TEXT[check.status]}`
        }`
      : "아직 확인한 적 없음";
    return (
      <div id="trial-check" className={styles.checkRow} aria-live="polite">
        <div className={styles.checkRowMain}>
          <p>
            <strong>선정 결과 확인</strong>
            <span className="hint"> · {active ? (check?.status === "running" ? "읽는 중…" : "PC 전달 대기…") : last}</span>
          </p>
          {!profileMissing &&
            (active ? (
              <button type="button" className="btn small" disabled={busy} onClick={cancel}>
                그만두기
              </button>
            ) : firstImport ? (
              importButton
            ) : (
              <span className={styles.checkRowButtons}>
                {mismatch && check && (
                  // 무신사/앱 개수가 다를 때만: 먼저 차이만 맞추기, 그걸 하고도 다르면 전체 다시 맞추기(오래 걸림)
                  <button type="button" className="btn small" disabled={busy || !state} onClick={() => void start(fixMode(check))}>
                    {FIX_LABEL[fixMode(check)]}
                  </button>
                )}
                <button type="button" className="btn small" disabled={busy || !state} onClick={() => void start()}>
                  {busy ? "요청 중…" : "결과 확인"}
                </button>
              </span>
            ))}
        </div>
        {check?.status === "failed" && check.message && (
          <p className={`${styles.checkRowNote} warn-text`}>{check.message}</p>
        )}
        {mismatch && !active && !profileMissing && check && !firstImport && <p className={styles.checkRowNote}>{mismatchNote(check)}</p>}
        {firstImport && !active && !profileMissing && <p className={styles.checkRowNote}>{FIRST_IMPORT_NOTE}</p>}
        {error && <p className={`${styles.checkRowNote} warn-text`}>{error}</p>}
      </div>
    );
  }

  return (
    <section id="trial-check" className={styles.checkBox} aria-label="선정 결과 확인" aria-live="polite">
      <div className={styles.checkHead}>
        <p>
          <strong>선정 결과 확인</strong>
          <br />
          <span className="hint">Aside가 내 무신사 체험단 응모 내역을 읽기만 해서 당첨·미당첨을 표시해요. 아무 버튼도 누르지 않아요.</span>
        </p>
        {!profileMissing &&
          (active ? (
            <button type="button" className="btn small" disabled={busy} onClick={cancel}>
              그만두기
            </button>
          ) : firstImport ? (
            importButton
          ) : (
            <button type="button" className="btn small primary" disabled={busy || !state} onClick={() => void start()}>
              {busy ? "요청 중…" : "결과 확인"}
            </button>
          ))}
      </div>

      {profileMissing ? (
        <div className="notice warn" role="note" style={{ margin: "8px 0 0" }}>
          {noProfile ?? <p style={{ margin: 0 }}>{NO_ASIDE_PROFILE}</p>}
        </div>
      ) : (
        <div className={styles.checkLines}>
          {check && active && (
            <p>
              <strong>{STATUS_TEXT[check.status]}</strong>
              {check.trigger === "daily" && " · 하루 한 번 자동"}
            </p>
          )}
          {check && !active && (
            <p>
              마지막 확인 {finishedAt}
              {check.trigger === "daily" ? "(자동)" : ""} · {check.status === "done" ? summary(check) : STATUS_TEXT[check.status]}
            </p>
          )}
          {firstImport && !active && <p>{FIRST_IMPORT_NOTE}</p>}
          {!check && !firstImport && <p>아직 확인한 적이 없어요.</p>}
          {check?.message && (
            <p className={check.status === "failed" ? "warn-text" : undefined}>{check.message}</p>
          )}
          {check && !active && check.status === "done" && countLine(check).endsWith("다름") && (
            <p>
              {mismatchNote(check)}{" "}
              <button type="button" className="btn small" disabled={busy || !state} onClick={() => void start(fixMode(check))}>
                {FIX_LABEL[fixMode(check)]}
              </button>
            </p>
          )}
          {autoCheck === false ? (
            <p>하루 한 번 자동 확인이 꺼져 있어요. 체험단 설정에서 켤 수 있어요.</p>
          ) : (
            state?.next_daily_at && <p>다음 자동 확인 {timeLabel(state.next_daily_at)}</p>
          )}
          {state?.connected === false && <p>PC 연결기가 꺼져 있어요. 켜지면 확인을 시작해요.</p>}
        </div>
      )}
      {error && (
        <p className="notice error" style={{ margin: "8px 0 0" }}>
          {error}
        </p>
      )}
    </section>
  );
}
