import type { ReactNode } from "react";

import { buttonClass } from "./Button";

/**
 * 영상 카드(docs/ui-rules.md "카드 안 순서"): 제목 → (상태·안내) → 보기(재생) → 내려받기 · 지우기 → 주 버튼.
 * 써봄 영상·뮤즈 영상이 같은 모양으로 나란히 놓인다. 영상이 없으면 "아직 없어요"와 empty(그 카드의 주 버튼 등).
 */
export function VideoCard({
  id,
  title,
  src,
  aspect,
  meta,
  downloadHref,
  remove,
  status,
  empty,
  children,
}: {
  id: string;
  title: string;
  /** 재생할 영상 주소. 비면 "아직 없어요" */
  src: string;
  /** 영상 비율(예: "1080 / 1920"). 기본 9 / 16 */
  aspect?: string;
  /** 영상 아래 작은 글(길이·크기) */
  meta?: string;
  downloadHref?: string;
  /** 지우기 버튼(ConfirmButton). 지울 수 없는 사람에게는 넘기지 않는다 */
  remove?: ReactNode;
  /** 제목 아래 상태·안내(배지, 예전 영상 안내 등) */
  status?: ReactNode;
  /** 영상이 없을 때 "아직 없어요" 아래(주 버튼 등) */
  empty?: ReactNode;
  /** 영상 줄 아래(뮤즈 메모, 주 버튼 등) */
  children?: ReactNode;
}) {
  return (
    <section className="card video-card" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {status}
      {src ? (
        <>
          <video className="video-card-player" src={src} controls playsInline preload="metadata" style={aspect ? { aspectRatio: aspect } : undefined} />
          {meta && <p className="muted small video-card-meta">{meta}</p>}
          {(downloadHref || remove) && (
            <div className="actions">
              {downloadHref && (
                <a className={buttonClass("secondary", { small: true })} href={downloadHref} download>
                  내려받기
                </a>
              )}
              {remove}
            </div>
          )}
        </>
      ) : (
        <>
          <p className="card-sub">아직 없어요.</p>
          {empty}
        </>
      )}
      {children}
    </section>
  );
}
