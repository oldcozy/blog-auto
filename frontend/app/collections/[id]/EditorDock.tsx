import type { ReactNode } from "react";

import { DockBar } from "@/components/ui/DockBar";

/** 주요 동작: 휴대폰에서 아래에 붙는다. 고친 게 있으면 버리기·저장, 없으면 카드 만들기 또는 올림 완료. */
export function EditorDock({
  error,
  dirty,
  busy,
  locked,
  rendering,
  hasCards,
  cardsReady,
  onDiscard,
  onSave,
  onMakeCards,
  onPublish,
}: {
  error?: ReactNode;
  dirty: boolean;
  busy: boolean;
  locked: boolean;
  rendering: boolean;
  hasCards: boolean;
  cardsReady: boolean;
  onDiscard: () => void;
  onSave: () => void;
  onMakeCards: () => void;
  onPublish: () => void;
}) {
  if (dirty) {
    return (
      <DockBar error={error}>
        <button className="btn" disabled={locked} onClick={onDiscard}>
          버리기
        </button>
        <button className="btn primary" disabled={locked} onClick={onSave}>
          {busy ? "저장 중…" : "저장"}
        </button>
      </DockBar>
    );
  }
  return (
    <DockBar error={error}>
      {cardsReady ? (
        <>
          <a className="btn" href="#insta-steps">
            올리는 순서
          </a>
          <button className="btn primary" disabled={locked} onClick={onPublish}>
            인스타에 올렸어요
          </button>
        </>
      ) : (
        <button className="btn primary" disabled={locked} onClick={onMakeCards}>
          {rendering ? "카드 만드는 중…" : hasCards ? "카드 다시 만들기" : "카드 만들기"}
        </button>
      )}
    </DockBar>
  );
}
