"use client";

import Link from "next/link";
import { useEffect, useState, type ChangeEvent } from "react";

import { StoreLookup } from "@/components/StoreLookup";
import { api, refIds, type Decor, type DecorStyle, type Reference, type StoreFields } from "@/lib/api";

/** 참고 글은 한 번에 이만큼까지 고를 수 있다(백엔드 형식 ref:a,b,... 최대 5개). */
const MAX_REFS = 5;

/** 예전 글에만 남은 컨셉 이름(2026-12-14부터 새로 고를 수 없다. 다시 쓰기에서 그대로 두면 같은 방식으로 쓴다). */
const OLD_STYLES: Record<string, string> = { naver: "네이버 감성", review: "맛집 리뷰형", "ref:auto": "참고 글 돌아가며" };

type StoreField = keyof StoreFields;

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

/** 적은 가게 정보 칸 수(접힌 제목에 보인다). */
export const storeCount = (value: StoreFields) => STORE_FIELDS.filter(({ field }) => value[field].trim()).length;

/**
 * 꾸미기: 내가 등록한 참고 블로그만 고른다(2026-12-14 사용자 결정). 하나도 안 고르면 담백하게(plain)로 쓴다.
 * 새 글 화면과 다시 쓰기 화면이 함께 쓴다. 예전 글의 컨셉(naver·review·ref:auto)은 건드리지 않으면 그대로 둔다.
 */
export function DecorFields({
  value,
  onChange,
  disabled,
  idPrefix = "decor",
}: {
  value: Pick<Decor, "decor_style">;
  onChange: (style: DecorStyle) => void;
  disabled?: boolean;
  idPrefix?: string;
}) {
  const [refs, setRefs] = useState<Reference[]>([]);
  const [refsLoaded, setRefsLoaded] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  useEffect(() => {
    // 참고 블로그가 없거나 불러오지 못해도 담백하게로 쓸 수 있다
    api
      .listReferences()
      .then((list) => {
        setRefs(list);
        setRefsLoaded(true);
      })
      .catch(() => setLoadFailed(true));
  }, []);
  const style = value.decor_style;
  const picked = refIds(style); // 고른 참고 글(고른 순서)
  const knownIds = new Set(refs.map((ref) => ref.id));
  const missing = refsLoaded ? picked.filter((id) => !knownIds.has(id)).length : 0;
  const oldStyle = OLD_STYLES[style];

  /** 참고 글 하나를 고르거나 뺀다. 다 빼면 담백하게로 돌아간다. */
  function toggleRef(id: number) {
    // 지워진 참고 글은 고를 때 정리한다
    const current = picked.filter((pickedId) => !refsLoaded || knownIds.has(pickedId));
    const next = current.includes(id) ? current.filter((pickedId) => pickedId !== id) : [...current, id].slice(0, MAX_REFS);
    onChange(next.length ? (`ref:${next.join(",")}` as DecorStyle) : "plain");
  }

  const hint = oldStyle
    ? `지금은 예전 컨셉(${oldStyle})이에요. 그대로 두면 같은 방식으로 쓰고, 참고 블로그를 고르면 바뀌어요.`
    : picked.length > 1
      ? `고른 참고 글 ${picked.length}개 중 하나를 글마다 무작위로 골라 그 구성을 따라 써요.`
      : picked.length === 1
        ? "고른 참고 블로그 글의 구성(정렬, 강조, 줄 길이, 사진 배치)을 따라 써요."
        : "고르지 않으면 소제목과 문단 위주로 담백하게 써요.";

  return (
    <>
      {refs.length > 0 && (
        <>
          <span className="label" id={`${idPrefix}-refs-label`} style={{ marginTop: 0 }}>
            참고 블로그 따라 쓰기
            <span className="hint">여러 개 고를 수 있어요(최대 {MAX_REFS}개)</span>
          </span>
          <div className="chips" role="group" aria-labelledby={`${idPrefix}-refs-label`}>
            {refs.map((ref) => {
              const on = picked.includes(ref.id);
              return (
                <button
                  key={ref.id}
                  type="button"
                  aria-pressed={on}
                  className="chip"
                  disabled={disabled || (!on && picked.length >= MAX_REFS)}
                  onClick={() => toggleRef(ref.id)}
                  title={ref.title}
                  style={{ maxWidth: "100%", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
                >
                  {on ? "✓ " : ""}
                  {ref.title.slice(0, 16) || `참고 글 ${ref.id}`}
                </button>
              );
            })}
          </div>
        </>
      )}
      {refsLoaded && refs.length === 0 && (
        <p className="muted small" style={{ margin: 0 }}>
          등록한 참고 블로그가 없어요. 따라 쓰고 싶은 블로그 글을 <Link href="/style">블로그 설정</Link>에서 등록하면 여기서 고를 수 있어요.
        </p>
      )}
      {loadFailed && (
        <p className="muted small" style={{ margin: 0 }}>
          참고 블로그를 불러오지 못했어요. 그대로 만들면 담백하게 써요.
        </p>
      )}
      <p className="muted small" style={{ margin: "8px 0 0" }}>
        {hint}
        {missing > 0 && ` 고른 참고 글 중 ${missing}개는 지워져서 빼고 써요.`}
        {picked.length > 0 && refsLoaded && missing === picked.length && " 남은 참고 글이 없으면 담백하게 써요."}
      </p>
    </>
  );
}

/** 가게 정보 칸 6개. 새 글(선택), 다시 쓰기, 글 화면의 가게 정보 고치기가 함께 쓴다. 적은 칸만 [가게정보] 상자에 들어간다. */
export function StoreInputs({
  value,
  onChange,
  disabled,
  idPrefix = "store",
  onMenus,
  postId,
  hideName,
}: {
  value: StoreFields;
  onChange: (next: StoreFields) => void;
  disabled?: boolean;
  idPrefix?: string;
  /** 붙여 넣은 글에서 체크한 메뉴·가격 줄을 메모(가격 정보)에 넣는다. 없으면 메뉴 목록은 안 보인다(글 화면의 가게 정보 카드). */
  onMenus?: (lines: string) => void;
  /** 글 화면에서만 넘긴다(AI 찾기가 내 글에 묶임). */
  postId?: number;
  /** 가게 이름 칸을 다른 곳에 따로 그릴 때(새 글 화면, 2026-12-14) 여기서는 뺀다. */
  hideName?: boolean;
}) {
  const set = (field: StoreField) => (e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    onChange({ ...pickStoreValues(value), [field]: e.target.value });
  return (
    <>
      {/* 입력 칸은 항상 그린다(조건부로 그리면 입력 중 칸이 사라져 휴대폰 키패드가 내려간다, 2026-11-29) */}
      <StoreLookup value={pickStoreValues(value)} onChange={onChange} disabled={disabled} idPrefix={idPrefix} onMenus={onMenus} postId={postId} />
      {STORE_FIELDS.filter(({ field }) => !(hideName && field === "store_name")).map(({ field, label, max, multiline, type, hint, placeholder }, index) => (
        <div key={field}>
          <label htmlFor={`${idPrefix}-${field}`} style={{ marginTop: index === 0 ? 0 : 14 }}>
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
    </>
  );
}

/** value에 다른 칸이 함께 있어도 가게 칸만 돌려준다. */
function pickStoreValues(value: StoreFields): StoreFields {
  return Object.fromEntries(STORE_FIELDS.map(({ field }) => [field, value[field]])) as StoreFields;
}
