"use client";

import { useEffect, useState } from "react";

import { hasStore } from "@/components/BodyPreview";
import { StoreInputs, storeCount } from "@/components/DecorFields";
import { api, pickStore, type Post, type StoreFind, type StoreFields } from "@/lib/api";

const sameStore = (a: StoreFields, b: StoreFields) =>
  (Object.keys(a) as (keyof StoreFields)[]).every((key) => a[key].trim() === b[key].trim());

const EMPTY_STORE: StoreFields = { store_name: "", store_address: "", store_phone: "", store_hours: "", store_transit: "", store_parking: "" };

/** 칸 → AI 찾기 결과의 칸 이름과 화면 이름 */
const SOURCED: { field: keyof StoreFields; key: "address" | "phone" | "hours" | "transit" | "parking"; label: string }[] = [
  { field: "store_address", key: "address", label: "위치" },
  { field: "store_phone", key: "phone", label: "전화번호" },
  { field: "store_hours", key: "hours", label: "영업시간" },
  { field: "store_transit", key: "transit", label: "찾아가는 길" },
  { field: "store_parking", key: "parking", label: "주차" },
];

/**
 * 가게 정보(2026-12-14, 이슈 #29): 초안이 나온 뒤 적거나 고친다. AI를 다시 돌리지 않고 [가게정보] 상자(미리보기·복사)에
 * 바로 들어간다. 비어 있으면 상자는 안 보인다. 직접 고치는 중이면 막는다(저장하면 글의 updated_at이 바뀌어 고치던 내용이 409로 막힌다).
 */
export function StoreCard({
  post,
  busy,
  locked,
  run,
}: {
  post: Post;
  busy: boolean;
  /** 직접 고치는 중 등 지금 저장하면 안 될 때 */
  locked: boolean;
  run: (action: () => Promise<Post>) => Promise<boolean>;
}) {
  const saved = pickStore(post);
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState<StoreFields>(saved);
  const [message, setMessage] = useState("");
  const count = storeCount(saved);
  // 초안 때(또는 [가게 정보 AI로 찾기]로) 찾은 결과: 찾은 가게와 칸별 출처 링크를 보여 준다
  const [found, setFound] = useState<StoreFind | null>(null);
  useEffect(() => {
    let stopped = false;
    api.getPostStoreLookup(post.id).then(
      (job) => !stopped && setFound(job),
      () => {}, // 못 불러오면 출처 줄만 안 보인다
    );
    return () => {
      stopped = true;
    };
  }, [post.id, post.updated_at]);
  // 찾은 값 그대로인 칸만 출처를 보인다(사용자가 고친 칸은 더 이상 그 출처의 값이 아니다)
  const sources = SOURCED.flatMap(({ field, key, label }) => {
    const item = found?.result?.[key];
    return item?.found && item.source && item.value.trim() === saved[field].trim() ? [{ label, source: item.source, date: item.date }] : [];
  });
  const dirty = open && !sameStore(value, saved);

  function start() {
    setValue(pickStore(post));
    setMessage("");
    setOpen(true);
  }

  async function save() {
    const trimmed = Object.fromEntries(Object.entries(value).map(([key, text]) => [key, text.trim()])) as StoreFields;
    if (await run(() => api.setStore(post.id, trimmed, post.updated_at))) {
      setOpen(false);
      setMessage(hasStore(trimmed) ? "저장했어요. 미리보기와 복사에 바로 들어가요." : "가게 정보를 비웠어요. 정보 상자는 안 보여요.");
    }
  }

  async function clearAll() {
    if (!window.confirm("가게 정보를 모두 지울까요? 정보 상자는 안 보여요.")) return;
    // 이름은 두고(다시 찾을 때 쓴다) 나머지 칸만 비운다
    if (await run(() => api.setStore(post.id, { ...EMPTY_STORE, store_name: saved.store_name }, post.updated_at))) {
      setMessage("가게 정보를 비웠어요. 정보 상자는 안 보여요.");
    }
  }

  return (
    <section className="card" aria-labelledby="store-heading">
      <div className="card-head">
        <h2 id="store-heading">가게 정보</h2>
        <span className="muted small">{count ? `${count}칸 적음` : "아직 없음"}</span>
      </div>
      <p className="card-sub">
        적은 칸만 글 앞부분의 정보 상자에 들어가요. AI를 다시 돌리지 않아요{count ? "." : ". 비어 있으면 상자는 안 보여요."}
      </p>
      {found && (
        <div className="notice" role="status" style={{ margin: "0 0 12px" }}>
          <p style={{ margin: 0 }}>
            찾은 가게: <strong>{found.name}</strong>
            {saved.store_address.trim() ? ` · ${saved.store_address.trim()}` : found.result?.address?.found ? ` · ${found.result.address.value}` : " · 주소는 못 찾았어요"}
          </p>
          {found.result?.map?.found && (
            <p className="small" style={{ margin: "4px 0 0" }}>
              <a href={found.result.map.value} target="_blank" rel="noreferrer noopener">
                지도에서 확인하기
              </a>
            </p>
          )}
          {sources.length > 0 && (
            <ul className="small" style={{ margin: "6px 0 0", paddingLeft: 18 }}>
              {sources.map(({ label, source, date }) => (
                <li key={label}>
                  {label}:{" "}
                  <a href={source} target="_blank" rel="noreferrer noopener">
                    출처 보기
                  </a>
                  {date ? ` (${date})` : ""}
                </li>
              ))}
            </ul>
          )}
          <p className="muted small" style={{ margin: "6px 0 0" }}>
            엉뚱한 가게를 찾았으면 아래 [다시 찾기]로 주소를 넣어 찾거나, 칸을 직접 고쳐 주세요.
          </p>
        </div>
      )}
      {open ? (
        <>
          <StoreInputs value={value} onChange={setValue} disabled={busy} idPrefix="post-store" postId={post.id} />
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={busy || locked || !dirty} onClick={save}>
              {busy ? "저장하는 중…" : "가게 정보 저장"}
            </button>
            <button type="button" className="btn grow" disabled={busy} onClick={() => setOpen(false)}>
              그만두기
            </button>
          </div>
        </>
      ) : (
        <div className="actions" style={{ marginTop: 0 }}>
          <button type="button" className="btn grow" disabled={busy || locked} onClick={start}>
            {count ? "가게 정보 고치기" : "가게 정보 적기"}
          </button>
          <button type="button" className="btn grow" disabled={busy || locked} onClick={start}>
            다시 찾기
          </button>
          {count > 0 && (
            <button type="button" className="btn grow" disabled={busy || locked} onClick={clearAll}>
              지우기
            </button>
          )}
        </div>
      )}
      {locked && (
        <p className="muted small" style={{ margin: "8px 0 0" }}>
          직접 고치는 중이에요. 저장하거나 취소한 뒤에 적을 수 있어요.
        </p>
      )}
      {message && !open && (
        <p className="muted small" role="status" style={{ margin: "8px 0 0" }}>
          {message}
        </p>
      )}
    </section>
  );
}
