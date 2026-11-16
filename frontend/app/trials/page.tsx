"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { TrialApplyPanel } from "@/components/TrialApplyPanel";
import { TrialCard } from "@/components/TrialCard";
import { TrialTools, type ToolPanel } from "@/components/TrialTools";
import styles from "@/components/Trials.module.css";
import {
  isNotFound,
  TRIAL_APPLICABLE,
  TRIAL_APPLY_LIMIT,
  trialApi,
  type Trial,
  type TrialSettings,
  type TrialStatus,
} from "@/lib/api";
import { readJson, removeKey, writeJson } from "@/lib/storage";

const TAB_KEY = "blog-auto:trials-tab";
/** 마지막으로 만든 지시문(새로 고침해도 다시 볼 수 있게). 편의 기능이라 못 쓰면 그만이다. */
const APPLY_KEY = "blog-auto:trials-apply";

type TabId = "new" | "planned" | "applied" | "after";

const TABS: { id: TabId; label: string; statuses: TrialStatus[]; empty: string }[] = [
  { id: "new", label: "새로 올라옴", statuses: ["new"], empty: "새로 올라온 체험단이 없어요." },
  { id: "planned", label: "신청 예정", statuses: ["planned"], empty: "신청 예정인 체험단이 없어요. 새로 올라옴에서 ⋯ → 신청 예정으로 옮겨 보세요." },
  { id: "applied", label: "신청함", statuses: ["applying", "applied", "failed"], empty: "아직 신청한 체험단이 없어요." },
  {
    id: "after",
    label: "선정 이후",
    statuses: ["selected", "not_selected", "received", "posted"],
    empty: "선정 결과가 나온 체험단이 없어요. 신청함 탭에서 선정/미선정을 표시하면 여기로 와요.",
  },
];

type ApplyState = { instruction: string; ids: number[] };

export default function TrialsPage() {
  const [trials, setTrials] = useState<Trial[] | null>(null);
  const [settings, setSettings] = useState<TrialSettings | null>(null);
  const [error, setError] = useState("");
  const [unsupported, setUnsupported] = useState(false);
  const [tab, setTab] = useState<TabId>("new");
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [panel, setPanel] = useState<ToolPanel>("");
  const [applying, setApplying] = useState(false);
  const [apply, setApply] = useState<ApplyState | null>(null);
  const [skipped, setSkipped] = useState<{ trial: Trial; previous: TrialStatus } | null>(null);
  const pendingSaves = useRef(new Set<Promise<unknown>>());

  const load = useCallback(async () => {
    try {
      const data = await trialApi.listTrials();
      setTrials(data);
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
    const savedTab = readJson<TabId>(TAB_KEY);
    if (savedTab && TABS.some((t) => t.id === savedTab)) setTab(savedTab);
    const savedApply = readJson<ApplyState>(APPLY_KEY);
    if (savedApply?.instruction && Array.isArray(savedApply.ids)) setApply(savedApply);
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

  function choose(id: TabId) {
    setTab(id);
    writeJson(TAB_KEY, id);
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

  async function applySelected() {
    const ids = [...selected];
    if (ids.length === 0 || ids.length > TRIAL_APPLY_LIMIT) return;
    setApplying(true);
    setError("");
    try {
      // 옵션 칸을 고친 직후 눌렀으면 저장이 끝난 뒤 신청한다
      await Promise.allSettled([...pendingSaves.current]);
      const result = await trialApi.applyTrials(ids);
      replace(result.trials);
      const state = { instruction: result.instruction, ids: result.trials.map((t) => t.id) };
      setApply(state);
      writeJson(APPLY_KEY, state);
      setSelected(new Set());
      setPanel("");
      window.scrollTo({ top: 0 });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setApplying(false);
    }
  }

  function closeApply() {
    setApply(null);
    removeKey(APPLY_KEY);
    choose("applied");
    window.scrollTo({ top: 0 });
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

  const list = trials ?? [];
  const current = TABS.find((t) => t.id === tab) ?? TABS[0];
  const count = (statuses: TrialStatus[]) => list.filter((t) => statuses.includes(t.status)).length;
  const shown = list.filter((t) => current.statuses.includes(t.status));
  const defaultOptions = settings?.default_options ?? "";
  const tabHasSelectable = shown.some((t) => TRIAL_APPLICABLE.includes(t.status));
  const overLimit = selected.size > TRIAL_APPLY_LIMIT;

  if (apply) {
    const applyTrials = apply.ids
      .map((id) => list.find((t) => t.id === id))
      .filter((t): t is Trial => Boolean(t));
    return (
      <main>
        <div className="page-head">
          <h1>일괄 신청</h1>
          <p className="page-lead">지시문을 Aside에 넘겨 신청하고, 끝나면 결과를 기록해요.</p>
        </div>
        {error && <p className="notice error">{error}</p>}
        <TrialApplyPanel instruction={apply.instruction} trials={applyTrials} onUpdated={replace} onClose={closeApply} />
      </main>
    );
  }

  return (
    <main>
      <div className="page-head">
        <h1>체험단</h1>
        <p className="page-lead">신청할 체험단을 골라 옵션을 적고, 한 번에 신청 지시문을 만들어요. 신청은 Aside가 해요.</p>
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
            choose("new");
          }}
          onRefreshed={load}
        />
      )}

      {error && <p className="notice error">{error}</p>}
      {skipped && (
        <div className="notice notice-row" role="status">
          <p>&apos;{skipped.trial.title}&apos;을(를) 관심 없음으로 뺐어요.</p>
          <button type="button" className="link-btn" onClick={undoSkip}>
            되돌리기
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
              신청하고 싶은 체험단 페이지 주소를
              <br />
              &apos;링크로 추가&apos;로 넣어 주세요.
            </p>
            {panel !== "add" && (
              <button type="button" className="btn primary" onClick={() => setPanel("add")}>
                + 링크로 추가
              </button>
            )}
          </div>
        </div>
      )}

      {trials && trials.length > 0 && (
        <>
          <div className="tabs" role="tablist" aria-label="상태별 보기">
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
                <span className="count">{count(t.statuses)}</span>
              </button>
            ))}
          </div>
          {shown.length === 0 ? (
            <div className="post-list">
              <p className="empty" style={{ margin: 0 }}>
                {current.empty}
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

          {(tabHasSelectable || selected.size > 0) && (
            <div className="dock">
              <div className={styles.dockInner}>
                <button
                  type="button"
                  className="btn primary"
                  disabled={applying || selected.size === 0 || overLimit}
                  onClick={applySelected}
                >
                  {applying ? "지시문 만드는 중…" : selected.size > 0 ? `선택한 ${selected.size}개 일괄 신청` : "신청할 체험단을 체크하세요"}
                </button>
                {overLimit ? (
                  <p className={`${styles.dockNote} ${styles.warn}`}>한 번에 {TRIAL_APPLY_LIMIT}개까지 신청할 수 있어요.</p>
                ) : (
                  selected.size > 0 && <p className={styles.dockNote}>신청 지시문을 만들어요. 실제 신청은 Aside에서 해요.</p>
                )}
              </div>
            </div>
          )}
        </>
      )}
    </main>
  );
}
