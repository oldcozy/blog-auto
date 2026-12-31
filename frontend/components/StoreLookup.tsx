"use client";

import { useEffect, useState } from "react";

import { WorkerNotice, workerStuck } from "@/components/WorkerNotice";
import { api, type StoreFields, type StoreFind, type StorePasteParsed, type StorePlace, type WorkerStatus } from "@/lib/api";
import { startPolling } from "@/lib/poll";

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
  postId,
}: {
  value: StoreFields;
  onChange: (next: StoreFields) => void;
  disabled?: boolean;
  idPrefix: string;
  onMenus?: (lines: string) => void;
  /** 글 화면에서만(내 글). 새 글 화면은 없음. */
  postId?: number;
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
  // AI 웹 검색 찾기: 후보를 보여 주고 사용자가 체크한 것만 칸·메모에 넣는다
  const [find, setFind] = useState<StoreFind | null>(null);
  const [finding, setFinding] = useState(false);
  const [findError, setFindError] = useState("");
  const [findPicked, setFindPicked] = useState<Record<string, boolean>>({});
  const [worker, setWorker] = useState<WorkerStatus | null>(null); // 찾는 동안만 읽는다
  // 네이버 검색 키가 없으면 [가게 찾기] 검색칸을 숨긴다(키가 생기면 다시 보임). 모를 때(확인 전·실패)는 숨긴다
  const [naverEnabled, setNaverEnabled] = useState(false);
  useEffect(() => {
    let alive = true;
    api.storeLookupOptions().then((o) => alive && setNaverEnabled(o.naver_enabled), () => {});
    return () => {
      alive = false;
    };
  }, []);

  // 맡긴 찾기가 끝날 때까지 3초마다 다시 읽는다(숨긴 탭에서는 멈춤, 화면 복귀 때 바로 읽음)
  const findId = find?.id;
  const findActive = find?.status === "queued" || find?.status === "running";
  useEffect(() => {
    if (!findId || !findActive) return;
    return startPolling(async () => {
      const next = await api.getStoreFind(findId);
      setFind(next);
      const again = next.status === "queued" || next.status === "running";
      setWorker(again ? await api.workerStatus() : null);
      return again;
    }, 3000);
  }, [findId, findActive]);

  const stuck = findActive && workerStuck(worker);

  async function startFind() {
    const name = value.store_name.trim();
    if (!name) return;
    setFinding(true);
    setFindError("");
    setFindPicked({});
    try {
      setFind(await api.startStoreFind(name, value.store_address.trim(), postId));
    } catch (e) {
      setFindError(errorText(e));
    } finally {
      setFinding(false);
    }
  }

  function addFound() {
    const result = find?.result;
    if (!result) return;
    const next: Partial<StoreFields> = {};
    if (findPicked.address && result.address?.found) next.store_address = result.address.value;
    if (findPicked.phone && result.phone?.found) next.store_phone = result.phone.value;
    if (findPicked.hours && result.hours?.found) next.store_hours = result.hours.value;
    if (findPicked.parking && result.parking?.found) next.store_parking = result.parking.value;
    if (findPicked.transit && result.transit?.found) next.store_transit = result.transit.value;
    const count = fill(next);
    const indexes = (result.menus ?? []).map((_, i) => i).filter((i) => findPicked[`menu${i}`]);
    if (postId && find) {
      // 글 화면: 메모(강조할 점)에 붙이지 않고 참고 메뉴로 저장한다. 다음에 글을 다시 쓸 때 AI가 본다
      if (indexes.length) api.pickStoreMenus(find.id, indexes).catch((e) => setFindError(errorText(e)));
      setNote(`체크한 ${count + indexes.length}개를 넣었어요. 메뉴는 글을 다시 쓸 때 AI가 참고해요. 출처를 눌러 맞는지 확인해 주세요.`);
    } else {
      const lines = indexes.map((i) => `${result.menus![i].name} ${result.menus![i].price}`.trim());
      if (lines.length && onMenus) onMenus(lines.join("\n"));
      setNote(`체크한 ${count + (onMenus ? lines.length : 0)}개를 넣었어요. 출처를 눌러 맞는지 확인해 주세요.`);
    }
    setFind(null);
    setFindPicked({});
  }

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
      {naverEnabled && (
        <>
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

        </>
      )}

      <div style={{ marginTop: naverEnabled ? 14 : 0 }}>
        <button type="button" className="btn" disabled={disabled || finding || findActive || !value.store_name.trim()} onClick={startFind}>
          {stuck ? "기다리는 중…" : finding || findActive ? "AI가 찾는 중… (1~2분)" : "가게 정보 AI로 찾기"}
        </button>
        <span className="muted small" style={{ display: "block", marginTop: 4 }}>
          아래 가게 이름 칸의 가게를 웹에서 찾아요. 출처가 있는 것만 보여 주고, 체크한 것만 넣어요.
        </span>
      </div>
      {stuck && <WorkerNotice worker={worker} />}
      {(findError || find?.status === "failed") && (
        <p className="muted small" role="alert" style={{ margin: "6px 0 0" }}>
          {findError || find?.error}
        </p>
      )}
      {find?.status === "done" && (
        <fieldset style={{ border: 0, padding: 0, margin: "10px 0 0" }}>
          <legend className="small">'{find.name}' 찾은 내용 (체크한 것만 들어가요)</legend>
          <p className="small" style={{ margin: "6px 0" }}>
            찾은 가게: {find.name} · {find.result.address?.found ? find.result.address.value : "주소를 못 찾았어요(맞는 가게인지 확인해 주세요)"}
          </p>
          {find.result.map?.found && (
            <p className="small" style={{ margin: "6px 0" }}>
              지도: <a href={find.result.map.value} target="_blank" rel="noopener noreferrer">지도에서 열기</a>
              <span className="muted small"> (맞는 가게인지 확인용이에요)</span>
            </p>
          )}
          {(["address", "phone", "hours", "parking", "transit"] as const).map((key) => {
            const label = { address: "주소", phone: "전화", hours: "영업시간", parking: "주차", transit: "교통" }[key];
            const item = find.result[key];
            return item?.found ? (
              <label key={key} style={{ display: "flex", gap: 8, alignItems: "flex-start", margin: "6px 0", fontWeight: "normal" }}>
                <input type="checkbox" checked={findPicked[key] ?? false} onChange={() => setFindPicked((cur) => ({ ...cur, [key]: !cur[key] }))} />
                <span>
                  {label}: {item.value} <FoundSource source={item.source} date={item.date} />
                </span>
              </label>
            ) : (
              <p key={key} className="muted small" style={{ margin: "6px 0" }}>
                {label}: 못 찾음
              </p>
            );
          })}
          {(find.result.menus ?? []).length === 0 && (
            <p className="muted small" style={{ margin: "6px 0" }}>
              메뉴·가격: 못 찾음
            </p>
          )}
          {(find.result.menus ?? []).map((menu, i) => (
            <label key={`${menu.name}-${i}`} style={{ display: "flex", gap: 8, alignItems: "flex-start", margin: "6px 0", fontWeight: "normal" }}>
              <input
                type="checkbox"
                disabled={!onMenus && !postId}
                checked={findPicked[`menu${i}`] ?? false}
                onChange={() => setFindPicked((cur) => ({ ...cur, [`menu${i}`]: !cur[`menu${i}`] }))}
              />
              <span>
                {menu.name} {menu.price} <FoundSource source={menu.source} date={menu.date} />
              </span>
            </label>
          ))}
          {!onMenus && !postId && (find.result.menus ?? []).length > 0 && (
            <p className="muted small" style={{ margin: "6px 0" }}>
              메뉴·가격은 글 만들 때 메모에만 넣을 수 있어요.
            </p>
          )}
          <button type="button" className="btn" disabled={disabled || !Object.values(findPicked).some(Boolean)} onClick={addFound}>
            체크한 것 넣기
          </button>
        </fieldset>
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

/** 찾은 값의 출처 링크와 날짜(알 때만). */
function FoundSource({ source, date }: { source: string; date: string }) {
  return (
    <span className="muted small">
      (<a href={source} target="_blank" rel="noopener noreferrer">출처</a>
      {date && ` · ${date}`})
    </span>
  );
}
