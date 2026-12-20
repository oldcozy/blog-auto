import type { ReactNode } from "react";

import { buttonClass } from "./Button";

/**
 * 영상 카드(docs/ui-rules.md "카드 안 순서"): 제목 → (상태·안내) → 보기(재생) → 내려받기 · 지우기 → 주 버튼.
 * 영상이 없으면 "아직 없어요"와 empty(그 카드의 주 버튼 등).
 * folded(12-20): 짝 카드(써봄 영상·뮤즈 영상) 중 고르지 않은 쪽. 영상이 없으면 "제목: 아직 없어요 · foldNote" 한 줄,
 * 있으면 "제목 있음" 한 줄로 접어 두고 펼치면 보기·내려받기·지우기를 그대로 쓴다(주 버튼은 고른 쪽 카드에만).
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
  folded = false,
  foldNote,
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
  /** 고르지 않은 쪽: 한 줄로 접는다 */
  folded?: boolean;
  /** 접힌 카드에 영상이 없을 때 "아직 없어요" 뒤에 붙는 안내 */
  foldNote?: ReactNode;
}) {
  const player = (lazy: boolean) => (
    <>
      <video
        className="video-card-player"
        src={src}
        controls
        playsInline
        preload={lazy ? "none" : "metadata"}
        style={aspect ? { aspectRatio: aspect } : undefined}
      />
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
  );

  if (folded && !src) {
    return (
      <section className="card video-card video-card-folded" aria-labelledby={id}>
        <p className="video-card-line">
          <strong id={id}>{title}</strong>
          <span className="muted">아직 없어요{foldNote ? <> · {foldNote}</> : null}</span>
        </p>
      </section>
    );
  }
  if (folded) {
    return (
      <details className="card video-card video-card-folded">
        <summary>
          <strong id={id}>{title}</strong>
          <span className="muted">있음 · 펼쳐서 보기·내려받기</span>
        </summary>
        {status}
        {player(true)}
        {children}
      </details>
    );
  }
  return (
    <section className="card video-card" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {status}
      {src ? (
        player(false)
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
