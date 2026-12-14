import { useEffect, useRef } from "react";

/**
 * 주기적으로 다시 읽기.
 * - tick이 true를 돌려주면 baseMs 뒤에 다시, false면 멈춘다.
 * - tick이 실패하면(네트워크 끊김 등) 간격을 두 배씩 늘려(최대 maxMs) 계속 다시 시도한다.
 * - 숨긴 탭(document.hidden)에서는 읽지 않고, 화면이 다시 보이거나(휴대폰 잠금 해제, 앱 전환) 창으로 돌아오거나(focus) 인터넷이 다시 연결되면 기다리지 않고 바로 다시 읽는다.
 * 돌려주는 함수를 부르면 멈추고 정리한다(언마운트 때).
 */
export function startPolling(tick: () => Promise<boolean>, baseMs: number, maxMs = 30000): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false; // 정리됨
  let finished = false; // tick이 false를 돌려줘 더 읽을 필요 없음
  let running = false;
  let delay = baseMs;
  let lastRun = 0; // 화면 복귀(visibilitychange·focus가 같이 울림)에 두 번 읽지 않게

  const schedule = (ms: number) => {
    clearTimeout(timer);
    if (!stopped && !finished) timer = setTimeout(run, ms);
  };

  const run = async () => {
    if (stopped || running) return;
    // 숨긴 탭에서는 읽지 않는다(노트북 부담). 다시 보이면 wake가 바로 읽는다.
    if (document.hidden) {
      clearTimeout(timer);
      return;
    }
    running = true;
    lastRun = Date.now();
    clearTimeout(timer);
    try {
      const again = await tick();
      delay = baseMs;
      if (!again) finished = true;
    } catch {
      delay = Math.min(delay * 2, Math.max(maxMs, baseMs)); // maxMs가 baseMs보다 작아도 오류 때 더 자주 읽지 않게
    } finally {
      running = false;
    }
    schedule(delay);
  };

  const wake = () => {
    if (document.visibilityState === "visible" && !finished && Date.now() - lastRun > 2000) run();
  };

  document.addEventListener("visibilitychange", wake);
  window.addEventListener("focus", wake);
  window.addEventListener("online", wake);
  run();

  return () => {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", wake);
    window.removeEventListener("focus", wake);
    window.removeEventListener("online", wake);
  };
}

/**
 * startPolling을 컴포넌트에서 쓰는 훅(요청 겹침 방지, 실패하면 간격 늘리기, 화면이 다시 보이면 바로 읽기).
 *
 *   usePolling(
 *     async (live) => {
 *       const data = await api.getSomething(id); // 실패는 잡지 말고 던진다(던져야 간격이 늘어난다)
 *       if (!live()) return false;               // 그사이 정리됐으면(언마운트, 대상 바뀜) 상태를 건드리지 않는다
 *       setData(data);
 *       return data.status === "running";        // true면 baseMs 뒤에 다시, false면 멈춤
 *     },
 *     3000,
 *     { enabled: pending, key: id },
 *   );
 *
 * - 켜지면(enabled가 true가 되거나 key가 바뀌면) 기다리지 않고 바로 한 번 읽는다.
 * - tick은 매번 가장 최근 렌더의 것을 부른다(useCallback으로 감쌀 필요 없음).
 * - 멈춘 뒤 다시 돌리려면 enabled나 key를 바꾼다.
 */
export function usePolling(
  tick: (live: () => boolean) => Promise<boolean>,
  baseMs: number,
  options: { enabled?: boolean; key?: unknown; maxMs?: number } = {},
): void {
  const { enabled = true, key, maxMs } = options;
  const latest = useRef(tick);
  useEffect(() => {
    latest.current = tick;
  });
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    const stop = startPolling(() => latest.current(() => live), baseMs, maxMs);
    return () => {
      live = false;
      stop();
    };
  }, [enabled, key, baseMs, maxMs]);
}
