"use client";

import { useState } from "react";

import { api, type StoreFields, type StorePasteParsed, type StorePlace } from "@/lib/api";

const errorText = (e: unknown) => (e instanceof Error ? e.message : "잠시 뒤 다시 해 보세요");

/**
 * 가게 찾기(2026-12-14, 이슈 #34): 네이버 공식 지역검색으로 후보를 찾아 이름·주소·전화 칸을 채우고,
 * 사용자가 플레이스에서 복사해 붙여 넣은 글자를 규칙으로 나눠 시간·주차·교통 칸과 메뉴 목록을 채운다.
 * 네이버 페이지를 읽지 않는다. 입력 칸은 항상 그린다(조건부로 그리면 휴대폰 키패드가 내려간다). 후보·결과 목록만 조건부.
 */
export function StoreLookup({
  value,
  onChange,
  disabled,
  idPrefix,
  onMenus,
}: {
  value: StoreFields;
  onChange: (next: StoreFields) => void;
  disabled?: boolean;
  idPrefix: string;
  onMenus?: (lines: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [places, setPlaces] = useState<StorePlace[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [paste, setPaste] = useState("");
  const [parsed, setParsed] = useState<StorePasteParsed | null>(null);
  const [parsing, setParsing] = useState(false);
  const [parseError, setParseError] = useState("");
  const [picked, setPicked] = useState<boolean[]>([]);
  const [note, setNote] = useState("");

  /** 채울 값 중 이미 적은 칸이 다른 값이면 바꿀지 묻는다. */
  function fill(next: Partial<StoreFields>) {
    const entries = Object.entries(next).filter(([, text]) => text && text.trim()) as [keyof StoreFields, string][];
    const clash = entries.filter(([key, text]) => value[key].trim() && value[key].trim() !== text.trim());
    let use = entries;
    if (clash.length && !window.confirm("이미 적은 칸이 있어요. 찾은 내용으로 바꿀까요?\n(취소하면 빈 칸만 채워요)")) {
      use = entries.filter(([key]) => !value[key].trim());
    }
    onChange({ ...value, ...Object.fromEntries(use) });
    return use.length;
  }

  async function search() {
    if (!query.trim()) return;
    setSearching(true);
    setSearchError("");
    setPlaces(null);
    try {
      setPlaces(await api.searchStores(query.trim()));
    } catch (e) {
      setSearchError(errorText(e));
    } finally {
      setSearching(false);
    }
  }

  function choose(place: StorePlace) {
    fill({ store_name: place.name, store_address: place.address, store_phone: place.phone });
    setPlaces(null);
    setNote(`'${place.name}'을 채웠어요. 틀린 칸은 고쳐 주세요.`);
  }

  async function split() {
    if (!paste.trim()) return;
    setParsing(true);
    setParseError("");
    setNote("");
    try {
      const result = await api.parseStorePaste(paste);
      setParsed(result);
      setPicked(result.menus.map(() => false));
      const count = fill({ store_hours: result.hours, store_parking: result.parking, store_transit: result.transit });
      if (!count && !result.menus.length) setParseError("나눌 수 있는 내용을 찾지 못했어요. 칸에 직접 적어 주세요.");
    } catch (e) {
      setParseError(errorText(e));
    } finally {
      setParsing(false);
    }
  }

  function addMenus() {
    if (!parsed || !onMenus) return;
    const lines = parsed.menus.filter((_, i) => picked[i]).map((m) => `${m.name} ${m.price}`);
    if (!lines.length) return;
    onMenus(lines.join("\n"));
    setNote(`메뉴·가격 ${lines.length}개를 메모에 넣었어요.`);
    setParsed({ ...parsed, menus: [] });
    setPicked([]);
  }

  return (
    <div style={{ marginBottom: 14 }}>
      <label htmlFor={`${idPrefix}-lookup`}>
        가게 찾기<span className="hint">네이버 지역검색. 골라서 이름·주소·전화를 채워요</span>
      </label>
      <div style={{ display: "flex", gap: 8 }}>
        <input
          id={`${idPrefix}-lookup`}
          type="search"
          maxLength={100}
          value={query}
          disabled={disabled}
          placeholder="예: 수원 행궁동 카페 이름"
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              void search();
            }
          }}
          style={{ flex: 1, minWidth: 0 }}
        />
        <button type="button" className="btn" disabled={disabled || searching || !query.trim()} onClick={search}>
          {searching ? "찾는 중…" : "가게 찾기"}
        </button>
      </div>
      {searchError && (
        <p className="muted small" role="alert" style={{ margin: "6px 0 0" }}>
          {searchError}
        </p>
      )}
      {places && places.length === 0 && (
        <p className="muted small" style={{ margin: "6px 0 0" }}>
          찾은 가게가 없어요. 다른 말로 찾거나 직접 적어 주세요.
        </p>
      )}
      {places && places.length > 0 && (
        <ul style={{ listStyle: "none", padding: 0, margin: "8px 0 0", display: "grid", gap: 6 }}>
          {places.map((place, i) => (
            <li key={`${place.name}-${i}`}>
              <button type="button" className="btn" disabled={disabled} onClick={() => choose(place)} style={{ width: "100%", textAlign: "left", display: "block", height: "auto", padding: "8px 12px" }}>
                <strong>{place.name}</strong>
                {place.category && <span className="muted small"> · {place.category}</span>}
                <span className="muted small" style={{ display: "block" }}>
                  {place.address || "주소 없음"}
                  {place.phone && ` · ${place.phone}`}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}

      <label htmlFor={`${idPrefix}-paste`} style={{ marginTop: 14 }}>
        플레이스에서 복사한 글자 붙여 넣기<span className="hint">네이버 플레이스에서 직접 복사해 와요. 시간·주차·교통·메뉴를 나눠 줘요</span>
      </label>
      <textarea id={`${idPrefix}-paste`} rows={4} maxLength={20000} value={paste} disabled={disabled} onChange={(e) => setPaste(e.target.value)} />
      <div className="actions" style={{ marginTop: 8 }}>
        <button type="button" className="btn" disabled={disabled || parsing || !paste.trim()} onClick={split}>
          {parsing ? "나누는 중…" : "나누기"}
        </button>
      </div>
      {parseError && (
        <p className="muted small" role="alert" style={{ margin: "6px 0 0" }}>
          {parseError}
        </p>
      )}
      {parsed && parsed.menus.length > 0 && onMenus && (
        <fieldset style={{ border: 0, padding: 0, margin: "10px 0 0" }}>
          <legend className="small">메모에 넣을 메뉴·가격을 골라요(체크한 것만 들어가요)</legend>
          {parsed.menus.map((menu, i) => (
            <label key={`${menu.name}-${i}`} style={{ display: "flex", gap: 8, alignItems: "center", margin: "6px 0", fontWeight: "normal" }}>
              <input type="checkbox" checked={picked[i] ?? false} onChange={() => setPicked((cur) => cur.map((on, j) => (j === i ? !on : on)))} />
              {menu.name} {menu.price}
            </label>
          ))}
          <button type="button" className="btn" disabled={disabled || !picked.some(Boolean)} onClick={addMenus}>
            체크한 메뉴를 메모에 넣기
          </button>
        </fieldset>
      )}
      {note && (
        <p className="muted small" role="status" style={{ margin: "6px 0 0" }}>
          {note}
        </p>
      )}
    </div>
  );
}
