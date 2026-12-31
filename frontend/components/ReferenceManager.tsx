"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";

import { api, type Reference } from "@/lib/api";

/**
 * 참고 블로그 관리: 공개 네이버 블로그 글 주소를 넣으면 서버가 구성 뼈대(정렬, 강조, 줄 길이, 사진 배치)만 뽑아 저장한다.
 * 저장한 글은 새 글 화면의 '참고 블로그 선택'에서 제목을 눌러 고른다.
 */
export function ReferenceManager() {
  const [refs, setRefs] = useState<Reference[] | null>(null);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(""); // 목록을 못 읽음
  const [saveError, setSaveError] = useState("");
  const [removeError, setRemoveError] = useState("");
  const [saved, setSaved] = useState(false);
  const result = useRef<HTMLParagraphElement>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);

  useEffect(() => {
    api
      .listReferences()
      .then(setRefs)
      .catch((e: Error) => setError(e.message));
  }, []);

  // 새 항목이 위에 끼면 버튼 자리가 밀릴 수 있어 결과가 보이게 맞춘다
  useEffect(() => {
    if (saved || saveError) result.current?.scrollIntoView({ block: "nearest" });
  }, [saved, saveError]);

  async function add(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setSaveError("");
    setSaved(false);
    try {
      const created = await api.createReference(url.trim());
      setRefs((current) => [...(current ?? []), created]);
      setUrl("");
      setSaved(true);
    } catch (e) {
      setSaveError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: number) {
    setBusy(true);
    setRemoveError("");
    setSaved(false);
    try {
      await api.deleteReference(id);
      setRefs((current) => (current ?? []).filter((ref) => ref.id !== id));
      setConfirming(null);
    } catch (e) {
      setRemoveError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="refs-heading">
      <h2 id="refs-heading">참고 블로그</h2>
      <p className="card-sub">
        꾸밈이 마음에 드는 네이버 블로그 글 주소를 넣으면 문장은 빼고 구성 뼈대(정렬, 강조 색, 줄 길이, 사진과 글의 배치)만 저장해요.
        새 글의 &apos;참고 블로그 선택&apos;에서 글 제목을 누르면 그 구성으로 꾸며요.
      </p>
      {error && <p className="notice error">{error}</p>}
      {refs === null && !error && <p className="muted">불러오는 중…</p>}

      {refs && refs.length > 0 && (
        <ul className="item-list">
          {refs.map((ref) => (
            <li key={ref.id}>
              <strong style={{ overflowWrap: "anywhere" }}>{ref.title}</strong>
              <p className="muted small" style={{ margin: "2px 0 0", overflowWrap: "anywhere" }}>
                <a href={ref.url} target="_blank" rel="noreferrer">
                  {ref.url}
                </a>
              </p>
              {open === ref.id && (
                <pre className="sample-body" style={{ whiteSpace: "pre-wrap", fontSize: 12, maxHeight: "none", fontFamily: "inherit" }}>
                  {ref.skeleton}
                </pre>
              )}
              {confirming === ref.id ? (
                <div className="confirm" role="alert">
                  <p>이 참고 글을 지울까요? 이 글을 골랐던 글은 다시 쓸 때 남은 참고 글을 쓰고, 남은 것이 없으면 담백하게 써요.</p>
                  {removeError && <p className="notice error">{removeError}</p>}
                  <div className="actions">
                    <button className="btn danger solid grow" disabled={busy} onClick={() => remove(ref.id)}>
                      삭제하기
                    </button>
                    <button className="btn grow" disabled={busy} onClick={() => setConfirming(null)}>
                      그만두기
                    </button>
                  </div>
                </div>
              ) : (
                <div style={{ display: "flex", gap: 16, marginTop: 4 }}>
                  <button type="button" className="link-btn" style={{ minHeight: 40, minWidth: 40 }} onClick={() => setOpen(open === ref.id ? null : ref.id)}>
                    {open === ref.id ? "뼈대 접기" : "뼈대 보기"}
                  </button>
                  <button
                    type="button"
                    className="link-btn danger"
                    style={{ minHeight: 40, minWidth: 40 }}
                    disabled={busy}
                    onClick={() => {
                      setRemoveError("");
                      setConfirming(ref.id);
                    }}
                  >
                    삭제
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={add}>
        <hr className="divide" />
        <label htmlFor="reference-url" style={{ marginTop: 0 }}>
          글 주소
          <span className="hint">공개된 네이버 블로그 글. 예: https://m.blog.naver.com/아이디/글번호</span>
        </label>
        <input
          id="reference-url"
          type="url"
          inputMode="url"
          value={url}
          onChange={(e) => {
            setUrl(e.target.value);
            setSaved(false);
          }}
          disabled={busy}
        />
        {saveError && (
          <p ref={result} className="notice error" role="alert">
            {saveError}
          </p>
        )}
        <div className="actions">
          <button type="submit" className="btn primary grow" disabled={busy || url.trim().length < 10}>
            {busy ? "읽는 중…" : "참고 글 등록"}
          </button>
        </div>
        {saved && (
          <p ref={result} className="notice ok" role="status">
            넣었어요. 새 글에서 고를 수 있어요.
          </p>
        )}
      </form>
    </section>
  );
}
