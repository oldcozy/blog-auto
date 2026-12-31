import type { ReactNode } from "react";

import css from "./DockBar.module.css";

/**
 * 화면 아래 띠(.dock). 누른 일이 실패하면 까닭(error)을 버튼 바로 위에 보여, 스크롤하지 않아도 보이게 한다(#237).
 * 버튼(children)이 없어도 error가 있으면 띠를 띄운다. 둘 다 없으면 아무것도 그리지 않는다.
 */
export function DockBar({ error, children }: { error?: ReactNode; children?: ReactNode }) {
  if (!error && !children) return null;
  return (
    <div className={`dock ${css.bar}`}>
      {error ? (
        <div className={`notice error ${css.error}`} role="alert">
          {error}
        </div>
      ) : null}
      {children}
    </div>
  );
}

/** 409(다른 곳에서 먼저 고침)는 새로 불러오기 버튼이 화면 위 안내에 있어, 아래 띠에는 까닭과 그리 가는 길을 둔다. */
export function ConflictNote({ message }: { message: string }) {
  return (
    <>
      {message}{" "}
      <button type="button" className="link-btn" onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })}>
        새로 불러오기 안내 보기
      </button>
    </>
  );
}
