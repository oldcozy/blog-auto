"use client";

import type { ChangeEvent } from "react";

import { MEMO_HINTS, PAYMENTS, type MemoText } from "@/lib/memo";

/**
 * 메모 칸(장소, 한 줄 감상, 강조할 점, 방문 시간·인원, 아쉬운 점, 주차, 결제, 글 방향, 기타 요청).
 * 새 글 화면과 글 화면의 "메모 고쳐서 다시 쓰기"가 함께 쓴다. 칸을 늘릴 때는 여기와 lib/memo.ts만 고친다.
 * onChange에는 글자 칸만 담아 돌려준다(value에 꾸미기 값이 함께 있어도 된다).
 */
export function MemoFields({
  value,
  onChange,
  disabled,
  idPrefix = "",
  hidePlace,
  trialLinked,
}: {
  value: MemoText;
  onChange: (next: MemoText) => void;
  disabled?: boolean;
  /** 한 화면에 다른 칸과 id가 겹치지 않게 붙이는 말(글 화면은 "memo-"). */
  idPrefix?: string;
  /** 새 글 화면은 '장소 / 주제' 칸을 그리지 않는다(가게 이름을 장소로 넘김, 2026-12-14). 값은 그대로 value에 남는다. */
  hidePlace?: boolean;
  /** 체험단과 연결된 글: 결제를 협찬으로 보여 주고 잠근다(백엔드도 늘 협찬으로 저장한다). */
  trialLinked?: boolean;
}) {
  const text: MemoText = {
    place: value.place,
    impression: value.impression,
    highlights: value.highlights,
    visit: value.visit,
    downside: value.downside,
    parking: value.parking,
    payment: value.payment,
    direction: value.direction,
    extra_request: value.extra_request,
  };
  const set = (field: keyof MemoText) => (e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    onChange({ ...text, [field]: e.target.value });
  const payment = trialLinked ? "sponsored" : text.payment;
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

      <label htmlFor={id("visit")}>
        방문 시간·인원
        <span className="hint">{MEMO_HINTS.visit.hint}</span>
      </label>
      <input
        id={id("visit")}
        name="visit"
        type="text"
        maxLength={200}
        placeholder={MEMO_HINTS.visit.placeholder}
        value={text.visit}
        onChange={set("visit")}
        disabled={disabled}
      />

      <label htmlFor={id("downside")}>
        아쉬운 점
        <span className="hint">{MEMO_HINTS.downside.hint}</span>
      </label>
      <textarea
        id={id("downside")}
        name="downside"
        rows={2}
        maxLength={1000}
        placeholder={MEMO_HINTS.downside.placeholder}
        value={text.downside}
        onChange={set("downside")}
        disabled={disabled}
      />

      <label htmlFor={id("parking")}>
        주차
        <span className="hint">{MEMO_HINTS.parking.hint}</span>
      </label>
      <input
        id={id("parking")}
        name="parking"
        type="text"
        maxLength={300}
        placeholder={MEMO_HINTS.parking.placeholder}
        value={text.parking}
        onChange={set("parking")}
        disabled={disabled}
      />

      <span className="label" id={id("payment")}>
        결제
        <span className="hint">{trialLinked ? "체험단 글은 협찬으로 써요" : MEMO_HINTS.payment.hint}</span>
      </span>
      <div className="chips" role="radiogroup" aria-labelledby={id("payment")}>
        {PAYMENTS.map((item) => (
          <button
            key={item.key || "none"}
            type="button"
            className="chip"
            role="radio"
            aria-checked={payment === item.key}
            disabled={disabled || trialLinked}
            onClick={() => onChange({ ...text, payment: item.key })}
          >
            {item.label}
          </button>
        ))}
      </div>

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
