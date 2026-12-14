"use client";

import { useState } from "react";

import { hasStore } from "@/components/BodyPreview";
import { StoreInputs, storeCount } from "@/components/DecorFields";
import { api, pickStore, type Post, type StoreFields } from "@/lib/api";

const sameStore = (a: StoreFields, b: StoreFields) =>
  (Object.keys(a) as (keyof StoreFields)[]).every((key) => a[key].trim() === b[key].trim());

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

  return (
    <section className="card" aria-labelledby="store-heading">
      <div className="card-head">
        <h2 id="store-heading">가게 정보</h2>
        <span className="muted small">{count ? `${count}칸 적음` : "아직 없음"}</span>
      </div>
      <p className="card-sub">
        적은 칸만 글 앞부분의 정보 상자에 들어가요. AI를 다시 돌리지 않아요{count ? "." : ". 비어 있으면 상자는 안 보여요."}
      </p>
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
