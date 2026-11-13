"use client";

import { useEffect, useRef, useState } from "react";
import { api, type Post } from "@/lib/api";

export function CoverMaker({ post }: { post: Post }) {
  const [selected, setSelected] = useState(() => post.photos.slice(0, 4).map((photo) => photo.id));
  const [title, setTitle] = useState((post.store_name || post.place).slice(0, 200));
  const [subtitle, setSubtitle] = useState("");
  const [url, setUrl] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [canShare, setCanShare] = useState(false);
  const generationStarted = useRef(false);

  // 다시 방문했을 때도 이미 만든 대표 이미지를 저장할 수 있다.
  useEffect(() => {
    let cancelled = false;
    const savedUrl = `/api/posts/${post.id}/cover`;
    fetch(savedUrl, { cache: "no-store" }).then(async (response) => {
      if (!response.ok) return;
      const saved = new File([await response.blob()], "대표이미지.jpg", { type: "image/jpeg" });
      if (!cancelled && !generationStarted.current) { setUrl(savedUrl); setFile(saved); }
    }).catch(() => {});
    return () => { cancelled = true; };
  }, [post.id]);

  useEffect(() => {
    setCanShare(Boolean(file && navigator.canShare?.({ files: [file] })));
  }, [file]);

  function toggle(id: number) {
    setSelected((current) => current.includes(id) ? current.filter((value) => value !== id)
      : current.length < 4 ? [...current, id] : current);
  }

  async function generate() {
    generationStarted.current = true;
    setBusy(true);
    setError("");
    setFile(null);
    try {
      const result = await api.createCover(post.id, { photo_ids: selected, title, subtitle });
      setUrl(result.url);
      const response = await fetch(result.url, { cache: "no-store" });
      if (response.ok) setFile(new File([await response.blob()], "대표이미지.jpg", { type: "image/jpeg" }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function share() {
    if (!file) return;
    try {
      await navigator.share({ files: [file], title: "대표 이미지" });
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError("공유하지 못했습니다. 저장 버튼을 이용해 주세요.");
    }
  }

  return (
    <section className="card" aria-labelledby="cover-heading">
      <h2 id="cover-heading" style={{ marginTop: 0 }}>대표 이미지</h2>
      <p className="muted" id="cover-help">사진을 최대 4장 고르세요. 누른 순서대로 배치됩니다. 순서를 바꾸려면 선택을 풀고 다시 누르세요.</p>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(72px, 1fr))", gap: 8 }}>
        {post.photos.map((photo) => {
          const order = selected.indexOf(photo.id);
          return (
            <button key={photo.id} type="button" aria-pressed={order >= 0}
              aria-label={`사진 ${photo.position}${order >= 0 ? `, 선택 순서 ${order + 1}` : " 선택"}`}
              disabled={busy || (selected.length >= 4 && order < 0)} onClick={() => toggle(photo.id)}
              style={{ padding: 3, border: `3px solid ${order >= 0 ? "var(--accent)" : "transparent"}`, borderRadius: 8, position: "relative", minHeight: 72 }}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={photo.url} alt="" style={{ width: "100%", aspectRatio: "1", objectFit: "cover", display: "block", borderRadius: 4 }} />
              {order >= 0 && <span style={{ position: "absolute", top: 4, left: 4, background: "#17498e", color: "white", borderRadius: 20, padding: "2px 8px" }}>{order + 1}</span>}
            </button>
          );
        })}
      </div>
      <p className="hint" aria-live="polite">{selected.length}/4장 선택</p>
      <label htmlFor="cover-title">제목</label>
      <input id="cover-title" type="text" maxLength={200} value={title} disabled={busy} onChange={(e) => setTitle(e.target.value)} />
      <label htmlFor="cover-subtitle">부제 <span className="hint">(예: 미나리·야채·볶음밥 무한리필)</span></label>
      <input id="cover-subtitle" type="text" maxLength={100} value={subtitle} disabled={busy} onChange={(e) => setSubtitle(e.target.value)} />
      <div className="actions">
        <button className="btn primary grow" disabled={busy || !selected.length || !title.trim()} onClick={generate}>
          {busy ? "만드는 중…" : "만들기"}
        </button>
      </div>
      {error && <p className="notice error" role="alert">{error}</p>}
      {url && <>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={url} alt="생성한 대표 이미지 미리보기" width={900} height={900} style={{ display: "block", width: "100%", height: "auto", borderRadius: 8, marginTop: 16 }} />
        <p className="muted">저장한 이미지를 네이버 글 맨 앞에 넣어 주세요. 휴대폰에서 저장이 안 되면 이미지를 길게 누르거나 공유 메뉴를 이용하세요.</p>
        <div className="actions">
          <a className="btn grow" href={url} download="대표이미지.jpg">저장</a>
          {canShare && <button className="btn grow" disabled={busy} onClick={share}>파일 공유</button>}
        </div>
      </>}
    </section>
  );
}
