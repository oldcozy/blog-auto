import { useState } from "react";

/** 올림 완료 안내와 '올림 취소'(확인 한 번 더). */
export function PublishedNotice({ busy, onUnpublish }: { busy: boolean; onUnpublish: () => Promise<boolean> }) {
  const [confirming, setConfirming] = useState(false);
  return (
    <div className="notice ok">
      <p>
        인스타에 올린 카드뉴스예요. 문구 고치기와 카드 다시 만들기는 잠겨 있어요. 카드 저장·공유와 캡션 복사는 아래에서 그대로 할 수 있어요.
      </p>
      {confirming ? (
        <>
          <p style={{ marginTop: 6 }}>
            우리 앱에서만 &quot;완성&quot;으로 돌아가 다시 고칠 수 있어요. 인스타에 올린 게시물은 그대로 있으니 필요하면 인스타에서 직접 지워 주세요.
          </p>
          <div className="actions">
            <button
              type="button"
              className="btn primary grow"
              disabled={busy}
              onClick={async () => {
                if (await onUnpublish()) setConfirming(false);
              }}
            >
              올리기 전으로 되돌리기
            </button>
            <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirming(false)}>
              그대로 두기
            </button>
          </div>
        </>
      ) : (
        <div className="actions">
          <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirming(true)}>
            올림 취소
          </button>
        </div>
      )}
    </div>
  );
}
