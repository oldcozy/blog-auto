import { useState } from "react";

/** AI에게 처음부터 다시 쓰기(확인 한 번 더). */
export function RegenerateSection({
  dirty,
  busy,
  locked,
  onRegenerate,
}: {
  dirty: boolean;
  busy: boolean;
  locked: boolean;
  onRegenerate: () => Promise<boolean>;
}) {
  const [confirming, setConfirming] = useState(false);
  return (
    <section className="card" aria-labelledby="regen-heading">
      <h2 id="regen-heading">AI에게 처음부터 다시 쓰기</h2>
      <p className="card-sub">카드 문구와 캡션, 해시태그를 AI가 새로 써요. 가게 순서와 고른 사진은 그대로예요.</p>
      {confirming ? (
        <div className="confirm" role="alert">
          <p>지금 문구와 캡션은 사라지고 되돌릴 수 없어요.{dirty ? " 저장하지 않은 수정도 사라져요." : ""}</p>
          <div className="actions">
            <button
              className="btn danger solid grow"
              disabled={busy}
              onClick={async () => {
                if (await onRegenerate()) setConfirming(false);
              }}
            >
              다시 쓰기
            </button>
            <button className="btn grow" disabled={busy} onClick={() => setConfirming(false)}>
              그만두기
            </button>
          </div>
        </div>
      ) : (
        <div className="actions" style={{ marginTop: 0 }}>
          <button className="btn grow" disabled={locked} onClick={() => setConfirming(true)}>
            다시 쓰기
          </button>
        </div>
      )}
    </section>
  );
}

/** 카드뉴스 지우기(확인 한 번 더). */
export function DeleteSection({ busy, locked, onRemove }: { busy: boolean; locked: boolean; onRemove: () => void }) {
  const [confirming, setConfirming] = useState(false);
  return (
    <div style={{ marginTop: 24 }}>
      {confirming ? (
        <div className="confirm" role="alert">
          <p>이 카드뉴스와 만든 카드를 지워요. 묶었던 글은 그대로 남아요.</p>
          <div className="actions">
            <button className="btn danger solid grow" disabled={busy} onClick={onRemove}>
              삭제하기
            </button>
            <button className="btn grow" disabled={busy} onClick={() => setConfirming(false)}>
              그만두기
            </button>
          </div>
        </div>
      ) : (
        <button type="button" className="link-btn danger" disabled={locked} onClick={() => setConfirming(true)}>
          이 카드뉴스 삭제
        </button>
      )}
    </div>
  );
}
