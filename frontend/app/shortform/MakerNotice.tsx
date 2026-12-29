import { workerStuck } from "@/components/WorkerNotice";
import type { WorkerStatus } from "@/lib/api";

/** 숏폼을 만드는 프로그램이 꺼져 있거나 쉬고 있을 때만 알린다(#205: 공용 WorkerNotice는 "글을 쓰는 프로그램(워커)"이라고 말한다). */
export function MakerNotice({ worker }: { worker: WorkerStatus | null }) {
  if (!worker || !workerStuck(worker)) return null;
  return (
    <p className="notice warn" role="status">
      {!worker.alive ? "숏폼을 만드는 프로그램이 꺼져 있어요. 서버에서 확인이 필요해요." : worker.message || "숏폼 만들기가 잠시 멈춰 있어요."}
    </p>
  );
}
