"use client";

import { useRef, useState } from "react";

import type { RenderedCard } from "@/lib/api";

import css from "./CardDeck.module.css";

const KIND_LABEL: Record<RenderedCard["kind"], string> = { cover: "표지", item: "가게", outro: "마무리" };

/**
 * 카드 미리보기: 인스타처럼 가로로 넘기는 4:5 슬라이드와 쪽 번호.
 * stale이면 지금 문구와 다른 예전 카드라서 흐리게 보인다.
 */
export function CardDeck({ cards, stale }: { cards: RenderedCard[]; stale: boolean }) {
  const track = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState(0);
  const [broken, setBroken] = useState<number[]>([]);

  function onScroll() {
    const el = track.current;
    const first = el?.firstElementChild as HTMLElement | null;
    if (!el || !first) return;
    const step = first.offsetWidth + 8; // 슬라이드 사이 간격(.deck gap)
    setAt(Math.max(0, Math.min(cards.length - 1, Math.round(el.scrollLeft / step))));
  }

  function go(index: number) {
    const el = track.current;
    const target = el?.children[index] as HTMLElement | undefined;
    if (!el || !target) return;
    el.scrollTo({ left: target.offsetLeft - el.offsetLeft, behavior: "smooth" });
  }

  return (
    <div className={`${css.wrap}${stale ? ` ${css.stale}` : ""}`}>
      <div className={css.deck} ref={track} onScroll={onScroll} tabIndex={0} aria-label="카드 미리보기, 옆으로 넘겨 보세요">
        {cards.map((card, index) => (
          <figure key={card.url} className={css.slide} aria-label={`${index + 1}번째 카드 (${KIND_LABEL[card.kind]})`}>
            {broken.includes(index) ? (
              <div className={css.missing}>카드 이미지를 불러오지 못했어요</div>
            ) : (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={card.url}
                alt={`${index + 1}번째 카드, ${KIND_LABEL[card.kind]}`}
                width={1080}
                height={1350}
                loading={index < 2 ? "eager" : "lazy"}
                onError={() => setBroken((current) => [...current, index])}
              />
            )}
            <span className={css.page}>
              {index + 1} / {cards.length}
            </span>
          </figure>
        ))}
      </div>
      <div className={css.nav}>
        <button type="button" className="btn small" disabled={at === 0} onClick={() => go(at - 1)} aria-label="이전 카드">
          ‹ 이전
        </button>
        <span className={css.dots} aria-live="polite">
          <span className="sr-only">
            {cards.length}장 중 {at + 1}번째
          </span>
          {cards.map((card, index) => (
            <span key={card.url} className={index === at ? css.on : ""} aria-hidden="true" />
          ))}
        </span>
        <button
          type="button"
          className="btn small"
          disabled={at >= cards.length - 1}
          onClick={() => go(at + 1)}
          aria-label="다음 카드"
        >
          다음 ›
        </button>
      </div>
    </div>
  );
}
