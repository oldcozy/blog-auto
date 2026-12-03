"use client";

/**
 * 체험단 화면의 작업 상태를 한 곳에서 읽는다(2026-12-03). 예전에는 상태 줄·고르기·결과 확인·매일 소식이 같은 API를 각자
 * 다시 읽었다(쉴 때 분당 약 22번, 작업 중 약 86번, 작업이 끝나면 목록을 4번 받음). 페이지가 이 훅을 한 번 쓰고 아래로 나눠 준다.
 *
 * 읽는 간격(5초마다 돌면서 때가 된 것만 읽는다):
 * - 신청·고르기·결과 확인·로그인 확인: 그 작업이 진행 중이면 5초, 아니면 20초
 * - 로그인 안내 문구·매일 소식: 60초. 작업 상태가 바뀌면 다음 바퀴에 바로
 * 실패하면 간격을 늘리고, 화면이 다시 보이면 바로 읽는다(lib/poll.ts).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  isCheckActive,
  isNotFound,
  isPickActive,
  loginsApi,
  trialApi,
  type ServiceLoginView,
  type TrialAgentStatus,
  type TrialCheck,
  type TrialCheckState,
  type TrialDaily,
  type TrialExecution,
  type TrialLoginCheckState,
  type TrialPickState,
} from "@/lib/api";
import { usePolling } from "@/lib/poll";

/** 연결기에 넘어갔거나 기다리는 신청 작업 상태(이때는 새로 고르기도 막는다). */
export const EXEC_ACTIVE_STATUSES = ["queued", "starting", "running"];

const TICK_MS = 5000;
const IDLE_MS = 20000;
const SLOW_MS = 60000;
/** 바퀴가 조금 일찍 돌아도 한 바퀴를 더 기다리지 않게. */
const SLACK_MS = 500;

const SOURCES = ["agent", "pick", "check", "login", "logins", "daily"] as const;
type Source = (typeof SOURCES)[number];
const never = (): Record<Source, number> => ({ agent: 0, pick: 0, check: 0, login: 0, logins: 0, daily: 0 });

/** 내용이 같으면 예전 값을 그대로 둔다(같은 응답으로 목록을 다시 그리지 않게). */
function keep<T>(next: T) {
  return (current: T | null): T => (current !== null && JSON.stringify(current) === JSON.stringify(next) ? current : next);
}

export type TrialJobs = {
  /** 신청 작업 상태(/trials/executions). 아직 못 읽었으면 null. */
  agent: TrialAgentStatus | null;
  pick: TrialPickState | null;
  check: TrialCheckState | null;
  /** 예전 서버(결과 확인 API 없음). */
  checkUnsupported: boolean;
  login: TrialLoginCheckState | null;
  /** 무신사 로그인 안내(멈춘 작업·다시 로그인하는 방법 문구). */
  musinsa: ServiceLoginView | null;
  daily: TrialDaily | null;
  /** 예전 서버(매일 소식 API 없음). */
  dailyMissing: boolean;
  /** PC 실행기 연결 상태. 신청 상태를 먼저 쓰고, 아직 없으면 고르기 상태. 둘 다 없으면 null(확인 중). */
  runner: { enabled: boolean; connected: boolean } | null;
  /** 체험단 잠시 멈춤(서버 TRIALS_PAUSED). 신청 상태(/trials/executions)의 paused 하나만 본다. 못 읽었으면 false. */
  paused: boolean;
  /** 기다리지 않고 전부 다시 읽는다. */
  refresh: () => void;
  /** 내가 방금 바꾼 작업을 바로 반영한다(다음 읽기를 기다리지 않게). */
  setExecution: (execution: TrialExecution) => void;
  setPickState: (update: (current: TrialPickState) => TrialPickState) => void;
  setCheck: (check: TrialCheck) => void;
};

type Options = {
  /** false면 읽지 않는다(예전 서버). */
  enabled?: boolean;
  /** 작업이 바뀌었을 때(시작·끝남·중단) 한 번. 목록을 다시 읽는 데 쓴다. */
  onChanged?: () => void;
  /** 바뀌면 매일 소식을 다음 바퀴에 다시 읽는다(후보 수·자동 고르기 설정). undefined에서 처음 정해질 때는 읽지 않는다. */
  dailyKey?: string;
};

export function useTrialJobs({ enabled = true, onChanged, dailyKey }: Options = {}): TrialJobs {
  const [agent, setAgent] = useState<TrialAgentStatus | null>(null);
  const [agentFailed, setAgentFailed] = useState(false);
  const [pick, setPick] = useState<TrialPickState | null>(null);
  const [check, setCheckState] = useState<TrialCheckState | null>(null);
  const [checkUnsupported, setCheckUnsupported] = useState(false);
  const [login, setLogin] = useState<TrialLoginCheckState | null>(null);
  const [musinsa, setMusinsa] = useState<ServiceLoginView | null>(null);
  const [daily, setDaily] = useState<TrialDaily | null>(null);
  const [dailyMissing, setDailyMissing] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [nonce, setNonce] = useState(0);

  const readAt = useRef(never());
  const gone = useRef<Partial<Record<Source, boolean>>>({});
  const view = useRef({ agent, pick, check, login });
  const changedRef = useRef(onChanged);
  useEffect(() => {
    view.current = { agent, pick, check, login };
    changedRef.current = onChanged;
  });

  usePolling(
    async (live) => {
      const now = Date.now();
      const current = view.current;
      const every: Record<Source, number> = {
        agent: EXEC_ACTIVE_STATUSES.includes(current.agent?.execution?.status ?? "") ? TICK_MS : IDLE_MS,
        pick: isPickActive(current.pick?.pick) ? TICK_MS : IDLE_MS,
        check: isCheckActive(current.check?.check) ? TICK_MS : IDLE_MS,
        login: isCheckActive(current.login?.check) ? TICK_MS : IDLE_MS,
        logins: SLOW_MS,
        daily: SLOW_MS,
      };
      const due = SOURCES.filter((source) => !gone.current[source] && now - readAt.current[source] >= every[source] - SLACK_MS);
      if (!due.length) return true;
      const read: Record<Source, () => Promise<unknown>> = {
        agent: () => trialApi.agentStatus(),
        pick: () => trialApi.pickState(),
        check: () => trialApi.checkState(),
        login: () => trialApi.loginCheckState(),
        logins: () => loginsApi.list(),
        daily: () => trialApi.daily(7),
      };
      const results = await Promise.allSettled(due.map((source) => read[source]()));
      if (!live()) return false;
      let failed = 0;
      results.forEach((result, index) => {
        const source = due[index];
        // 실패해도 읽은 것으로 친다: 한 API만 계속 실패할 때 5초마다 두드리지 않고 제 간격으로 다시 읽는다
        readAt.current[source] = now;
        if (result.status === "rejected") {
          failed += 1;
          if (source === "agent") setAgentFailed(true);
          // 고르기 상태를 못 읽으면 연결 안 됨으로 보인다(고르기 버튼을 끈다)
          if (source === "pick") setPick((state) => (state?.connected ? { ...state, connected: false } : state));
          if (source === "check" && isNotFound(result.reason)) {
            gone.current.check = true;
            setCheckUnsupported(true);
          }
          if (source === "daily" && isNotFound(result.reason)) {
            gone.current.daily = true;
            setDailyMissing(true);
          }
          return;
        }
        if (source === "agent") {
          setAgent(keep(result.value as TrialAgentStatus));
          setAgentFailed(false);
        } else if (source === "pick") setPick(keep(result.value as TrialPickState));
        else if (source === "check") setCheckState(keep(result.value as TrialCheckState));
        else if (source === "login") setLogin(keep(result.value as TrialLoginCheckState));
        else if (source === "daily") setDaily(keep(result.value as TrialDaily));
        else {
          const items = (result.value as { items: ServiceLoginView[] }).items;
          setMusinsa(keep(items.find((item) => item.service === "musinsa") ?? null));
        }
      });
      if (failed < due.length) setLoaded(true);
      if (failed === due.length) throw new Error("체험단 상태를 읽지 못했어요"); // 던져야 간격이 늘어난다
      return true;
    },
    TICK_MS,
    { enabled, key: nonce },
  );

  // 작업이 바뀌면(시작·끝남·중단) 목록을 한 번 다시 읽고, 로그인 안내·매일 소식을 다음 바퀴에 다시 읽는다
  const job = agent?.execution;
  const signature = loaded
    ? [
        `${job?.id}:${job?.status}`,
        `${pick?.pick?.id}:${pick?.pick?.status}`,
        `${check?.check?.id}:${check?.check?.status}`,
        `${login?.state}:${login?.check?.id}:${login?.check?.status}`,
      ].join("|")
    : "";
  const lastSignature = useRef("");
  useEffect(() => {
    if (!signature) return;
    if (lastSignature.current && lastSignature.current !== signature) {
      readAt.current.logins = 0;
      readAt.current.daily = 0;
      changedRef.current?.();
    }
    lastSignature.current = signature;
  }, [signature]);

  const lastDailyKey = useRef(dailyKey);
  useEffect(() => {
    if (lastDailyKey.current !== undefined && lastDailyKey.current !== dailyKey) readAt.current.daily = 0;
    lastDailyKey.current = dailyKey;
  }, [dailyKey]);

  const refresh = useCallback(() => {
    readAt.current = never();
    setNonce((value) => value + 1);
  }, []);
  const setExecution = useCallback(
    (execution: TrialExecution) => setAgent((state) => (state ? { ...state, execution } : state)),
    [],
  );
  const setPickState = useCallback(
    (update: (current: TrialPickState) => TrialPickState) => setPick((state) => (state ? update(state) : state)),
    [],
  );
  const setCheck = useCallback(
    (next: TrialCheck) => setCheckState((state) => (state ? { ...state, check: next } : state)),
    [],
  );

  // 신청 상태를 못 읽으면 예전처럼 '연결 안 됨'으로 보인다
  const runnerEnabled = agentFailed ? true : agent ? agent.enabled : pick ? pick.enabled : null;
  const runnerConnected = agentFailed ? false : agent ? agent.connected : Boolean(pick?.connected);
  const runner = useMemo(
    () => (runnerEnabled === null ? null : { enabled: runnerEnabled, connected: runnerConnected }),
    [runnerEnabled, runnerConnected],
  );

  const paused = Boolean(agent?.paused);

  return useMemo(
    () => ({
      agent, pick, check, checkUnsupported, login, musinsa, daily, dailyMissing, runner, paused,
      refresh, setExecution, setPickState, setCheck,
    }),
    [agent, pick, check, checkUnsupported, login, musinsa, daily, dailyMissing, runner, paused, refresh, setExecution, setPickState, setCheck],
  );
}
