"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { TrialAgentPanel } from "@/components/TrialAgentPanel";
import { CANDIDATE_STATUSES, TrialCard } from "@/components/TrialCard";
import { TrialCheckPanel } from "@/components/TrialCheckPanel";
import { TrialDailyPanel } from "@/components/TrialDailyPanel";
import { TrialPickPanel } from "@/components/TrialPickPanel";
import { TrialClearButton, TrialRunnerStatus, type TrialRunner } from "@/components/TrialTools";
import styles from "@/components/Trials.module.css";
import { hasOptionCriteria, isNotFound, TRIAL_APPLICABLE, trialApi, type Trial, type TrialSettings, type TrialStatus } from "@/lib/api";
import { NO_ASIDE_PROFILE, useSession } from "@/lib/session";
import { readJson, writeJson } from "@/lib/storage";

/** 고르던 탭(브라우저에 기억). */
const TRIALS_TAB_KEY = "blog-auto:trials-tab";

type TabId = "candidates" | "applied" | "after" | "skipped";

const AFTER: TrialStatus[] = ["selected", "not_selected", "received", "posted"];

/** 어느 탭에 보일지. 신청 전 후보(new, planned)는 AI 후보, 후보에서 뺀 것(skipped)은 따로. */
function tabOf(trial: Trial): TabId {
  if (trial.status === "skipped") return "skipped";
  if (CANDIDATE_STATUSES.includes(trial.status)) return "candidates";
  return AFTER.includes(trial.status) ? "after" : "applied";
}

const TABS: { id: Exclude<TabId, "skipped">; label: string; empty: string }[] = [
  { id: "candidates", label: "AI 후보", empty: "취향을 적고 Aside에게 고르게 해 보세요." },
  { id: "applied", label: "신청함", empty: "아직 신청한 체험단이 없어요." },
  {
    id: "after",
    label: "선정 이후",
    empty: "선정 결과가 나온 체험단이 없어요. 신청함 탭에서 결과 확인을 하거나 선정/미선정을 표시하면 여기로 와요.",
  },
];
const SKIPPED_EMPTY = "후보에서 뺀 체험단이 없어요.";

// 전체 선택은 100개씩(에이전트 신청 한 묶음 최대 100개와 맞춤). 누를 때마다 아직 안 고른 다음 100개를 더한다
const SELECT_CHUNK = 100;

// 신청함 탭은 쌓이기만 하므로 한 쪽에 10개씩 보여 준다
const APPLIED_PAGE_SIZE = 10;
const APPLIED_ORDER_KEY = "blog-auto:trials-applied-order";
type AppliedOrder = "announce" | "newest" | "oldest";
const APPLIED_ORDERS: AppliedOrder[] = ["announce", "newest", "oldest"];
const APPLIED_FILTER_KEY = "blog-auto:trials-applied-filter";
type AppliedFilter = "all" | "announced" | "waiting";
const APPLIED_FILTERS: AppliedFilter[] = ["all", "announced", "waiting"];

/** 신청함 정렬 기준 시각: 신청한 때, 없으면(신청 중·실패) 마지막으로 바뀐 때. */
const appliedTime = (t: Trial) => Date.parse(t.applied_at ?? t.updated_at) || 0;

/** 발표일 시각. 없으면 맨 뒤로. */
const announceTime = (t: Trial) => (t.announce_at ? Date.parse(t.announce_at) || Infinity : Infinity);

/** 발표까지 남은 날(오늘 0, 지나면 음수). 서버 값이 없으면 한국 날짜로 계산, 발표일을 모르면 null. */
function announceDaysLeft(t: Trial): number | null {
  if (typeof t.announce_days_left === "number") return t.announce_days_left;
  if (!t.announce_at) return null;
  const day = (ms: number) => Math.floor((ms + 9 * 3600_000) / 86400_000);
  const at = Date.parse(t.announce_at);
  return Number.isNaN(at) ? null : day(at) - day(Date.now());
}

/** 발표가 났는지(오늘 발표 포함). 결과를 확인해 선정/미선정이 되면 신청함에서 빠진다. */
const isAnnounced = (t: Trial) => {
  const left = announceDaysLeft(t);
  return left !== null && left <= 0;
};

function compareApplied(order: AppliedOrder, a: Trial, b: Trial): number {
  if (order === "oldest") return appliedTime(a) - appliedTime(b) || a.id - b.id;
  if (order === "announce") {
    // 발표 임박순: 아직 발표 전인 것 중 가까운 것부터 → 발표 난 것(최근 발표부터) → 발표일 모름
    const group = (t: Trial) => (announceTime(t) === Infinity ? 2 : isAnnounced(t) ? 1 : 0);
    const ga = group(a);
    const gb = group(b);
    if (ga !== gb) return ga - gb;
    if (ga === 0) return announceTime(a) - announceTime(b) || a.id - b.id;
    if (ga === 1) return announceTime(b) - announceTime(a) || b.id - a.id;
  }
  return appliedTime(b) - appliedTime(a) || b.id - a.id;
}

/** 선정 이후 탭 순서: 받음(후기 마감 가까운 순, 날짜 모르면 그 뒤) → 선정(받기 전) → 글 씀 → 미선정. */
const AFTER_RANK: Partial<Record<TrialStatus, number>> = { received: 0, selected: 1, posted: 2, not_selected: 3 };

function compareAfter(a: Trial, b: Trial): number {
  const rank = (AFTER_RANK[a.status] ?? 9) - (AFTER_RANK[b.status] ?? 9);
  if (rank) return rank;
  if (a.status === "received") {
    const da = a.review_days_left ?? Infinity;
    const db = b.review_days_left ?? Infinity;
    if (da !== db) return da === Infinity ? 1 : db === Infinity ? -1 : da - db;
  }
  return (Date.parse(b.updated_at) || 0) - (Date.parse(a.updated_at) || 0) || b.id - a.id;
}

const sameRunner = (a: TrialRunner | undefined, b: TrialRunner) => a?.connected === b.connected && a?.enabled === b.enabled;

function goApply() {
  const box = document.getElementById("trial-apply");
  box?.scrollIntoView({ behavior: "smooth", block: "center" });
  box?.querySelector<HTMLInputElement>("input[type=checkbox]:not(:disabled)")?.focus({ preventScroll: true });
}

export default function TrialsPage() {
  const [trials, setTrials] = useState<Trial[] | null>(null);
  const [settings, setSettings] = useState<TrialSettings | null>(null);
  // PC 실행기 상태는 신청 상태(3초마다)를 먼저 쓰고, 아직 없으면 고르기 상태를 쓴다
  const [runners, setRunners] = useState<{ pick?: TrialRunner; agent?: TrialRunner }>({});
  const [error, setError] = useState("");
  const [unsupported, setUnsupported] = useState(false);
  const [tab, setTab] = useState<TabId>("candidates");
  const [appliedPage, setAppliedPage] = useState(0);
  const [appliedOrder, setAppliedOrder] = useState<AppliedOrder>("announce");
  const [appliedFilter, setAppliedFilter] = useState<AppliedFilter>("all");
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [skipped, setSkipped] = useState<{ trial: Trial; previous: TrialStatus } | null>(null);
  const pendingSaves = useRef(new Set<Promise<unknown>>());
  const session = useSession();
  // 내 계정에 Aside 프로필이 없으면 신청·고르기를 못 한다(다른 사람 무신사 계정으로 신청되는 사고 방지).
  // 계정 기능 이전 서버(user 없음)는 예전처럼 둔다
  const me = session?.user ?? null;
  const noProfile = me && !me.has_aside_profile ? (
    <p style={{ margin: 0 }}>
      {me.is_admin ? (
        <>
          내 계정에 Aside 프로필이 연결되지 않았어요. <Link href="/admin/users">사용자 관리</Link>에서 내 Aside 프로필 id를 넣으면 여기서 바로
          쓸 수 있어요.
        </>
      ) : (
        NO_ASIDE_PROFILE
      )}
    </p>
  ) : null;

  const load = useCallback(async () => {
    try {
      // 기본 목록에는 관심 없음(skipped)이 빠져 있어서 따로 받아 '뺀 후보' 보기에 둔다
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
    if (savedTab && (savedTab === "skipped" || TABS.some((t) => t.id === savedTab))) setTab(savedTab);
    const savedOrder = readJson<AppliedOrder>(APPLIED_ORDER_KEY);
    if (savedOrder && APPLIED_ORDERS.includes(savedOrder)) setAppliedOrder(savedOrder);
    const savedFilter = readJson<AppliedFilter>(APPLIED_FILTER_KEY);
    if (savedFilter && APPLIED_FILTERS.includes(savedFilter)) setAppliedFilter(savedFilter);
    load();
    trialApi.getTrialSettings().then(setSettings, () => setSettings(null));
  }, [load]);

  // 목록이 바뀌면 더는 신청할 수 없는 항목의 체크를 푼다
  useEffect(() => {
    if (!trials) return;
    setSelected((current) => {
      const allowed = new Set(trials.filter((t) => TRIAL_APPLICABLE.includes(t.status)).map((t) => t.id));
      const next = new Set([...current].filter((id) => allowed.has(id)));
      return next.size === current.size ? current : next;
    });
  }, [trials]);

  const onPickRunner = useCallback((r: TrialRunner) => setRunners((cur) => sameRunner(cur.pick, r) ? cur : { ...cur, pick: r }), []);
  const onAgentRunner = useCallback((r: TrialRunner) => setRunners((cur) => sameRunner(cur.agent, r) ? cur : { ...cur, agent: r }), []);
  const runner = runners.agent ?? runners.pick ?? null;

  function choose(id: TabId) {
    setTab(id);
    writeJson(TRIALS_TAB_KEY, id);
  }

  const replace = useCallback((updated: Trial[]) => {
    const byId = new Map(updated.map((t) => [t.id, t]));
    setTrials((current) => (current ?? []).map((t) => byId.get(t.id) ?? t));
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

  const list = trials ?? [];
  // 화면에 보이는 순서대로(탭을 오가며 고른 것도 목록 순서를 따른다)
  const selectedTrials = list.filter((t) => selected.has(t.id));
  const selectedIds = selectedTrials.map((t) => t.id);
  // 옵션 고르는 기준이 있으면 옵션이 빈 후보도 AI가 기준으로 정해 신청할 수 있다
  const criteria = hasOptionCriteria(settings);
  const missingOptions = criteria ? 0 : selectedTrials.filter((t) => !t.options.trim()).length;

  const counts: Record<TabId, number> = { candidates: 0, applied: 0, after: 0, skipped: 0 };
  for (const t of list) counts[tabOf(t)] += 1;
  const shown = list.filter((t) => tabOf(t) === tab);
  const selectableShown = noProfile ? [] : shown.filter((t) => TRIAL_APPLICABLE.includes(t.status));
  const allShownSelected = selectableShown.length > 0 && selectableShown.every((t) => selected.has(t.id));
  const unselectedShown = selectableShown.filter((t) => !selected.has(t.id));
  const selectedShownCount = selectableShown.length - unselectedShown.length;
  const emptyText = tab === "skipped" ? SKIPPED_EMPTY : (TABS.find((t) => t.id === tab)?.empty ?? "");

  const paged = tab === "applied";
  const announcedCount = paged ? shown.filter(isAnnounced).length : 0;
  const filtered = !paged || appliedFilter === "all"
    ? shown
    : shown.filter((t) => (appliedFilter === "announced" ? isAnnounced(t) : !isAnnounced(t)));
  const ordered = paged
    ? [...filtered].sort((a, b) => compareApplied(appliedOrder, a, b))
    : tab === "after"
      ? [...shown].sort(compareAfter)
      : shown;
  const pageCount = paged ? Math.max(1, Math.ceil(filtered.length / APPLIED_PAGE_SIZE)) : 1;
  // 항목이 줄어 마지막 쪽이 사라져도 빈 화면이 되지 않게
  const page = Math.min(appliedPage, pageCount - 1);
  const visible = paged ? ordered.slice(page * APPLIED_PAGE_SIZE, (page + 1) * APPLIED_PAGE_SIZE) : ordered;

  function changeOrder(order: AppliedOrder) {
    setAppliedOrder(order);
    setAppliedPage(0);
    writeJson(APPLIED_ORDER_KEY, order);
  }

  function changeFilter(filter: AppliedFilter) {
    setAppliedFilter(filter);
    setAppliedPage(0);
    writeJson(APPLIED_FILTER_KEY, filter);
  }

  function goPage(next: number) {
    setAppliedPage(next);
    document.querySelector('[role="tablist"]')?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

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
          AI가 무신사 체험단 후보를 고르면, 확인하고 옵션을 고친 뒤 체크한 것만 신청을 맡겨요.
        </p>
        {!unsupported && <TrialRunnerStatus runner={runner} />}
      </div>

      {unsupported ? (
        <p className="notice warn">서버가 아직 체험단 기능을 지원하지 않아요. 서버를 새로 올린 뒤 다시 열어 주세요.</p>
      ) : (
        <>
          <TrialDailyPanel
            onShowCandidates={() => {
              choose("candidates");
              document.querySelector('[role="tablist"]')?.scrollIntoView({ behavior: "smooth", block: "start" });
            }}
            refreshKey={`${counts.candidates}:${settings?.auto_pick}:${settings?.auto_pick_prompt}`}
          />
          <TrialPickPanel onPicked={load} onRunner={onPickRunner} noProfile={noProfile} />
        </>
      )}

      {error && <p className="notice error">{error}</p>}
      {!unsupported && (
        <TrialAgentPanel
          ids={selectedIds}
          beforeStart={waitForOptions}
          onChanged={load}
          settings={settings}
          onSettings={setSettings}
          missingOptions={missingOptions}
          onRunner={onAgentRunner}
          noProfile={noProfile}
        />
      )}
      {skipped && (
        <div className="notice notice-row" role="status">
          <p>&apos;{skipped.trial.title}&apos;을(를) 후보에서 뺐어요. 다음 고르기에서도 빠져요.</p>
          <button type="button" className="link-btn" onClick={undoSkip}>
            되돌리기
          </button>
        </div>
      )}
      {trials === null && !error && <p className="muted">불러오는 중…</p>}

      {trials && (
        <>
          <div className="tabs" role="tablist" aria-label="체험단 보기">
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

          {tab === "applied" && <TrialCheckPanel noProfile={noProfile} autoCheck={settings?.auto_check} onChanged={load} />}

          {paged && shown.length > 0 && (
            <div className={styles.filterChips} role="group" aria-label="신청함 보기">
              {(
                [
                  ["all", `전체 ${shown.length}`],
                  ["announced", `발표 남 ${announcedCount}`],
                  ["waiting", `발표 전 ${shown.length - announcedCount}`],
                ] as [AppliedFilter, string][]
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={styles.filterChip}
                  aria-pressed={appliedFilter === id}
                  onClick={() => changeFilter(id)}
                >
                  {label}
                </button>
              ))}
            </div>
          )}
          {paged && appliedFilter === "announced" && announcedCount > 0 && (
            <p className="hint">발표가 났는데 아직 결과를 반영하지 않은 체험단이에요. 위의 [결과 확인]을 누르면 Aside가 무신사 응모 내역을 읽어 선정/미선정으로 옮겨요.</p>
          )}

          <div className={styles.listBar}>
            {tab === "skipped" ? (
              <>
                <strong>후보에서 뺀 것 {counts.skipped}개</strong>
                <button type="button" className="link-btn" onClick={() => choose("candidates")}>
                  ← AI 후보로
                </button>
              </>
            ) : (
              <>
                {selectableShown.length > 0 ? (
                  <span className={styles.barLeft}>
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
                  <span className={styles.barLeft} />
                )}
                {paged && shown.length > 1 && (
                  <select
                    className={styles.orderSelect}
                    aria-label="신청함 정렬"
                    value={appliedOrder}
                    onChange={(e) => changeOrder(e.target.value as AppliedOrder)}
                  >
                    <option value="announce">발표 임박순</option>
                    <option value="newest">최신 신청순</option>
                    <option value="oldest">과거 신청순</option>
                  </select>
                )}
                {counts.skipped > 0 && (
                  <button type="button" className="link-btn" onClick={() => choose("skipped")}>
                    뺀 후보 {counts.skipped}개
                  </button>
                )}
                {tab === "candidates" && <TrialClearButton count={counts.candidates} onCleared={load} />}
              </>
            )}
          </div>

          {ordered.length === 0 ? (
            <div className="post-list">
              <p className="empty" style={{ margin: 0 }}>
                {shown.length > 0 ? (appliedFilter === "announced" ? "발표가 난 체험단이 없어요." : "발표 전인 체험단이 없어요.") : emptyText}
              </p>
            </div>
          ) : (
            <ul className={`post-list ${styles.list}`} role="tabpanel">
              {visible.map((trial) => (
                <TrialCard
                  key={trial.id}
                  trial={trial}
                  selectable={!noProfile && TRIAL_APPLICABLE.includes(trial.status)}
                  checked={selected.has(trial.id)}
                  onToggle={toggle}
                  onChange={(updated) => replace([updated])}
                  onRemove={(id) => setTrials((current) => (current ?? []).filter((t) => t.id !== id))}
                  onSkipped={(trial, previous) => setSkipped({ trial, previous })}
                  onError={setError}
                  trackSave={trackSave}
                  hasCriteria={criteria}
                />
              ))}
            </ul>
          )}

          {paged && pageCount > 1 && (
            <nav className={styles.pager} aria-label="신청함 쪽 넘기기">
              <button type="button" className="btn" disabled={page === 0} onClick={() => goPage(page - 1)}>
                이전
              </button>
              <span className={styles.pagerInfo}>
                {page + 1} / {pageCount}
                <span className="muted"> · {filtered.length}개</span>
              </span>
              <button type="button" className="btn" disabled={page >= pageCount - 1} onClick={() => goPage(page + 1)}>
                다음
              </button>
            </nav>
          )}

          {!noProfile && selected.size > 0 && (
            <div className="dock">
              <div className={styles.dockInner}>
                <div className={styles.dockRow}>
                  <span className={styles.dockCount}>{selected.size}개 선택</span>
                  <button type="button" className="btn primary" onClick={goApply}>
                    신청하기
                  </button>
                </div>
                {missingOptions > 0 && (
                  <p className={styles.dockNote}>옵션이 빈 상품 {missingOptions}개는 옵션이나 옵션 고르는 기준을 적어야 신청할 수 있어요.</p>
                )}
              </div>
            </div>
          )}
        </>
      )}
    </main>
  );
}
