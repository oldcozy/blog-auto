"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { TrialApplyDock } from "@/components/TrialApplyDock";
import { CANDIDATE_STATUSES, TrialCard } from "@/components/TrialCard";
import { TrialCheckPanel } from "@/components/TrialCheckPanel";
import { TrialDailyPanel } from "@/components/TrialDailyPanel";
import { TrialPager } from "@/components/TrialPager";
import { TrialPickPanel } from "@/components/TrialPickPanel";
import { SettingsLink } from "@/components/SettingsLink";
import { EXEC_ACTIVE_STATUSES, TrialStatusStrip, type StripTarget } from "@/components/TrialStatusStrip";
import { FINISHED } from "@/components/TrialAgentPanel";
import { TrialClearButton, TrialRunnerStatus, type TrialRunner } from "@/components/TrialTools";
import styles from "@/components/Trials.module.css";
import { canSelectTrial, hasOptionCriteria, isApplyClosed, isNotFound, TRIAL_APPLICABLE, trialApi, type Trial, type TrialExecution, type TrialSettings, type TrialStatus } from "@/lib/api";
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
  { id: "candidates", label: "AI Pick", empty: "취향을 적고 Aside에게 고르게 해 보세요." },
  { id: "applied", label: "신청완료", empty: "아직 신청한 체험단이 없어요." },
  {
    id: "after",
    label: "선정결과",
    empty: "선정 결과가 나온 체험단이 없어요. 신청완료 탭에서 결과 확인을 하거나 선정/미선정을 표시하면 여기로 와요.",
  },
];
const SKIPPED_EMPTY = "후보에서 뺀 체험단이 없어요.";

// 전체 선택은 100개씩(에이전트 신청 한 묶음 최대 100개와 맞춤). 누를 때마다 아직 안 고른 다음 100개를 더한다
const SELECT_CHUNK = 100;

// 한 쪽 크기(docs/tasks/trials-ux.md): AI 후보는 훑어보고 체크하는 목록이라 20개, 신청함·선정 이후는 카드마다
// 버튼·날짜가 많고 쌓이기만 해서 10개, 뺀 후보는 되돌릴 것만 찾으면 되니 20개
const PAGE_SIZE: Record<TabId, number> = { candidates: 20, applied: 10, after: 10, skipped: 20 };
const FIRST_PAGES: Record<TabId, number> = { candidates: 0, applied: 0, after: 0, skipped: 0 };
const CANDIDATE_ORDER_KEY = "blog-auto:trials-candidate-order";
type CandidateOrder = "deadline" | "recent";
const CANDIDATE_ORDERS: CandidateOrder[] = ["deadline", "recent"];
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

/** AI 후보 정렬: 마감 임박순(마감 모름은 뒤) / 최근 고른 순(나중에 들어온 것부터). */
function compareCandidates(order: CandidateOrder, a: Trial, b: Trial): number {
  if (order === "recent") return b.id - a.id;
  const da = a.apply_end ? Date.parse(a.apply_end) || Infinity : Infinity;
  const db = b.apply_end ? Date.parse(b.apply_end) || Infinity : Infinity;
  if (da !== db) return da === Infinity ? 1 : db === Infinity ? -1 : da - db;
  return b.id - a.id;
}

/** 선정결과 탭 보기: 선정(선정·받음·글 씀) / 미선정. */
type AfterFilter = "all" | "won" | "lost";
const isWon = (t: Trial) => t.status !== "not_selected";

/** 선정결과 탭 순서: 받음(후기 마감 가까운 순, 날짜 모르면 그 뒤) → 선정(받기 전) → 글 씀 → 미선정. */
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

export default function TrialsPage() {
  const [trials, setTrials] = useState<Trial[] | null>(null);
  const [settings, setSettings] = useState<TrialSettings | null>(null);
  // PC 실행기 상태는 신청 상태(3초마다)를 먼저 쓰고, 아직 없으면 고르기 상태를 쓴다
  const [runners, setRunners] = useState<{ pick?: TrialRunner; agent?: TrialRunner }>({});
  const [error, setError] = useState("");
  const [unsupported, setUnsupported] = useState(false);
  const [tab, setTab] = useState<TabId>("candidates");
  const [pages, setPages] = useState<Record<TabId, number>>(FIRST_PAGES);
  const [candidateOrder, setCandidateOrder] = useState<CandidateOrder>("deadline");
  const pageCheckRef = useRef<HTMLInputElement>(null);
  const [appliedOrder, setAppliedOrder] = useState<AppliedOrder>("announce");
  const [appliedFilter, setAppliedFilter] = useState<AppliedFilter>("all");
  // 선정결과 탭 보기(전체/선정/미선정). 기본 전체, 기억하지 않는다
  const [afterFilter, setAfterFilter] = useState<AfterFilter>("all");
  const [selected, setSelected] = useState<Set<number>>(new Set());
  // 내 신청 작업(맨 위 상태 줄의 폴링을 같이 쓴다). 끝나지 않았으면 신청·체크를 막고, 연결기에 넘어갔으면 새로 고르기도 막는다
  const [execution, setExecution] = useState<TrialExecution | null>(null);
  // 웹 실제 신청(서버 TRIAL_WEB_APPLY). 2026-11-25 무신사 신청이 앱 전용이 돼 기본 꺼짐: 체크 칸·[N개 신청하기]를 숨기고
  // 후보 카드의 [무신사에서 열기]·[앱에서 신청함]으로 신청한다(인계 기록 17-6). 상태 줄이 읽기 전에는 꺼짐으로 둔다
  const [webApply, setWebApply] = useState(false);
  const [stripKey, setStripKey] = useState(0);
  // 신청 마감 판단 기준 시각. 화면을 켜 둔 사이 마감이 지나면 체크 칸과 선택을 다시 계산한다
  const [now, setNow] = useState(() => Date.now());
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
    // 주소의 ?tab=(홈 카드 등에서 옴)이 기억된 탭보다 먼저
    const isTab = (value: unknown): value is TabId =>
      value === "skipped" || TABS.some((t) => t.id === value);
    const fromUrl = new URLSearchParams(window.location.search).get("tab");
    const savedTab = readJson<TabId>(TRIALS_TAB_KEY);
    if (isTab(fromUrl)) {
      setTab(fromUrl);
      writeJson(TRIALS_TAB_KEY, fromUrl);
    } else if (isTab(savedTab)) setTab(savedTab);
    const savedOrder = readJson<AppliedOrder>(APPLIED_ORDER_KEY);
    if (savedOrder && APPLIED_ORDERS.includes(savedOrder)) setAppliedOrder(savedOrder);
    const savedFilter = readJson<AppliedFilter>(APPLIED_FILTER_KEY);
    if (savedFilter && APPLIED_FILTERS.includes(savedFilter)) setAppliedFilter(savedFilter);
    const savedCandidateOrder = readJson<CandidateOrder>(CANDIDATE_ORDER_KEY);
    if (savedCandidateOrder && CANDIDATE_ORDERS.includes(savedCandidateOrder)) setCandidateOrder(savedCandidateOrder);
    load();
    trialApi.getTrialSettings().then(setSettings, () => setSettings(null));
  }, [load]);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  // 폴링마다 같은 작업이면 그대로 둬서 목록을 다시 그리지 않는다
  const onExecution = useCallback((job: TrialExecution | null) => {
    const sig = (j: TrialExecution | null) => (j ? `${j.id}:${j.status}:${j.items.map((i) => i.status).join(",")}` : "");
    setExecution((cur) => (sig(cur) === sig(job) ? cur : job));
  }, []);
  const applyBusy = Boolean(execution && !FINISHED.includes(execution.status));
  const pickBlocked = Boolean(execution && EXEC_ACTIVE_STATUSES.includes(execution.status));
  // 끝나지 않은 신청 작업에서 아직 차례가 오지 않은(또는 지금 누르는) 상품: '신청 대기 중'
  const queuedIds = new Set(
    applyBusy ? (execution?.items ?? []).filter((i) => ["pending", "running"].includes(i.status)).map((i) => i.trial_id) : [],
  );
  const canPick = (t: Trial) => webApply && !applyBusy && canSelectTrial(t, now);

  // 목록이 바뀌거나 마감이 지나거나 신청이 시작되면 더는 고를 수 없는 항목의 체크를 푼다
  useEffect(() => {
    if (!trials) return;
    setSelected((current) => {
      if (applyBusy || !webApply) return current.size ? new Set() : current;
      const allowed = new Set(trials.filter((t) => canSelectTrial(t, now)).map((t) => t.id));
      const next = new Set([...current].filter((id) => allowed.has(id)));
      return next.size === current.size ? current : next;
    });
  }, [trials, now, applyBusy, webApply]);

  const onPickRunner = useCallback((r: TrialRunner) => setRunners((cur) => sameRunner(cur.pick, r) ? cur : { ...cur, pick: r }), []);
  const onAgentRunner = useCallback((r: TrialRunner) => setRunners((cur) => sameRunner(cur.agent, r) ? cur : { ...cur, agent: r }), []);
  const runner = runners.agent ?? runners.pick ?? null;

  function choose(id: TabId) {
    setTab(id);
    setPages(FIRST_PAGES);
    writeJson(TRIALS_TAB_KEY, id);
  }

  /** 상태 줄의 [보기]: 그 기능이 있는 탭으로 옮기고 그 카드로 스크롤한다. */
  function goTo(target: StripTarget) {
    const tabFor: Record<StripTarget, TabId> = { pick: "candidates", apply: "candidates", check: "applied" };
    const anchor: Record<StripTarget, string> = { pick: "trial-pick", apply: "trial-strip", check: "trial-check" };
    // 신청(진행·이어서)은 맨 위 상태 줄에 있으니 탭은 그대로 둔다
    if (target !== "apply" && tab !== tabFor[target]) choose(tabFor[target]);
    setTimeout(() => document.getElementById(anchor[target])?.scrollIntoView({ behavior: "smooth", block: "start" }), 80);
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
  const selectedTrials = list.filter((t) => selected.has(t.id) && canPick(t));
  const selectedIds = selectedTrials.map((t) => t.id);
  // 옵션 고르는 기준이 있으면 옵션이 빈 후보도 AI가 기준으로 정해 신청할 수 있다
  const criteria = hasOptionCriteria(settings);
  const missingOptions = criteria ? 0 : selectedTrials.filter((t) => !t.options.trim()).length;

  const counts: Record<TabId, number> = { candidates: 0, applied: 0, after: 0, skipped: 0 };
  for (const t of list) counts[tabOf(t)] += 1;
  const shown = list.filter((t) => tabOf(t) === tab);
  const emptyText = tab === "skipped" ? SKIPPED_EMPTY : (TABS.find((t) => t.id === tab)?.empty ?? "");

  const paged = tab === "applied"; // 신청완료: 보기(발표 완료/발표 대기)·정렬
  const announcedCount = paged ? shown.filter(isAnnounced).length : 0;
  const wonCount = tab === "after" ? shown.filter(isWon).length : 0;
  const viewed = paged
    ? appliedFilter === "all"
      ? shown
      : shown.filter((t) => (appliedFilter === "announced" ? isAnnounced(t) : !isAnnounced(t)))
    : tab === "after" && afterFilter !== "all"
      ? shown.filter((t) => isWon(t) === (afterFilter === "won"))
      : shown;
  const filtered = viewed;
  const ordered = paged
    ? [...filtered].sort((a, b) => compareApplied(appliedOrder, a, b))
    : tab === "after"
      ? [...filtered].sort(compareAfter)
      : tab === "candidates"
        ? [...filtered].sort((a, b) => compareCandidates(candidateOrder, a, b))
        : filtered;
  const pageSize = PAGE_SIZE[tab];
  const pageCount = Math.max(1, Math.ceil(ordered.length / pageSize));
  // 항목이 줄어 마지막 쪽이 사라져도 빈 화면이 되지 않게
  const page = Math.min(pages[tab], pageCount - 1);
  const visible = ordered.slice(page * pageSize, (page + 1) * pageSize);

  // 선택: 체크는 쪽을 넘어도 남는다. 목록 머리줄의 '전체 선택'(이 쪽)과 '전체에서 100개씩'(보기로 거른 목록 기준)
  // 마감이 지난 후보는 체크 칸을 끄고 전체 선택·N개씩 선택 대상과 개수에서 뺀다
  const selectableAll = noProfile ? [] : ordered.filter(canPick);
  const selectablePage = noProfile ? [] : visible.filter(canPick);
  const pageAllSelected = selectablePage.length > 0 && selectablePage.every((t) => selected.has(t.id));
  const unselectedAll = selectableAll.filter((t) => !selected.has(t.id));
  const selectedAllCount = selectableAll.length - unselectedAll.length;
  const pageSomeSelected = !pageAllSelected && selectablePage.some((t) => selected.has(t.id));
  const showListHead = tab !== "skipped" && selectablePage.length > 0;

  function setPage(next: number) {
    setPages((current) => ({ ...current, [tab]: next }));
  }

  function changeOrder(order: AppliedOrder) {
    setAppliedOrder(order);
    setPage(0);
    writeJson(APPLIED_ORDER_KEY, order);
  }

  function changeCandidateOrder(order: CandidateOrder) {
    setCandidateOrder(order);
    setPage(0);
    writeJson(CANDIDATE_ORDER_KEY, order);
  }

  function changeFilter(filter: AppliedFilter) {
    setAppliedFilter(filter);
    setPage(0);
    writeJson(APPLIED_FILTER_KEY, filter);
  }

  // 이 쪽이 일부만 체크되면 '전체 선택' 칸을 중간 상태로
  useEffect(() => {
    if (pageCheckRef.current) pageCheckRef.current.indeterminate = pageSomeSelected;
  });

  function changeAfterFilter(filter: AfterFilter) {
    setAfterFilter(filter);
    setPage(0);
  }

  function goPage(next: number) {
    setPage(next);
    document.querySelector('[role="tablist"]')?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function selectPage() {
    setSelected((current) => new Set([...current, ...selectablePage.map((t) => t.id)]));
  }

  function unselectPage() {
    const onPage = new Set(selectablePage.map((t) => t.id));
    setSelected((current) => new Set([...current].filter((id) => !onPage.has(id))));
  }

  function selectNextChunk() {
    setSelected((current) => new Set([...current, ...unselectedAll.slice(0, SELECT_CHUNK).map((t) => t.id)]));
  }

  const chunkLabel =
    selectableAll.length <= SELECT_CHUNK
      ? `전체 ${selectableAll.length}개 선택`
      : `${selectedAllCount ? "다음 " : ""}${Math.min(SELECT_CHUNK, unselectedAll.length)}개${selectedAllCount ? " 더" : ""} 선택(${selectedAllCount}/${selectableAll.length})`;
  const tabName = tab === "skipped" ? "뺀 후보" : (TABS.find((t) => t.id === tab)?.label ?? "");
  // 탭에 맞는 작업: AI 후보 탭은 고르기 카드, 신청함 탭은 선정 결과 확인 한 줄. 신청은 하단 막대 → 확인 창,
  // 진행 상태·중단·이어서 신청은 맨 위 상태 줄, 설정은 /trials/settings
  const showPick = tab === "candidates";
  // 도구 줄(정렬·뺀 후보·후보 비우기)은 보일 것이 있을 때만(빈 줄의 여백이 남지 않게)
  const showTools =
    tab === "candidates" ? shown.length > 1 || counts.skipped > 0 || counts.candidates > 0 : paged && shown.length > 1;

  return (
    <main>
      <div className="page-head">
        <div className="page-head-row">
          <h1>체험단</h1>
          <div className="page-head-actions">
            <SettingsLink href="/trials/settings" label="체험단 설정" />
          </div>
        </div>
        <p className="page-lead">
          {webApply
            ? "AI가 무신사 체험단 후보를 고르면, 확인하고 옵션을 고친 뒤 체크한 것만 신청을 맡겨요."
            : "AI가 무신사 체험단 후보를 고르면, 마음에 드는 것을 무신사 앱에서 신청하고 [앱에서 신청함]을 눌러요."}
        </p>
        {!unsupported && <TrialRunnerStatus runner={runner} />}
      </div>

      {unsupported ? (
        <p className="notice warn">서버가 아직 체험단 기능을 지원하지 않아요. 서버를 새로 올린 뒤 다시 열어 주세요.</p>
      ) : (
        <>
          <TrialStatusStrip
            onGo={goTo}
            onChanged={load}
            settings={settings}
            blocked={Boolean(noProfile)}
            onRunner={onAgentRunner}
            onExecution={onExecution}
            onWebApply={setWebApply}
            refreshKey={stripKey}
          />
          <TrialDailyPanel
            onShowCandidates={() => {
              choose("candidates");
              document.querySelector('[role="tablist"]')?.scrollIntoView({ behavior: "smooth", block: "start" });
            }}
            refreshKey={`${counts.candidates}:${settings?.auto_pick}:${settings?.auto_pick_prompt}`}
          />
        </>
      )}

      {error && (
        <div className="notice error notice-row" role="alert">
          <p>{error}</p>
          <button type="button" className="link-btn" onClick={() => void load()}>
            다시 불러오기
          </button>
        </div>
      )}
      {skipped && (
        <div className="notice notice-row" role="status">
          <p>&apos;{skipped.trial.title}&apos;을(를) 후보에서 뺐어요. 다음 고르기에서도 빠져요.</p>
          <button type="button" className="link-btn" onClick={undoSkip}>
            되돌리기
          </button>
        </div>
      )}
      {trials === null && !error && (
        <p className="muted" role="status">
          체험단 목록을 불러오는 중…
        </p>
      )}

      {trials && !unsupported && (
        <>
          {/* 탭 줄과 그 탭의 내용(작업 카드·도구 줄·목록·쪽 넘기기)을 한 패널로 이어 보인다 */}
          <section className={styles.tabPanel} aria-label="체험단 목록">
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

          {showPick && <TrialPickPanel onPicked={load} onRunner={onPickRunner} noProfile={noProfile} applyBusy={pickBlocked} />}
          {noProfile && tab !== "candidates" && (
            // 계정에 Aside 프로필이 없으면 신청·결과 확인을 못 한다(AI 후보 탭은 고르기 카드가 같은 안내를 보인다)
            <div className="notice warn" role="note" style={{ margin: "12px 0 0" }}>
              {noProfile}
            </div>
          )}
          {tab === "applied" && (
            <TrialCheckPanel compact noProfile={noProfile} autoCheck={settings?.auto_check} onChanged={load} />
          )}

          {paged && shown.length > 0 && (
            <div className={styles.filterChips} role="group" aria-label="신청완료 보기">
              {(
                [
                  ["all", `전체 ${shown.length}`],
                  ["announced", `발표 완료 ${announcedCount}`],
                  ["waiting", `발표 대기 ${shown.length - announcedCount}`],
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
          {tab === "after" && shown.length > 0 && (
            <div className={styles.filterChips} role="group" aria-label="선정결과 보기">
              {(
                [
                  ["all", `전체 ${shown.length}`],
                  ["won", `선정 ${wonCount}`],
                  ["lost", `미선정 ${shown.length - wonCount}`],
                ] as [AfterFilter, string][]
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={styles.filterChip}
                  aria-pressed={afterFilter === id}
                  onClick={() => changeAfterFilter(id)}
                >
                  {label}
                </button>
              ))}
            </div>
          )}
          {paged && appliedFilter === "announced" && announcedCount > 0 && (
            <p className="hint">
              발표 완료됐는데 아직 결과를 반영하지 않은 체험단이에요. 위의 [결과 확인]을 누르면 Aside가 무신사 응모 내역을 읽어 선정/미선정으로
              옮겨요. 무신사 당첨 알림을 받았으면 그 카드의 [선정됐어요]를 바로 눌러도 돼요.
            </p>
          )}

          {/* 도구 줄: 정렬(왼쪽) · 뺀 후보·후보 비우기(오른쪽, 보조 버튼) */}
          {tab === "skipped" ? (
            <div className={styles.toolRow}>
              <strong className={styles.toolLeft}>후보에서 뺀 것 {counts.skipped}개</strong>
              <button type="button" className="btn small" onClick={() => choose("candidates")}>
                ← AI Pick으로
              </button>
            </div>
          ) : (
            showTools && (
              <div className={styles.toolRow}>
                <span className={styles.toolLeft}>
                  {tab === "candidates" && shown.length > 1 && (
                    <select
                      className={styles.orderSelect}
                      aria-label="AI Pick 정렬"
                      value={candidateOrder}
                      onChange={(e) => changeCandidateOrder(e.target.value as CandidateOrder)}
                    >
                      <option value="deadline">마감 임박순</option>
                      <option value="recent">최근 고른 순</option>
                    </select>
                  )}
                  {paged && shown.length > 1 && (
                    <select
                      className={styles.orderSelect}
                      aria-label="신청완료 정렬"
                      value={appliedOrder}
                      onChange={(e) => changeOrder(e.target.value as AppliedOrder)}
                    >
                      <option value="announce">발표 임박순</option>
                      <option value="newest">최신 신청순</option>
                      <option value="oldest">과거 신청순</option>
                    </select>
                  )}
                </span>
                {tab === "candidates" && counts.skipped > 0 && (
                  <button type="button" className="btn small" onClick={() => choose("skipped")}>
                    뺀 후보 {counts.skipped}
                  </button>
                )}
                {tab === "candidates" && <TrialClearButton count={counts.candidates} onCleared={load} />}
              </div>
            )
          )}

          {ordered.length === 0 ? (
            <div className="post-list">
              <p className="empty" style={{ margin: 0 }}>
                {shown.length > 0 && tab === "after"
                  ? afterFilter === "won"
                    ? "선정된 체험단이 아직 없어요."
                    : "미선정 체험단이 없어요."
                  : shown.length > 0
                  ? appliedFilter === "announced"
                    ? "발표 완료된 체험단이 없어요."
                    : "발표 대기 중인 체험단이 없어요."
                  : emptyText}
              </p>
            </div>
          ) : (
            <ul className={`post-list ${styles.list}`} role="tabpanel" aria-label={`${tabName} ${page + 1}쪽`}>
              {showListHead && (
                // 목록 머리줄: 카드 체크박스와 같은 줄에 '전체 선택'(이 쪽). 일부만 체크되면 중간 상태
                <li className={styles.listHead}>
                  <label className={styles.headCheck}>
                    <span className={styles.check}>
                      <input
                        ref={pageCheckRef}
                        type="checkbox"
                        checked={pageAllSelected}
                        aria-label={`이 쪽 ${selectablePage.length}개 전체 선택`}
                        onChange={() => (pageAllSelected ? unselectPage() : selectPage())}
                      />
                    </span>
                    <span>
                      전체 선택
                      <span className={styles.headHint}>
                        {pageCount > 1 ? ` 이 쪽 ${selectablePage.length}개` : ` ${selectablePage.length}개`}
                      </span>
                    </span>
                  </label>
                  <span className={styles.headActions}>
                    {unselectedAll.length > 0 && selectableAll.length > selectablePage.length && (
                      <button type="button" className="btn small" onClick={selectNextChunk}>
                        {chunkLabel}
                      </button>
                    )}
                    {selected.size > 0 && (
                      <button type="button" className="btn small" onClick={() => setSelected(new Set())}>
                        해제({selected.size})
                      </button>
                    )}
                  </span>
                </li>
              )}
              {visible.map((trial) => (
                <TrialCard
                  key={trial.id}
                  trial={trial}
                  selectable={webApply && !noProfile && TRIAL_APPLICABLE.includes(trial.status)}
                  closed={isApplyClosed(trial, now)}
                  queued={queuedIds.has(trial.id)}
                  lockedReason={applyBusy ? "신청이 진행 중이라 끝나면 고를 수 있어요" : ""}
                  checked={selected.has(trial.id)}
                  onToggle={toggle}
                  onChange={(updated) => replace([updated])}
                  onRemove={(id) => setTrials((current) => (current ?? []).filter((t) => t.id !== id))}
                  onSkipped={(trial, previous) => setSkipped({ trial, previous })}
                  onError={setError}
                  trackSave={trackSave}
                  hasCriteria={criteria}
                  webApply={webApply}
                />
              ))}
            </ul>
          )}

          <TrialPager page={page} pageCount={pageCount} total={ordered.length} label={`${tabName} 쪽 넘기기`} onPage={goPage} />
          </section>

          {webApply && !noProfile && selected.size > 0 && (
            <TrialApplyDock
              ids={selectedIds}
              missingOptions={missingOptions}
              settings={settings}
              beforeStart={waitForOptions}
              isClosed={(id) => {
                const t = list.find((x) => x.id === id);
                return t ? isApplyClosed(t) : false;
              }}
              onClosed={() => setNow(Date.now())}
              applyBusy={applyBusy}
              onStarted={(started) => {
                // 작업을 만들면 체크를 모두 풀고, 상태 줄을 곧바로 다시 읽어 버튼·체크 칸을 끈다
                setSelected(new Set());
                setExecution(started);
                setStripKey((k) => k + 1);
                void load();
              }}
            />
          )}
        </>
      )}
    </main>
  );
}
