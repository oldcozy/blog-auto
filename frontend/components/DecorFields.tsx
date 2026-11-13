"use client";

import type { ChangeEvent } from "react";

import type { Decor, DecorStyle } from "@/lib/api";

const STYLES: { value: DecorStyle; label: string; hint: string }[] = [
  { value: "naver", label: "네이버 감성", hint: "가운데 짧은 줄, 이모지, 강조 문장" },
  { value: "plain", label: "담백하게", hint: "소제목과 문단 위주" },
];

/** 꾸미기 스타일과 가게 정보 입력. 새 글 화면과 다시 쓰기 화면이 함께 쓴다. */
export function DecorFields({
  value,
  onChange,
  disabled,
  idPrefix = "decor",
}: {
  value: Decor;
  onChange: (next: Decor) => void;
  disabled?: boolean;
  idPrefix?: string;
}) {
  const set = (field: keyof Decor) => (e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    onChange({ ...value, [field]: e.target.value });
  const hasStore = Boolean(value.store_name || value.store_address || value.store_phone || value.store_hours);

  return (
    <>
      <label>꾸미기</label>
      <div className="actions" role="radiogroup" style={{ marginTop: 0 }}>
        {STYLES.map((style) => (
          <button
            key={style.value}
            type="button"
            role="radio"
            aria-checked={value.decor_style === style.value}
            className={`btn grow${value.decor_style === style.value ? " primary" : ""}`}
            disabled={disabled}
            onClick={() => onChange({ ...value, decor_style: style.value })}
          >
            {style.label}
          </button>
        ))}
      </div>
      <p className="muted" style={{ margin: "4px 0 0" }}>
        {STYLES.find((style) => style.value === value.decor_style)?.hint}
      </p>

      <details open={hasStore} style={{ marginTop: 12 }}>
        <summary>
          가게 정보 <span className="hint">(선택 · 적은 내용만 글 앞의 정보 상자에 들어갑니다)</span>
        </summary>
        <label htmlFor={`${idPrefix}-store-name`}>가게 이름</label>
        <input id={`${idPrefix}-store-name`} type="text" maxLength={200} value={value.store_name} onChange={set("store_name")} disabled={disabled} />
        <label htmlFor={`${idPrefix}-store-address`}>위치</label>
        <input id={`${idPrefix}-store-address`} type="text" maxLength={300} value={value.store_address} onChange={set("store_address")} disabled={disabled} />
        <label htmlFor={`${idPrefix}-store-phone`}>전화번호</label>
        <input id={`${idPrefix}-store-phone`} type="tel" maxLength={50} value={value.store_phone} onChange={set("store_phone")} disabled={disabled} />
        <label htmlFor={`${idPrefix}-store-hours`}>
          영업시간 <span className="hint">(여러 줄 가능)</span>
        </label>
        <textarea id={`${idPrefix}-store-hours`} rows={2} maxLength={500} value={value.store_hours} onChange={set("store_hours")} disabled={disabled} />
      </details>
    </>
  );
}
