"use client";

import type { ChangeEvent } from "react";

import { MEMO_HINTS, type MemoText } from "@/lib/memo";

/**
 * 메모 글자 칸 5개(장소, 한 줄 감상, 강조할 점, 글 방향, 기타 요청).
 * 새 글 화면과 글 화면의 "메모 고쳐서 다시 쓰기"가 함께 쓴다. 칸을 늘릴 때는 여기와 lib/memo.ts만 고친다.
 * onChange에는 글자 칸만 담아 돌려준다(value에 꾸미기 값이 함께 있어도 된다).
 */
export function MemoFields({
  value,
  onChange,
  disabled,
  idPrefix = "",
  hidePlace,
}: {
  value: MemoText;
  onChange: (next: MemoText) => void;
  disabled?: boolean;
  /** 한 화면에 다른 칸과 id가 겹치지 않게 붙이는 말(글 화면은 "memo-"). */
  idPrefix?: string;
  /** 새 글 화면은 '장소 / 주제' 칸을 그리지 않는다(가게 이름을 장소로 넘김, 2026-12-14). 값은 그대로 value에 남는다. */
  hidePlace?: boolean;
}) {
  const text: MemoText = {
    place: value.place,
    impression: value.impression,
    highlights: value.highlights,
    direction: value.direction,
    extra_request: value.extra_request,
  };
  const set = (field: keyof MemoText) => (e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    onChange({ ...text, [field]: e.target.value });
  const id = (field: keyof MemoText) => `${idPrefix}${field}`;

  return (
    <>
      {!hidePlace && (
        <>
          <label htmlFor={id("place")} style={{ marginTop: 0 }}>
            장소 / 주제
            <span className="hint">{MEMO_HINTS.place.hint}</span>
          </label>
          <input id={id("place")} name="place" type="text" maxLength={200} value={text.place} onChange={set("place")} disabled={disabled} />
        </>
      )}

      <label htmlFor={id("impression")} style={hidePlace ? { marginTop: 0 } : undefined}>
        한 줄 감상
        <span className="hint">{MEMO_HINTS.impression.hint}</span>
      </label>
      <textarea
        id={id("impression")}
        name="impression"
        rows={2}
        placeholder={MEMO_HINTS.impression.placeholder}
        value={text.impression}
        onChange={set("impression")}
        disabled={disabled}
      />

      <label htmlFor={id("highlights")}>
        강조할 점
        <span className="hint">{MEMO_HINTS.highlights.hint}</span>
      </label>
      <textarea
        id={id("highlights")}
        name="highlights"
        rows={3}
        placeholder={MEMO_HINTS.highlights.placeholder}
        value={text.highlights}
        onChange={set("highlights")}
        disabled={disabled}
      />

      <label htmlFor={id("direction")}>
        글 방향
        <span className="hint">{MEMO_HINTS.direction.hint}</span>
      </label>
      <input id={id("direction")} name="direction" type="text" value={text.direction} onChange={set("direction")} disabled={disabled} />

      <label htmlFor={id("extra_request")}>
        기타 요청
        <span className="hint">{MEMO_HINTS.extra_request.hint}</span>
      </label>
      <textarea
        id={id("extra_request")}
        name="extra_request"
        rows={2}
        maxLength={1000}
        placeholder={MEMO_HINTS.extra_request.placeholder}
        value={text.extra_request}
        onChange={set("extra_request")}
        disabled={disabled}
      />
    </>
  );
}
