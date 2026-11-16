"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { TrialCard } from "@/components/TrialCard";
import { TrialSequencePanel } from "@/components/TrialSequencePanel";
import { TrialAgentPanel } from "@/components/TrialAgentPanel";
import { TrialTools, type ToolPanel } from "@/components/TrialTools";
import styles from "@/components/Trials.module.css";
import {
  isNotFound,
  TRIAL_APPLICABLE,
  TRIAL_IMPORT_LIMIT,
  trialApi,
  type Trial,
  type TrialSettings,
  type TrialStatus,
} from "@/lib/api";
import { readJson, writeJson } from "@/lib/storage";
import {
  clearSequence,
  effectiveVerdict,
  openProductTab,
  readSequence,
  TRIALS_TAB_KEY,
  writeSequence,
  type SequenceState,
} from "@/lib/trialSequence";

type TabId = "recommend" | "check" | "applied" | "after" | "exclude";

const BEFORE_APPLY: TrialStatus[] = ["new", "planned"];
const AFTER: TrialStatus[] = ["selected", "not_selected", "received", "posted"];

/** 어느 탭에 보일지. 신청 전(new, planned)은 분류로 나누고, 관심 없음(skipped)은 제외와 함께 둔다. */
function tabOf(trial: Trial): TabId {
  if (trial.status === "skipped") return "exclude";
  if (BEFORE_APPLY.includes(trial.status)) {
    const verdict = effectiveVerdict(trial);
    return verdict === "recommend" ? "recommend" : verdict === "check" ? "check" : "exclude";
  }
  return AFTER.includes(trial.status) ? "after" : "applied";
}

const TABS: { id: Exclude<TabId, "exclude">; label: string; empty: string }[] = [
  {
    id: "recommend",
    label: "추천",
    empty: "추천할 체험단이 없어요. '목록 가져오기'로 무신사 체험단을 가져오거나 규칙 설정을 확인해 보세요.",
  },
  { id: "check", label: "확인 필요", empty: "확인할 체험단이 없어요." },
  { id: "applied", label: "신청함", empty: "아직 신청한 체험단이 없어요." },
  {
    id: "after",
    label: "선정 이후",
    empty: "선정 결과가 나온 체험단이 없어요. 신청함 탭에서 선정/미선정을 표시하면 여기로 와요.",
  },
];
const EXCLUDE_EMPTY = "제외된 체험단이 없어요.";

export default function TrialsPage() {
  const [trials, setTrials] = useState<Trial[] | null>(null);
  const [settings, setSettings] = useState<TrialSettings | null>(null);
  const [error, setError] = useState("");
  const [unsupported, setUnsupported] = useState(false);
  const [tab, setTab] = useState<TabId>("recommend");
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [panel, setPanel] = useState<ToolPanel>("");
  const [bulkBusy, setBulkBusy] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [skipped, setSkipped] = useState<{ trial: Trial; previous: TrialStatus } | null>(null);
  // undefined: 아직 저장소에서 읽지 않음(이때는 저장소를 건드리지 않는다)
  const [sequence, setSequence] = useState<SequenceState | null | undefined>(undefined);
  const [sequenceOpen, setSequenceOpen] = useState(false);
  const pendingSaves = useRef(new Set<Promise<unknown>>());
  const moreRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      // 기본 목록에는 관심 없음(skipped)이 빠져 있어서 따로 받아 제외 보기에 함께 둔다
      const [main, skippedList] = await Promise.all([
        trialApi.listTrials(),
        trialApi.listTrials(["skipped"]).catch(() => [] as Trial[]),
      ]);
      const ids = new Set(main.map((t) => t.id));
      setTrials([...main, ...skippedList.filter((t) => !ids.has(t.id))]);
      setError("");
    } catch (e) {
      if (isNotFound(e)) {
        setUnsupported(true);
        setTrials([]);
        return;
      }
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    const savedTab = readJson<TabId>(TRIALS_TAB_KEY);
    if (savedTab && (savedTab === "exclude" || TABS.some((t) => t.id === savedTab))) setTab(savedTab);
    const savedSequence = readSequence();
    const finished =
      savedSequence &&
      savedSequence.index >= savedSequence.ids.length &&
      Object.values(savedSequence.results).every((r) => r.saved);
    setSequence(finished ? null : savedSequence);
    if (savedSequence && !finished) setSequenceOpen(true);
    load();
    trialApi.getTrialSettings().then(setSettings, () => setSettings(null));
  }, [load]);

  // 차례로 신청 진행을 저장한다(새로 고침해도 이어서)
  useEffect(() => {
    if (sequence === undefined) return;
    if (sequence) writeSequence(sequence);
    else clearSequence();
  }, [sequence]);

  // 목록이 바뀌면 더는 신청할 수 없는 항목의 체크를 푼다
  useEffect(() => {
    if (!trials) return;
    setSelected((current) => {
      const allowed = new Set(trials.filter((t) => TRIAL_APPLICABLE.includes(t.status)).map((t) => t.id));
      const next = new Set([...current].filter((id) => allowed.has(id)));
      return next.size === current.size ? current : next;
    });
  }, [trials]);

  useEffect(() => {
    if (!moreOpen) return;
    const close = (event: Event) => {
      if (moreRef.current && !moreRef.current.contains(event.target as Node)) setMoreOpen(false);
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [moreOpen]);

  function choose(id: TabId) {
    setTab(id);
    writeJson(TRIALS_TAB_KEY, id);
  }

  const replace = useCallback((updated: Trial[]) => {
    const byId = new Map(updated.map((t) => [t.id, t]));
    setTrials((current) => (current ?? []).map((t) => byId.get(t.id) ?? t));
  }, []);

  const updateSequence = useCallback((update: (current: SequenceState) => SequenceState | null) => {
    setSequence((current) => {
      if (!current) return current;
      const next = update(current);
      if (!next) setSequenceOpen(false);
      return next;
    });
  }, []);

  const hideSequence = useCallback(() => {
    setSequenceOpen(false);
    // 끝난 진행은 결과가 모두 저장됐으면 정리한다
    setSequence((current) =>
      current && current.index >= current.ids.length && Object.values(current.results).every((r) => r.saved) ? null : current,
    );
  }, []);

  function toggle(id: number) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function trackSave(pending: Promise<unknown>) {
    pendingSaves.current.add(pending);
    pending.finally(() => pendingSaves.current.delete(pending));
  }

  const waitForOptions = useCallback(async () => {
    const results = await Promise.allSettled([...pendingSaves.current]);
    if (results.some((r) => r.status === "rejected")) throw new Error("옵션을 저장하지 못했어요. 옵션을 확인한 뒤 다시 신청해 주세요");
  }, []);

  const list = trials ?? [];
  // 화면에 보이는 순서대로(탭을 오가며 고른 것도 목록 순서를 따른다)
  const selectedIds = list.filter((t) => selected.has(t.id)).map((t) => t.id);

  /** 차례로 신청 시작. 첫 상품 페이지를 이 클릭 안에서 바로 연다. */
  function startSequence() {
    if (selectedIds.length === 0) return;
    if (sequence && sequence.index < sequence.ids.length) {
      const ok = window.confirm(
        `진행 중인 차례로 신청(${sequence.index}/${sequence.ids.length})이 있어요. 그만두고 고른 ${selectedIds.length}개로 새로 시작할까요?`,
      );
      if (!ok) return;
    }
    const first = list.find((t) => t.id === selectedIds[0]);
    if (first) openProductTab(first.url);
    setSequence({ ids: selectedIds, index: 0, results: {}, started_at: Date.now() });
    setSequenceOpen(true);
    setSelected(new Set());
    setMoreOpen(false);
  }

  /** 고른 것 중 신청 전(new, planned)인 것을 한 번에 관심 없음으로. */
  async function skipSelected() {
    const ids = list.filter((t) => selected.has(t.id) && BEFORE_APPLY.includes(t.status)).map((t) => t.id);
    setMoreOpen(false);
    if (ids.length === 0) return;
    setBulkBusy(true);
    setError("");
    try {
      const result = await trialApi.bulkTrials(ids.slice(0, TRIAL_IMPORT_LIMIT), "skipped");
      replace(result.updated);
      setSelected(new Set());
    } catch (e) {
      setError(isNotFound(e) ? "서버가 아직 한꺼번에 바꾸기를 지원하지 않아요." : (e as Error).message);
    } finally {
      setBulkBusy(false);
    }
  }

  async function undoSkip() {
    if (!skipped) return;
    try {
      const restored = await trialApi.updateTrial(skipped.trial.id, { status: skipped.previous });
      replace([restored]);
      setSkipped(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const counts: Record<TabId, number> = { recommend: 0, check: 0, applied: 0, after: 0, exclude: 0 };
  for (const t of list) counts[tabOf(t)] += 1;
  const shown = list.filter((t) => tabOf(t) === tab);
  const defaultOptions = settings?.default_options ?? "";
  const selectableShown = shown.filter((t) => TRIAL_APPLICABLE.includes(t.status));
  const allShownSelected = selectableShown.length > 0 && selectableShown.every((t) => selected.has(t.id));
  const skippable = list.filter((t) => selected.has(t.id) && BEFORE_APPLY.includes(t.status)).length;
  const sequenceActive = Boolean(sequence && sequence.index < sequence.ids.length);
  const emptyText = tab === "exclude" ? EXCLUDE_EMPTY : TABS.find((t) => t.id === tab)?.empty ?? "";

  // 전체 선택은 100개씩(에이전트 신청 한 묶음 최대 100개와 맞춤). 누를 때마다 아직 안 고른 다음 100개를 더한다
  const SELECT_CHUNK = 100;
  const unselectedShown = selectableShown.filter((t) => !selected.has(t.id));
  const selectedShownCount = selectableShown.length - unselectedShown.length;

  function selectNextChunk() {
    setSelected((current) => new Set([...current, ...unselectedShown.slice(0, SELECT_CHUNK).map((t) => t.id)]));
  }

  const chunkLabel =
    selectableShown.length <= SELECT_CHUNK
      ? `전체 선택(${selectableShown.length})`
      : selectedShownCount === 0
        ? `100개 선택(전체 ${selectableShown.length})`
        : `다음 ${Math.min(SELECT_CHUNK, unselectedShown.length)}개 더 선택(${selectedShownCount}/${selectableShown.length})`;

  return (
    <main>
      <div className="page-head">
        <h1>체험단</h1>
        <p className="page-lead">
          무신사 체험단을 가져와 내 규칙으로 고르고, 에이전트에게 신청을 맡기거나 직접 차례로 신청해요.
        </p>
      </div>

      {unsupported ? (
        <p className="notice warn">서버가 아직 체험단 기능을 지원하지 않아요. 서버를 새로 올린 뒤 다시 열어 주세요.</p>
      ) : (
        <TrialTools
          panel={panel}
          onPanel={setPanel}
          settings={settings}
          onSettings={setSettings}
          onAdded={(trial) => {
            setTrials((current) => [trial, ...(current ?? []).filter((t) => t.id !== trial.id)]);
            choose(tabOf(trial));
          }}
          onRefreshed={load}
          clearableCount={list.filter((t) => ["new", "planned", "skipped"].includes(t.status)).length}
        />
      )}

      {error && <p className="notice error">{error}</p>}
      {!unsupported && <TrialAgentPanel ids={selectedIds} beforeStart={waitForOptions} onChanged={load} settings={settings} />}
      {skipped && (
        <div className="notice notice-row" role="status">
          <p>&apos;{skipped.trial.title}&apos;을(를) 관심 없음으로 뺐어요.</p>
          <button type="button" className="link-btn" onClick={undoSkip}>
            되돌리기
          </button>
        </div>
      )}
      {sequenceActive && !sequenceOpen && sequence && (
        <div className="notice notice-row" role="status">
          <p>
            차례로 신청 {sequence.index + 1}/{sequence.ids.length}번째에서 멈췄어요.
          </p>
          <button type="button" className="link-btn" onClick={() => setSequenceOpen(true)}>
            이어서 하기
          </button>
        </div>
      )}
      {trials === null && !error && <p className="muted">불러오는 중…</p>}

      {!unsupported && trials?.length === 0 && (
        <div className="card">
          <div className={styles.emptyBox}>
            <p>
              아직 체험단이 없어요.
              <br />
              무신사 체험단 목록 화면에서 북마크로
              <br />
              한 번에 가져와 보세요.
            </p>
            <div className="actions" style={{ justifyContent: "center" }}>
              <Link href="/trials/import" className="btn primary">
                목록 가져오기
              </Link>
              {panel !== "add" && (
                <button type="button" className="btn" onClick={() => setPanel("add")}>
                  + 링크로 추가
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      {trials && trials.length > 0 && (
        <>
          <div className="tabs" role="tablist" aria-label="분류별 보기">
            {TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                className="tab"
                aria-selected={tab === t.id}
                onClick={() => choose(t.id)}
              >
                {t.label}
                <span className="count">{counts[t.id]}</span>
              </button>
            ))}
          </div>

          <div className={styles.listBar}>
            {tab === "exclude" ? (
              <>
                <strong>제외 {counts.exclude}개</strong>
                <button type="button" className="link-btn" onClick={() => choose("recommend")}>
                  ← 추천으로
                </button>
              </>
            ) : (
              <>
                {tab === "recommend" && selectableShown.length > 0 ? (
                  <span style={{ display: "inline-flex", gap: 12 }}>
                    {!allShownSelected && (
                      <button type="button" className="link-btn" onClick={selectNextChunk}>
                        {chunkLabel}
                      </button>
                    )}
                    {selected.size > 0 && (
                      <button type="button" className="link-btn" onClick={() => setSelected(new Set())}>
                        선택 해제
                      </button>
                    )}
                  </span>
                ) : (
                  <span />
                )}
                {counts.exclude > 0 && (
                  <button type="button" className="link-btn" onClick={() => choose("exclude")}>
                    제외 {counts.exclude}개 보기
                  </button>
                )}
              </>
            )}
          </div>

          {shown.length === 0 ? (
            <div className="post-list">
              <p className="empty" style={{ margin: 0 }}>
                {emptyText}
              </p>
            </div>
          ) : (
            <ul className={`post-list ${styles.list}`} role="tabpanel">
              {shown.map((trial) => (
                <TrialCard
                  key={trial.id}
                  trial={trial}
                  defaultOptions={defaultOptions}
                  selectable={TRIAL_APPLICABLE.includes(trial.status)}
                  checked={selected.has(trial.id)}
                  onToggle={toggle}
                  onChange={(updated) => replace([updated])}
                  onRemove={(id) => setTrials((current) => (current ?? []).filter((t) => t.id !== id))}
                  onSkipped={(trial, previous) => setSkipped({ trial, previous })}
                  onError={setError}
                  trackSave={trackSave}
                />
              ))}
            </ul>
          )}

          {(selectableShown.length > 0 || selected.size > 0) && (
            <div className="dock">
              <div className={styles.dockInner}>
                <div className={styles.dockRow}>
                  <button
                    type="button"
                    className="btn"
                    disabled={bulkBusy || selected.size === 0}
                    onClick={startSequence}
                  >
                    {selected.size > 0 ? `선택한 ${selected.size}개 직접 신청` : "신청할 체험단을 체크하세요"}
                  </button>
                  <div className={styles.moreWrap} ref={moreRef}>
                    <button
                      type="button"
                      className={`btn ${styles.moreBtn}`}
                      aria-haspopup="menu"
                      aria-expanded={moreOpen}
                      aria-label="다른 방법"
                      disabled={bulkBusy}
                      onClick={() => setMoreOpen((open) => !open)}
                    >
                      ⋯
                    </button>
                    {moreOpen && (
                      <ul className={`${styles.menu} ${styles.dockMenu}`} role="menu">
                        <li role="none">
                          <button type="button" role="menuitem" disabled={skippable === 0} onClick={skipSelected}>
                            고른 것 관심 없음으로{skippable > 0 ? `(${skippable})` : ""}
                          </button>
                        </li>
                        {selected.size > 0 && (
                          <li role="none">
                            <button
                              type="button"
                              role="menuitem"
                              onClick={() => {
                                setSelected(new Set());
                                setMoreOpen(false);
                              }}
                            >
                              선택 모두 풀기
                            </button>
                          </li>
                        )}
                      </ul>
                    )}
                  </div>
                </div>
                {selected.size > 0 && (
                  <p className={styles.dockNote}>첫 상품 페이지가 새 탭으로 열려요. 고를 옵션을 보며 직접 신청하세요.</p>
                )}
              </div>
            </div>
          )}
        </>
      )}

      {sequence && sequenceOpen && (
        <TrialSequencePanel
          state={sequence}
          trials={list}
          onState={updateSequence}
          onUpdated={replace}
          onHide={hideSequence}
        />
      )}
    </main>
  );
}
