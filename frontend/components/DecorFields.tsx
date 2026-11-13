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
  { field: "store_transit", label: "찾아가는 길", max: 300, hint: "주소 말고 길 안내. 없으면 비워 두세요", placeholder: "예: 수원시청역 8번 출구 도보 5분" },
  { field: "store_hours", label: "영업시간", max: 500, multiline: true, hint: "여러 줄로 적어도 돼요" },
  { field: "store_phone", label: "전화번호", max: 50, type: "tel" },
  { field: "store_parking", label: "주차", max: 300, placeholder: "예: 건물 뒤 무료 주차 3대" },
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
    ...refs.map((ref) => ({ value: `ref:${ref.id}` as DecorStyle, label: `참고: ${ref.title.slice(0, 16)}`, hint: "등록한 참고 블로그 글의 구성(정렬, 강조, 줄 길이, 사진 배치)을 따라요" })),
    ...(refs.length > 1 ? [{ value: "ref:auto" as DecorStyle, label: "참고 글 돌아가며", hint: "글마다 참고 글 하나를 골라 따라 해서 글들이 비슷해지지 않게 해요" }] : []),
  ];
  const ratedCount = RATING_FIELDS.filter(([field]) => value[field] > 0).length;

  return (
    <>
      <span className="label" id={`${idPrefix}-style-label`} style={{ marginTop: 0 }}>
        컨셉
      </span>
      <div className="chips" role="radiogroup" aria-labelledby={`${idPrefix}-style-label`}>
        {options.map((style) => (
          <button
            key={style.value}
            type="button"
            role="radio"
            aria-checked={value.decor_style === style.value}
            className="chip"
            disabled={disabled}
            onClick={() => onChange({ ...value, decor_style: style.value })}
          >
            {style.label}
          </button>
        ))}
      </div>
      <p className="muted small" style={{ margin: "8px 0 0" }}>
        {options.find((style) => style.value === value.decor_style)?.hint ?? (value.decor_style.startsWith("ref:") ? "참고 블로그(지워졌으면 기본 꾸미기로 써요)" : "")}
      </p>

      <details className="fold" open={hasStore || value.decor_style === "review"}>
        <summary>
          가게 정보
          <span className="hint">선택 · 적은 칸만 정보 블록에 들어가요</span>
        </summary>
        {STORE_FIELDS.map(({ field, label, max, multiline, type, hint, placeholder }) => (
          <div key={field}>
            <label htmlFor={`${idPrefix}-${field}`} style={{ marginTop: 14 }}>
              {label}
              {hint && <span className="hint">{hint}</span>}
            </label>
            {multiline ? (
              <textarea id={`${idPrefix}-${field}`} rows={2} maxLength={max} value={value[field]} onChange={set(field)} disabled={disabled} placeholder={placeholder} />
            ) : (
              <input id={`${idPrefix}-${field}`} type={type ?? "text"} maxLength={max} value={value[field]} onChange={set(field)} disabled={disabled} placeholder={placeholder} />
            )}
          </div>
        ))}
        <div style={{ height: 8 }} />
      </details>

      <details className="fold" open={hasRating}>
        <summary>
          별점
          <span className="hint">{ratedCount ? `${ratedCount}개 매김` : "선택 · 매긴 항목만 글 끝에 들어가요"}</span>
        </summary>
        {RATING_FIELDS.map(([field, label]) => (
          <div key={field} style={{ display: "flex", alignItems: "center", gap: 8, minHeight: 44 }}>
            <span style={{ width: 56, fontWeight: 700, fontSize: 15 }}>{label}</span>
            <div role="radiogroup" aria-label={`${label} 별점`} style={{ display: "flex", gap: 0 }}>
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
                  style={{
                    fontSize: 26,
                    lineHeight: 1,
                    padding: "6px 3px",
                    background: "none",
                    border: "none",
                    cursor: "pointer",
                    color: score <= value[field] ? "var(--green)" : "var(--border-strong)",
                  }}
                >
                  ★
                </button>
              ))}
            </div>
            <span className="muted small">{value[field] ? `${value[field]}점` : "안 매김"}</span>
          </div>
        ))}
        <div style={{ height: 8 }} />
      </details>
    </>
  );
}
