import type { WorkerStatus } from "@/lib/api";

/** 워커 때문에 지금 글이 진행되지 않는 상태인지. 상태를 모르면 false. */
export const workerStuck = (worker: WorkerStatus | null) => !!worker && (!worker.alive || worker.state === "paused");

/** 워커가 꺼져 있거나 쉬고 있을 때만 안내를 보인다. 정상이거나 상태를 모르면 아무것도 안 보인다. */
export function WorkerNotice({ worker }: { worker: WorkerStatus | null }) {
  if (!worker || !workerStuck(worker)) return null;
  return (
    <p className="notice warn" role="status">
      {!worker.alive
        ? "글을 쓰는 프로그램(워커)이 꺼져 있어요. 서버에서 확인이 필요해요."
        : worker.message || "글 쓰기가 잠시 멈춰 있어요."}
    </p>
  );
}
