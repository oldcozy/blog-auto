"use client";

import { CLIP_CAPTIONS, type ClipCaption } from "@/lib/api";

import css from "../clips.module.css";
import band from "../captions/band.jpg";
import box from "../captions/box.jpg";
import clean from "../captions/clean.jpg";
import hand from "../captions/hand.jpg";
import outline from "../captions/outline.jpg";
import round from "../captions/round.jpg";
import serif from "../captions/serif.jpg";

/** 견본 그림: 같은 사진·문구(같이 마신 ==망고스무디==)로 서버가 그린 해설형 자막(docs/tasks/clips.md '자막 품질'). */
const SAMPLE: Record<ClipCaption, string> = {
  clean: clean.src,
  outline: outline.src,
  band: band.src,
  hand: hand.src,
  box: box.src,
  round: round.src,
  serif: serif.src,
};

/** 스타일마다 고르지 않았을 때의 자막 스타일(서버 captions.DEFAULTS와 같다). 기본형·정보형은 고르기 없음. */
export const CAPTION_DEFAULT: Partial<Record<string, ClipCaption>> = { story: "clean", shorts: "clean" };

/** 자막 스타일 7개(7단계 '추가 5', '추가 7'에서 기본 clean을 맨 앞에): 견본 그림 칩, 가로로 미는 한 줄. 고른 칩은 강조색 테두리 + ✓. */
export function CaptionPicker({
  value,
  disabled,
  onChange,
}: {
  value: ClipCaption | "";
  disabled: boolean;
  onChange: (next: ClipCaption) => void;
}) {
  return (
    <section className="card" aria-labelledby="caption-heading">
      <h2 id="caption-heading">자막 스타일</h2>
      <div className={css.captionGrid} role="radiogroup" aria-labelledby="caption-heading">
        {CLIP_CAPTIONS.map((item) => (
          <button
            key={item.key}
            type="button"
            role="radio"
            className={`chip ${css.captionChip}`}
            aria-checked={value === item.key}
            disabled={disabled}
            onClick={() => onChange(item.key)}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={SAMPLE[item.key]} alt="" loading="lazy" />
            <span>
              {value === item.key ? "✓ " : ""}
              {item.label}
            </span>
          </button>
        ))}
      </div>
    </section>
  );
}
