import { CLIP_STYLES, type ClipStyle } from "@/lib/api";

import css from "./clips.module.css";
import basicPreview from "./styles/basic.jpg";
import infoPreview from "./styles/info.jpg";
import shortsPreview from "./styles/shorts.jpg";
import storyPreview from "./styles/story.jpg";

const PREVIEW: Record<ClipStyle, string> = { story: storyPreview.src, basic: basicPreview.src, info: infoPreview.src, shorts: shortsPreview.src };

/** 영상 스타일 고르기(이름, 한 줄 설명, 견본 장면 그림). 글 고르기와 같은 한 줄 버튼 모양. */
export function StylePicker({
  value,
  onChange,
  disabled,
}: {
  value: ClipStyle;
  onChange: (style: ClipStyle) => void;
  disabled?: boolean;
}) {
  return (
    <ul className="post-list" aria-label="영상 스타일">
      {CLIP_STYLES.map((style) => (
        <li key={style.key}>
          <button
            type="button"
            className={`post-row ${css.pickRow}`}
            aria-pressed={value === style.key}
            disabled={disabled}
            onClick={() => onChange(style.key)}
          >
            <span className="info">
              <span className="title">
                {style.label}
                {style.key === "story" && <span className="muted small"> · 추천</span>}
                {value === style.key && <span className={css.picked}>✓ 고름</span>}
              </span>
              <span className="excerpt">{style.summary}</span>
            </span>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img className={css.thumb} src={PREVIEW[style.key]} alt={`${style.label} 견본 장면`} loading="lazy" />
          </button>
        </li>
      ))}
    </ul>
  );
}
