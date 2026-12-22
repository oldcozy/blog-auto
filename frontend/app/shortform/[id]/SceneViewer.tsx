"use client";

import { useEffect, useRef } from "react";

import css from "./SceneViewer.module.css";

/** 크게 볼 장면 하나: 번호, 파일 주소, 영상 조각인지, 찍는 방식(샷) 이름. */
export type ViewerItem = { n: number; src: string; video: boolean; shot: string };

const SWIPE_PX = 50;

/** 정리 함수가 스스로 되돌린 기록(history.back)이 일으킬 popstate 수: 그 popstate는 닫기로 보지 않는다(StrictMode에서 다시 마운트돼도). */
let selfBacks = 0;

/**
 * 장면 그림·영상 조각 크게 보기(이슈 #110 [메인]). 화면 가득 9:16 원본 비율 그대로, 영상 조각은 크게 재생한다.
 * 위에 "장면 3/12"와 찍는 방식. 좌우로 넘기기(스와이프·화살표 버튼·←→ 키). 닫기: 바깥 누르기·✕·Esc·휴대폰 뒤로가기.
 * 뒤로가기로 닫히게 열 때 기록을 하나 넣고, ✕·Esc·바깥으로 닫을 때는 그 기록을 되돌린다(페이지를 떠나지 않게).
 */
export function SceneViewer({ items, index, total, onIndex, onClose }: {
  items: ViewerItem[];
  /** items 안의 지금 위치 */
  index: number;
  /** 한 편의 장면 수("장면 3/12"의 12) */
  total: number;
  onIndex: (index: number) => void;
  onClose: () => void;
}) {
  const item = items[index];
  const touch = useRef<{ x: number; y: number } | null>(null);
  const pushed = useRef(false);
  const closeRef = useRef<HTMLButtonElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const go = (step: number) => {
    const next = index + step;
    if (next >= 0 && next < items.length) onIndex(next);
  };
  const goRef = useRef(go);
  goRef.current = go;

  /** ✕·Esc·바깥: 넣어 둔 기록을 되돌리면 popstate가 닫는다. 기록을 못 넣었으면 바로 닫는다. */
  const close = () => {
    if (pushed.current) window.history.back();
    else onCloseRef.current();
  };
  const closeFn = useRef(close);
  closeFn.current = close;

  useEffect(() => {
    try {
      window.history.pushState({ sceneViewer: true }, "");
      pushed.current = true;
    } catch {
      pushed.current = false;
    }
    const onPop = () => {
      if (selfBacks > 0) {
        selfBacks -= 1;
        return;
      }
      pushed.current = false;
      onCloseRef.current();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeFn.current();
      else if (e.key === "ArrowLeft") goRef.current(-1);
      else if (e.key === "ArrowRight") goRef.current(1);
    };
    window.addEventListener("popstate", onPop);
    window.addEventListener("keydown", onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const before = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    return () => {
      window.removeEventListener("popstate", onPop);
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      before?.focus?.();
      // onClose 없이 사라지면(viewIndex가 -1이 되는 등) 넣어 둔 기록이 남지 않게 되돌린다
      if (pushed.current) {
        pushed.current = false;
        selfBacks += 1;
        window.history.back();
      }
    };
  }, []);

  if (!item) return null;
  const label = `장면 ${item.n}/${total}`;

  return (
    <div
      className={css.backdrop}
      role="dialog"
      aria-modal="true"
      aria-label={`${label} 크게 보기`}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
      onTouchStart={(e) => {
        // 영상 조각 재생 막대를 끌 때 장면이 넘어가지 않게: video 위에서 시작한 터치는 스와이프로 보지 않는다
        if (e.target instanceof Element && e.target.closest("video")) {
          touch.current = null;
          return;
        }
        const t = e.touches[0];
        touch.current = t ? { x: t.clientX, y: t.clientY } : null;
      }}
      onTouchEnd={(e) => {
        const start = touch.current;
        const t = e.changedTouches[0];
        touch.current = null;
        if (!start || !t) return;
        const dx = t.clientX - start.x;
        if (Math.abs(dx) >= SWIPE_PX && Math.abs(dx) > Math.abs(t.clientY - start.y)) go(dx < 0 ? 1 : -1);
      }}
    >
      <div className={css.bar}>
        <span className={css.title} aria-live="polite">
          {label}
          {item.shot && <span className={css.shot}>{item.shot}</span>}
        </span>
        <button ref={closeRef} type="button" className={css.close} aria-label="닫기" onClick={close}>
          ✕
        </button>
      </div>
      <div
        className={css.stage}
        onClick={(e) => {
          if (e.target === e.currentTarget) close();
        }}
      >
        {item.video ? (
          <video key={item.src} className={css.media} src={item.src} controls autoPlay playsInline loop />
        ) : (
          // eslint-disable-next-line @next/next/no-img-element
          <img key={item.src} className={css.media} src={item.src} alt={`${label} 그림`} />
        )}
        <button type="button" className={`${css.nav} ${css.prev}`} aria-label="앞 장면" disabled={index <= 0} onClick={() => go(-1)}>
          ‹
        </button>
        <button
          type="button"
          className={`${css.nav} ${css.next}`}
          aria-label="다음 장면"
          disabled={index >= items.length - 1}
          onClick={() => go(1)}
        >
          ›
        </button>
      </div>
    </div>
  );
}

export const thumbButtonClass = css.thumbButton;
