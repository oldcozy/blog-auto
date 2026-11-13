"use client";

import { useEffect, useState, type ChangeEvent } from "react";

import { api, RATING_FIELDS, type Decor, type DecorStyle, type Reference } from "@/lib/api";

const STYLES: { value: DecorStyle; label: string; hint: string }[] = [
  { value: "naver", label: "네이버 감성", hint: "가운데 짧은 줄, 이모지, 강조 문장" },
  { value: "review", label: "맛집 리뷰형", hint: "전체 가운데 정렬, 가게 이름·정보 블록, 색 강조, 별점, 해시태그" },
  { value: "plain", label: "담백하게", hint: "소제목과 문단 위주" },
];

type StoreField = "store_name" | "store_address" | "store_transit" | "store_hours" | "store_phone" | "store_parking";

const STORE_FIELDS: {
  field: StoreField;
  label: string;
  max: number;
  multiline?: boolean;
  type?: string;
  hint?: string;
  placeholder?: string;
}[] = [
  { field: "store_name", label: "가게 이름", max: 200 },
  { field: "store_address", label: "위치", max: 300, placeholder: "예: 수원시 팔달구 효원로 123" },
  { field: "store_transit", label: "찾아가는 길", max: 300, hint: "주소 말고 길 안내, 없으면 비워 두기", placeholder: "예: 수원시청역 8번 출구 도보 5분" },
  { field: "store_hours", label: "영업시간", max: 500, multiline: true, hint: "여러 줄 가능" },
  { field: "store_phone", label: "전화번호", max: 50, type: "tel" },
  { field: "store_parking", label: "주차", max: 300 },
];

/** 컨셉(꾸미기 스타일), 가게 정보, 별점 입력. 새 글 화면과 다시 쓰기 화면이 함께 쓴다. */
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
  const set = (field: StoreField) => (e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    onChange({ ...value, [field]: e.target.value });
  const hasStore = STORE_FIELDS.some(({ field }) => value[field]);
  const hasRating = RATING_FIELDS.some(([field]) => value[field] > 0);
  const [refs, setRefs] = useState<Reference[]>([]);
  useEffect(() => {
    // 참고 블로그가 없거나 불러오지 못해도 기본 컨셉은 쓸 수 있다
    api.listReferences().then(setRefs).catch(() => setRefs([]));
  }, []);
  const options = [
    ...STYLES,
    ...refs.map((ref) => ({ value: `ref:${ref.id}` as DecorStyle, label: `참고: ${ref.title.slice(0, 16)}`, hint: "등록한 참고 블로그 글의 구성(정렬, 강조, 줄 길이, 사진 배치)을 따릅니다" })),
    ...(refs.length > 1 ? [{ value: "ref:auto" as DecorStyle, label: "참고 글 돌아가며", hint: "글마다 등록한 참고 글 중 하나를 골라 따라서 글들이 비슷해지지 않게 합니다" }] : []),
  ];

  return (
    <>
      <label>컨셉</label>
      <div className="actions" role="radiogroup" style={{ marginTop: 0, flexWrap: "wrap" }}>
        {options.map((style) => (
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
        {options.find((style) => style.value === value.decor_style)?.hint ?? (value.decor_style.startsWith("ref:") ? "참고 블로그(지워졌으면 기본 꾸미기로 씁니다)" : "")}
      </p>

      <details open={hasStore || value.decor_style === "review"} style={{ marginTop: 12 }}>
        <summary>
          가게 정보 <span className="hint">(선택 · 적은 내용만 정보 블록에 들어갑니다)</span>
        </summary>
        {STORE_FIELDS.map(({ field, label, max, multiline, type, hint, placeholder }) => (
          <div key={field}>
            <label htmlFor={`${idPrefix}-${field}`}>
              {label} {hint && <span className="hint">({hint})</span>}
            </label>
            {multiline ? (
              <textarea id={`${idPrefix}-${field}`} rows={2} maxLength={max} value={value[field]} onChange={set(field)} disabled={disabled} placeholder={placeholder} />
            ) : (
              <input id={`${idPrefix}-${field}`} type={type ?? "text"} maxLength={max} value={value[field]} onChange={set(field)} disabled={disabled} placeholder={placeholder} />
            )}
          </div>
        ))}
      </details>

      <details open={hasRating} style={{ marginTop: 12 }}>
        <summary>
          별점 <span className="hint">(선택 · 매긴 항목만 글 끝 별점 블록에 들어갑니다)</span>
        </summary>
        {RATING_FIELDS.map(([field, label]) => (
          <div key={field} style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 8 }}>
            <span style={{ width: 56 }}>{label}</span>
            <div role="radiogroup" aria-label={`${label} 별점`} style={{ display: "flex", gap: 2 }}>
              {[1, 2, 3, 4, 5].map((score) => (
                <button
                  key={score}
                  type="button"
                  role="radio"
                  aria-checked={value[field] === score}
                  aria-label={`${score}점`}
                  disabled={disabled}
                  // 같은 별을 다시 누르면 매기지 않음(0)으로 되돌린다
                  onClick={() => onChange({ ...value, [field]: value[field] === score ? 0 : score })}
                  style={{ fontSize: 24, lineHeight: 1, padding: "4px 2px", background: "none", border: "none", cursor: "pointer" }}
                >
                  {score <= value[field] ? "★" : "☆"}
                </button>
              ))}
            </div>
            <span className="muted">{value[field] ? `${value[field]}점` : "안 매김"}</span>
          </div>
        ))}
      </details>
    </>
  );
}
