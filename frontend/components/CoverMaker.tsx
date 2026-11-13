"use client";

import { useEffect, useState } from "react";

import { api, type CoverStyle, type Post } from "@/lib/api";
import { canShareFiles, fetchAsFile, shareFiles } from "@/lib/share";

const newSeed = () => Math.floor(Math.random() * 1_000_000_000);

/**
 * 대표 이미지: 사진 1~4장과 문구로 서버가 900×900 이미지를 만든다. 휴대폰에 저장해 네이버 글 맨 앞에 넣는다.
 * 이미지는 칸을 펼쳤을 때만 받는다(볼 때마다 통째로 받지 않게). onDone은 저장/공유했을 때 부른다(올리는 순서 체크).
 */
export function CoverMaker({ post, onDone }: { post: Post; onDone?: () => void }) {
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState(() => post.photos.slice(0, 4).map((photo) => photo.id));
  const [title, setTitle] = useState((post.store_name || post.place).slice(0, 200));
  const [subtitle, setSubtitle] = useState("");
  const [styles, setStyles] = useState<CoverStyle[]>([]);
  const [style, setStyle] = useState("random");
  const [made, setMade] = useState<{ url: string; style?: string; label?: string } | null>(null);
  const [savedVisible, setSavedVisible] = useState(true); // 예전에 만든 이미지가 있는지(없으면 img가 실패해 숨긴다)
  const [file, setFile] = useState<File | null>(null); // 공유 준비된 파일
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [canShare, setCanShare] = useState(false);

  useEffect(() => setCanShare(canShareFiles()), []);

  useEffect(() => {
    if (!open || styles.length) return;
    let active = true;
    api.coverStyles().then((list) => {
      if (active) setStyles(list);
    });
    return () => {
      active = false;
    };
  }, [open, styles.length]);

  const savedUrl = `/api/posts/${post.id}/cover`;
  const imageUrl = made ? made.url : savedVisible ? savedUrl : "";

  function toggle(id: number) {
    setSelected((current) =>
      current.includes(id) ? current.filter((value) => value !== id) : current.length < 4 ? [...current, id] : current,
    );
  }

  async function generate(options: { style: string; previous_style?: string }) {
    setBusy(true);
    setError("");
    setMessage("");
    setFile(null);
    try {
      const result = await api.createCover(post.id, {
        photo_ids: selected,
        title,
        subtitle,
        style: options.style,
        previous_style: options.previous_style,
        seed: newSeed(),
      });
      // 같은 주소에 새 이미지가 덮어써지므로 브라우저가 예전 이미지를 쓰지 않게 주소를 바꾼다
      // (새 백엔드는 주소에 ?v=를 붙여 준다)
      const url = result.url.includes("?") ? result.url : `${result.url}?v=${Date.now()}`;
      setMade({ url, style: result.style, label: result.style_label });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function share() {
    if (!imageUrl) return;
    setError("");
    try {
      const ready = file ?? (await fetchAsFile(imageUrl, "대표이미지.jpg"));
      setFile(ready);
      const result = await shareFiles([ready], "대표 이미지");
      if (result === "shared") {
        setMessage("공유했어요. 사진 앱에 저장한 뒤 네이버 글 맨 앞에 넣어 주세요.");
        onDone?.();
      } else if (result === "needs-tap") setMessage("이미지를 준비했어요. 공유 버튼을 한 번 더 눌러 주세요.");
      else if (result === "unsupported") setError("이 브라우저는 공유가 안 돼요. 저장 버튼을 써 주세요.");
    } catch {
      setError("공유하지 못했어요. 저장 버튼을 쓰거나 이미지를 길게 눌러 저장해 주세요.");
    }
  }

  const lastStyle = made?.style;
  const canMake = !busy && selected.length > 0 && Boolean(title.trim());

  return (
    <details className="cover" open={open} onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
      <summary>{open ? "대표 이미지 접기" : "대표 이미지 만들기 / 보기"}</summary>
      {open && (
        <div>
          {imageUrl && (
            <figure style={{ margin: "8px 0 0" }}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={imageUrl}
                alt="대표 이미지 미리보기"
                width={900}
                height={900}
                style={{ display: "block", width: "100%", height: "auto", borderRadius: 6, background: "var(--canvas)" }}
                onError={() => {
                  if (!made) setSavedVisible(false);
                }}
              />
              <figcaption className="muted small" style={{ marginTop: 6 }}>
                {made ? (made.label ? `이번 스타일: ${made.label}` : "새로 만든 이미지") : "예전에 만든 이미지"}
              </figcaption>
            </figure>
          )}

          {imageUrl && (
            <div className="actions">
              {canShare && (
                <button type="button" className="btn primary grow" disabled={busy} onClick={share}>
                  {file ? "공유하기 (사진에 저장)" : "공유 (사진에 저장)"}
                </button>
              )}
              <a
                className={`btn grow${canShare ? "" : " primary"}`}
                href={imageUrl}
                download="대표이미지.jpg"
                onClick={() => onDone?.()}
              >
                파일로 저장
              </a>
            </div>
          )}
          {message && (
            <p className="muted small" role="status">
              {message}
            </p>
          )}

          {made && (
            <div className="actions">
              <button
                type="button"
                className="btn soft grow"
                disabled={!canMake}
                onClick={() => generate({ style: "random", previous_style: lastStyle })}
              >
                {busy ? "만드는 중…" : "다른 스타일로 다시 만들기"}
              </button>
              {lastStyle && (
                <button type="button" className="btn grow" disabled={!canMake} onClick={() => generate({ style: lastStyle })}>
                  같은 스타일로 다시 섞기
                </button>
              )}
            </div>
          )}

          <hr className="divide" />
          <span className="label" style={{ marginTop: 0 }}>
            사진 고르기
            <span className="hint">최대 4장. 누른 순서대로 배치돼요. 순서를 바꾸려면 선택을 풀고 다시 누르세요.</span>
          </span>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(72px, 1fr))", gap: 6, marginTop: 8 }}>
            {post.photos.map((photo) => {
              const order = selected.indexOf(photo.id);
              return (
                <button
                  key={photo.id}
                  type="button"
                  aria-pressed={order >= 0}
                  aria-label={`사진 ${photo.position}${order >= 0 ? `, 선택 순서 ${order + 1}` : " 선택"}`}
                  disabled={busy || (selected.length >= 4 && order < 0)}
                  onClick={() => toggle(photo.id)}
                  style={{
                    padding: 0,
                    border: `3px solid ${order >= 0 ? "var(--green)" : "transparent"}`,
                    borderRadius: 6,
                    position: "relative",
                    background: "none",
                    cursor: "pointer",
                    opacity: selected.length >= 4 && order < 0 ? 0.4 : 1,
                  }}
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={photo.url}
                    alt=""
                    loading="lazy"
                    style={{ width: "100%", aspectRatio: "1", objectFit: "cover", display: "block", borderRadius: 3 }}
                  />
                  {order >= 0 && (
                    <span
                      style={{
                        position: "absolute",
                        top: 4,
                        left: 4,
                        background: "var(--green)",
                        color: "#fff",
                        borderRadius: 999,
                        minWidth: 22,
                        padding: "0 6px",
                        fontSize: 13,
                        fontWeight: 800,
                      }}
                    >
                      {order + 1}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
          <p className="muted small" aria-live="polite" style={{ margin: "6px 0 0" }}>
            {selected.length}/4장 선택
          </p>

          <label htmlFor={`cover-title-${post.id}`}>
            큰 글씨
            <span className="hint">가게 이름이나 장소. 짧을수록 잘 보여요</span>
          </label>
          <input id={`cover-title-${post.id}`} type="text" maxLength={200} value={title} disabled={busy} onChange={(e) => setTitle(e.target.value)} />
          <label htmlFor={`cover-subtitle-${post.id}`}>
            작은 글씨
            <span className="hint">선택. 예: 미나리·야채·볶음밥 무한리필</span>
          </label>
          <input id={`cover-subtitle-${post.id}`} type="text" maxLength={100} value={subtitle} disabled={busy} onChange={(e) => setSubtitle(e.target.value)} />

          {styles.length > 0 && (
            <>
              <span className="label" id={`cover-style-${post.id}`}>
                꾸밈 스타일
                <span className="hint">랜덤이면 만들 때마다 다른 모양이 나와요</span>
              </span>
              <div className="chips" role="radiogroup" aria-labelledby={`cover-style-${post.id}`}>
                {styles.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    role="radio"
                    className="chip"
                    aria-checked={style === item.id}
                    disabled={busy}
                    onClick={() => setStyle(item.id)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </>
          )}

          <div className="actions">
            <button type="button" className={`btn grow${made ? "" : " primary"}`} disabled={!canMake} onClick={() => generate({ style })}>
              {busy ? "만드는 중…" : made || (savedVisible && !made) ? "이 설정으로 새로 만들기" : "만들기"}
            </button>
          </div>
          {error && (
            <p className="notice error" role="alert">
              {error}
            </p>
          )}
        </div>
      )}
    </details>
  );
}
