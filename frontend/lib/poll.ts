/**
 * 주기적으로 다시 읽기.
 * - tick이 true를 돌려주면 baseMs 뒤에 다시, false면 멈춘다.
 * - tick이 실패하면(네트워크 끊김 등) 간격을 두 배씩 늘려(최대 maxMs) 계속 다시 시도한다.
 * - 화면이 다시 보이거나(휴대폰 잠금 해제, 앱 전환) 인터넷이 다시 연결되면 기다리지 않고 바로 다시 읽는다.
 * 돌려주는 함수를 부르면 멈추고 정리한다(언마운트 때).
 */
export function startPolling(tick: () => Promise<boolean>, baseMs: number, maxMs = 30000): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false; // 정리됨
  let finished = false; // tick이 false를 돌려줘 더 읽을 필요 없음
  let running = false;
  let delay = baseMs;

  const schedule = (ms: number) => {
    clearTimeout(timer);
    if (!stopped && !finished) timer = setTimeout(run, ms);
  };

  const run = async () => {
    if (stopped || running) return;
    running = true;
    clearTimeout(timer);
    try {
      const again = await tick();
      delay = baseMs;
      if (!again) finished = true;
    } catch {
      delay = Math.min(delay * 2, maxMs);
    } finally {
      running = false;
    }
    schedule(delay);
  };

  const wake = () => {
    if (document.visibilityState === "visible" && !finished) run();
  };

  document.addEventListener("visibilitychange", wake);
  window.addEventListener("online", wake);
  run();

  return () => {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", wake);
    window.removeEventListener("online", wake);
  };
}
