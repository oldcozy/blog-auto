import { WorkerNotice, workerStuck } from "@/components/WorkerNotice";
import type { Collection, WorkerStatus } from "@/lib/api";

import css from "./editor.module.css";

const SLOW_MINUTES = 3;

/** AI가 문구를 쓰는 중(대기·작성 중)일 때의 안내와 'AI 없이 직접 쓰기'·'작성 취소'. */
export function WorkingPanel({
  collection,
  worker,
  now,
  loadError,
  readOnly,
  codexLost,
  busy,
  onWriteManually,
  onCancel,
}: {
  collection: Collection;
  worker: WorkerStatus | null;
  now: number;
  loadError: string;
  readOnly: boolean;
  codexLost: boolean;
  busy: boolean;
  onWriteManually: () => void;
  onCancel: () => void;
}) {
  const minutes = Math.max(0, Math.floor((now - Date.parse(collection.updated_at)) / 60000));
  const slow = minutes >= SLOW_MINUTES;
  const stuck = workerStuck(worker);
  return (
    <section className="card" aria-live="polite">
      <h2>{collection.status === "queued" ? "차례를 기다리고 있어요" : "AI가 카드 문구와 캡션을 쓰고 있어요"}</h2>
      <p className="card-sub">
        보통 1분 안에 끝나요. 이 화면은 자동으로 바뀌니 다른 일을 하다 와도 돼요.{" "}
        <b>{minutes < 1 ? "방금 시작" : `${minutes}분째`}</b>
      </p>
      {collection.status === "queued" && collection.error && (
        <p className="notice warn">문구 쓰기가 잠시 멈춰 있어요: {collection.error}</p>
      )}
      {loadError && (
        <p className="muted small" role="status">
          연결이 잠깐 끊겼어요. 다시 연결하는 중…
        </p>
      )}
      <WorkerNotice worker={worker} />
      {slow && !stuck && <p className="notice warn">평소보다 오래 걸려요. 조금 더 기다리거나 취소할 수 있어요.</p>}
      {!readOnly && (slow || stuck || codexLost || (collection.status === "queued" && collection.error)) && (
        <>
          <div className="actions" style={{ marginBottom: 4 }}>
            <button className="btn primary grow" disabled={busy} onClick={onWriteManually}>
              AI 없이 직접 쓰기
            </button>
            <button className="btn grow" disabled={busy} onClick={onCancel}>
              작성 취소
            </button>
          </div>
          <p className="muted small" style={{ marginBottom: 12 }}>
            {collection.cards?.items?.length
              ? "지금 문구를 그대로 두고 바로 고칠 수 있게 해요."
              : "빈 문구로 시작해요. 가게 이름·동네·별점은 글에 적은 값이 카드에 들어가요."}
          </p>
        </>
      )}
      <ol className={css.storeChips}>
        {collection.items.map((item) => (
          <li key={item.post_id}>
            {item.photos[0] && (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={item.photos[0].url} alt="" />
            )}
            <span>{item.store_name || item.place}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}

/** 문구 만들기에 실패했을 때: 다시 시도 또는 AI 없이 직접 쓰기. */
export function FailedPanel({
  collection,
  readOnly,
  busy,
  onRetry,
  onWriteManually,
}: {
  collection: Collection;
  readOnly: boolean;
  busy: boolean;
  onRetry: () => void;
  onWriteManually: () => void;
}) {
  return (
    <section className="card">
      <h2>카드 문구를 만들지 못했어요</h2>
      <p className="notice error">{collection.error || "알 수 없는 이유로 멈췄어요."}</p>
      {!readOnly && (
        <div className="actions">
          <button className="btn primary grow" disabled={busy} onClick={onRetry}>
            다시 시도
          </button>
          <button className="btn grow" disabled={busy} onClick={onWriteManually}>
            AI 없이 직접 쓰기
          </button>
        </div>
      )}
    </section>
  );
}
