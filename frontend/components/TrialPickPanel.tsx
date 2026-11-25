"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { isConflict, isPickActive, pickSummaryLine, trialApi, type TrialPickState, type TrialPickStatus } from "@/lib/api";
import { readJson, writeJson } from "@/lib/storage";

import { APPLY_BUSY_NOTE } from "./TrialStatusStrip";
import type { TrialRunner } from "./TrialTools";
import styles from "./Trials.module.css";

/** v2: 기본값을 150으로 바꾸면서(2026-11-17) 예전 저장값(대부분 30)은 무시한다. */
const MAX_COUNT_KEY = "blog-auto:trials-pick-max-v2";
const DEFAULT_MAX = 150;
/** 고르기 카드 펼침(브라우저에 기억). 기억이 없으면 고른 적이 없을 때만 펼친다. */
const OPEN_KEY = "blog-auto:trials-pick-open";

const LABELS: Record<TrialPickStatus, string> = {
  queued: "PC 전달 대기",
  running: "Aside가 목록을 훑는 중",
  done: "고르기 끝",
  failed: "고르지 못함",
  cancelled: "중단됨",
};

const shorten = (text: string, limit = 28) => {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length > limit ? `${line.slice(0, limit)}…` : line;
};

type Props = {
  /** 고르기가 끝나 후보가 바뀌었을 때 목록을 다시 읽는다. */
  onPicked: () => void;
  /** PC 실행기 연결 상태를 페이지 위 상태 줄로 올린다. */
  onRunner?: (runner: TrialRunner) => void;
  /** 내 계정에 Aside 프로필이 연결되지 않음: 고르기 버튼 대신 안내를 보인다. */
  noProfile?: ReactNode;
  /** 내 신청 작업이 진행 중: 끝날 때까지 새로 고르기를 막는다(서버도 409로 막는다). */
  applyBusy?: boolean;
};

/**
 * AI가 고르기(1단계): 취향 문구를 Aside에게 넘겨 무신사 체험단 목록에서 후보만 골라 오게 한다. 신청은 하지 않는다.
 * 고른 후보를 확인·제외한 뒤 무신사 앱에서 신청하고 카드의 [앱에서 신청함]을 누른다(웹 신청이 켜져 있으면 체크 → 하단 막대 [신청하기]).
 */
export function TrialPickPanel({ onPicked, onRunner, noProfile, applyBusy = false }: Props) {
  const [state, setState] = useState<TrialPickState | null>(null);
  const [prompt, setPrompt] = useState("");
  const [maxCount, setMaxCount] = useState(DEFAULT_MAX);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  /** 지우는 중인 최근 문구(같은 ✕를 두 번 누르지 않게). */
  const [removing, setRemoving] = useState<string[]>([]);
  const [openPref, setOpenPref] = useState<boolean | null>(null);
  const filled = useRef(false);
  const lastSeen = useRef("");
  const pickedRef = useRef(onPicked);
  pickedRef.current = onPicked;
  const runnerRef = useRef(onRunner);
  runnerRef.current = onRunner;

  useEffect(() => {
    const open = readJson<boolean>(OPEN_KEY);
    if (typeof open === "boolean") setOpenPref(open);
    const saved = readJson<number>(MAX_COUNT_KEY);
    if (typeof saved === "number" && saved >= 1 && saved <= DEFAULT_MAX) setMaxCount(saved);
  }, []);

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      let active = false;
      try {
        const next = await trialApi.pickState();
        if (stopped) return;
        setState(next);
        runnerRef.current?.({ enabled: next.enabled, connected: next.connected });
        active = isPickActive(next.pick);
        // 처음 열 때 직전 문구를 미리 채운다
        if (!filled.current) {
          filled.current = true;
          setPrompt((current) => current || next.recent_prompts[0] || "");
        }
        // 진행 중이던 작업이 끝나면 목록을 다시 읽는다
        const key = next.pick ? `${next.pick.id}:${next.pick.status}` : "";
        if (lastSeen.current && lastSeen.current !== key && next.pick && !isPickActive(next.pick)) pickedRef.current();
        lastSeen.current = key;
      } catch {
        if (!stopped) setState((current) => (current ? { ...current, connected: false } : null));
      } finally {
        if (!stopped) timer = setTimeout(refresh, active ? 3000 : 10000);
      }
    }
    void refresh();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, []);

  const pick = state?.pick ?? null;
  const active = isPickActive(pick);
  const limit = state?.max_count ?? DEFAULT_MAX;
  const text = prompt.trim();
  const validCount = Number.isInteger(maxCount) && maxCount >= 1 && maxCount <= limit;
  const canStart = !noProfile && !applyBusy && Boolean(state?.connected) && !active && !busy && text.length > 0 && text.length <= 2000 && validCount;
  const recent = (state?.recent_prompts ?? []).filter((p) => p.trim() && p.trim() !== text);

  async function start() {
    if (!canStart) return;
    setBusy(true);
    setError("");
    writeJson(MAX_COUNT_KEY, maxCount);
    try {
      const created = await trialApi.startPick({ prompt: text, max_count: maxCount });
      lastSeen.current = `${created.id}:${created.status}`;
      setState((current) =>
        current
          ? { ...current, pick: created, recent_prompts: [text, ...current.recent_prompts.filter((p) => p !== text)].slice(0, 8) }
          : current,
      );
    } catch (e) {
      setError(isConflict(e) ? "이미 고르는 중이에요. 끝나거나 중단한 뒤 다시 눌러 주세요." : (e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function removeRecent(item: string) {
    if (removing.includes(item)) return;
    setRemoving((current) => [...current, item]);
    setError("");
    try {
      const { recent_prompts } = await trialApi.deleteRecentPrompt(item);
      setState((current) => (current ? { ...current, recent_prompts } : current));
    } catch (e) {
      setError(`기록을 지우지 못했어요: ${(e as Error).message}`);
    } finally {
      setRemoving((current) => current.filter((p) => p !== item));
    }
  }

  async function stop() {
    if (!pick || busy) return;
    setBusy(true);
    setError("");
    try {
      const updated = await trialApi.cancelPick(pick.id);
      lastSeen.current = `${updated.id}:${updated.status}`;
      setState((current) => (current ? { ...current, pick: updated } : current));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const tone = pick?.status === "done" ? "ok" : pick?.status === "failed" ? "error" : "warn";
  // 접혀 있어도 진행 중 상태와 중단 버튼은 보인다
  const open = openPref ?? (state !== null && !state.pick);

  function toggleOpen() {
    setOpenPref(!open);
    writeJson(OPEN_KEY, !open);
  }

  return (
    <section id="trial-pick" className="card" aria-labelledby="trial-pick-title">
      <div className={styles.cardHead}>
        <h2 id="trial-pick-title">AI가 고르기</h2>
        <button type="button" className="btn small" aria-expanded={open} aria-controls="trial-pick-body" onClick={toggleOpen}>
          {open ? "접기" : "새로 고르기"}
        </button>
      </div>
      {!open && !active && (
        <p className={styles.cardLine}>
          {pick ? (
            <>
              지난 고르기 · {LABELS[pick.status]} · &ldquo;{shorten(pick.prompt, 24)}&rdquo;
              {pickSummaryLine(pick.result)
                ? ` · ${pickSummaryLine(pick.result)}`
                : typeof pick.result?.added === "number" && ` · 후보 ${pick.result.added}개 추가`}
            </>
          ) : (
            "취향 문구를 적으면 Aside가 후보만 골라 와요(신청하지 않음)."
          )}
        </p>
      )}
      {pick && active && (
        <div className={`notice ${tone}`} aria-live="polite">
          <p>
            <strong>{LABELS[pick.status]}</strong>
            {pick.trigger === "daily" && " · 매일 자동"} · &ldquo;{shorten(pick.prompt, 40)}&rdquo; · 최대 {pick.max_count}개
          </p>
          {pick.message && <p style={{ whiteSpace: "pre-line" }}>{pick.message}</p>}
          <p className="hint">몇 분 걸려요. 이 화면을 닫아도 PC에서 계속 골라요.</p>
          <div className="actions">
            <button type="button" className="btn grow" disabled={busy} onClick={stop}>
              중단
            </button>
          </div>
        </div>
      )}
      {open && (
      <div id="trial-pick-body">
      <p className="card-sub">
        신청은 하지 않고 <strong>후보만</strong> 골라 와요. 이미 신청했거나 후보에서 뺀 체험단은 다시 고르지 않아요.
      </p>
      <label htmlFor="trial-pick-prompt" style={{ marginTop: 0 }}>
        취향 문구
        <span className="hint">원하는 종류·스타일·색상·사이즈, 빼고 싶은 것을 자유롭게 적어요</span>
      </label>
      <textarea
        id="trial-pick-prompt"
        rows={3}
        maxLength={2000}
        value={prompt}
        disabled={busy || active}
        placeholder="예: 남자 상의·아우터 위주, 무채색 미니멀한 스타일. 사이즈는 M(없으면 L). 키즈·여성 전용·뷰티는 빼 주세요."
        onChange={(e) => setPrompt(e.target.value)}
      />
      {recent.length > 0 && (
        <div style={{ marginTop: 8 }}>
          <p className="hint" id="trial-recent-label" style={{ margin: 0 }}>
            최근 쓴 문구 · 문구를 누르면 불러오고, ✕는 기록에서 지워요
          </p>
          <ul className={styles.recentList} aria-labelledby="trial-recent-label">
            {recent.map((item) => (
              <li key={item} className={styles.recentRow}>
                <button
                  type="button"
                  className={styles.recentLoad}
                  title={item}
                  disabled={busy || active}
                  onClick={() => setPrompt(item)}
                >
                  {shorten(item, 60)}
                </button>
                <button
                  type="button"
                  className={styles.recentDel}
                  aria-label="이 문구 기록 지우기"
                  title="이 문구 기록 지우기"
                  disabled={removing.includes(item)}
                  onClick={() => void removeRecent(item)}
                >
                  ✕
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="actions" style={{ alignItems: "center" }}>
        <label style={{ margin: 0 }}>
          최대 후보 수{" "}
          <input
            type="number"
            min={1}
            max={limit}
            value={Number.isNaN(maxCount) ? "" : maxCount}
            disabled={busy || active}
            style={{ width: 80 }}
            onChange={(e) => setMaxCount(e.target.valueAsNumber)}
          />
        </label>
      </div>
      {noProfile && !active ? (
        <div className="notice warn" role="note">
          {noProfile}
        </div>
      ) : (
        <div className="actions">
          <button type="button" className="btn primary grow" disabled={!canStart} onClick={start}>
            {busy && !active ? "보내는 중…" : active ? "고르는 중이에요" : "Aside에게 고르게 하기"}
          </button>
        </div>
      )}
      {!noProfile && !active && applyBusy && <p className="hint">{APPLY_BUSY_NOTE}</p>}
      {!noProfile && !active && state && !state.connected && <p className="hint">PC 실행기가 연결되면 고를 수 있어요.</p>}
      {!validCount && <p className="notice warn">최대 후보 수는 1~{limit}개로 적어 주세요.</p>}
      {pick && !active && (
        <details className="fold" aria-live="polite">
          <summary>
            <span className={styles.foldTitle}>
              지난 고르기
              <span className="hint">
                {LABELS[pick.status]} · &ldquo;{shorten(pick.prompt, 20)}&rdquo;
              </span>
            </span>
          </summary>
          <p className="hint">
            &ldquo;{pick.prompt}&rdquo; · 최대 {pick.max_count}개
          </p>
          {pick.message && <p className={`notice ${tone}`} style={{ whiteSpace: "pre-line" }}>{pick.message}</p>}
        </details>
      )}
      </div>
      )}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
