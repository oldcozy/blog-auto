"use client";

import { useEffect, useRef, useState } from "react";

import { api, type CoverStyle, type Post } from "@/lib/api";
import { shrinkPhotos } from "@/lib/photoPrep";
import { canShareFiles, fetchAsFile, shareFiles } from "@/lib/share";

const newSeed = () => Math.floor(Math.random() * 1_000_000_000);
const MAX_SLOTS = 4;

/** 대표 이미지 칸 하나: 글 사진이거나, 기기에서 새로 고른 사진(대표 이미지에만 쓰고 글에는 더하지 않음). */
type Slot =
  | { kind: "post"; key: string; id: number; url: string; label: string }
  | { kind: "new"; key: string; file: File; url: string; label: string; blur: boolean };

type PostPhoto = Post["photos"][number];

const postSlot = (photo: PostPhoto): Slot => ({
  kind: "post",
  key: `p${photo.id}`,
  id: photo.id,
  url: photo.url,
  label: `글 사진 ${photo.position}`,
});

let newKey = 0;

/** 꾸밈 스타일 묶음(서버의 group). 랜덤(묶음 없음)이 맨 위, 그다음 새 스타일 → 기본 띠 → 예전 꾸밈. */
const STYLE_GROUPS: { group: string; title: string }[] = [
  { group: "", title: "" },
  { group: "new", title: "새 스타일" },
  { group: "basic", title: "기본 띠" },
  { group: "classic", title: "예전 꾸밈" },
];

/**
 * 대표 이미지: 사진 1~4장과 문구로 서버가 900×900 이미지를 만든다. 휴대폰에 저장해 네이버 글 맨 앞에 넣는다.
 * 사진은 글 사진에서 고르거나 [사진 추가]로 기기에서 새로 넣는다(새 사진은 글 사진에 더하지 않고, 다시 만들 때 같은 파일을 다시 보낸다).
 * 이미지는 칸을 펼쳤을 때만 받는다(볼 때마다 통째로 받지 않게). onDone은 저장/공유했을 때 부른다(올리는 순서 체크).
 */
export function CoverMaker({ post, onDone }: { post: Post; onDone?: () => void }) {
  const [open, setOpen] = useState(false);
  const [slots, setSlots] = useState<Slot[]>(() => post.photos.slice(0, MAX_SLOTS).map(postSlot));
  const [adding, setAdding] = useState(false);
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
  const fileInput = useRef<HTMLInputElement>(null);
  const previews = useRef(new Set<string>()); // 새 사진 미리보기 주소(화면을 떠날 때 놓아준다)

  useEffect(() => setCanShare(canShareFiles()), []);

  useEffect(() => {
    const made = previews.current;
    return () => made.forEach((url) => URL.revokeObjectURL(url));
  }, []);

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
  const full = slots.length >= MAX_SLOTS;
  const slotIndex = (key: string) => slots.findIndex((slot) => slot.key === key);

  function toggle(photo: PostPhoto) {
    const key = `p${photo.id}`;
    setSlots((current) =>
      current.some((slot) => slot.key === key)
        ? current.filter((slot) => slot.key !== key)
        : current.length < MAX_SLOTS
          ? [...current, postSlot(photo)]
          : current,
    );
  }

  function remove(key: string) {
    const gone = slots.find((slot) => slot.key === key);
    if (gone?.kind === "new") {
      URL.revokeObjectURL(gone.url);
      previews.current.delete(gone.url);
    }
    setSlots((current) => current.filter((slot) => slot.key !== key));
  }

  function move(key: string, step: -1 | 1) {
    setSlots((current) => {
      const from = current.findIndex((slot) => slot.key === key);
      const to = from + step;
      if (from < 0 || to < 0 || to >= current.length) return current;
      const next = [...current];
      [next[from], next[to]] = [next[to], next[from]];
      return next;
    });
  }

  function setBlur(key: string, blur: boolean) {
    setSlots((current) => current.map((slot) => (slot.key === key && slot.kind === "new" ? { ...slot, blur } : slot)));
  }

  async function addFiles(list: FileList | null) {
    const picked = Array.from(list ?? []);
    if (fileInput.current) fileInput.current.value = ""; // 같은 사진을 다시 고를 수 있게
    if (!picked.length) return;
    const room = MAX_SLOTS - slots.length;
    if (room <= 0) {
      setError("사진은 4장까지 넣을 수 있어요. 하나를 빼고 다시 골라 주세요.");
      return;
    }
    setError("");
    setMessage(picked.length > room ? `4장까지만 들어가서 앞의 ${room}장만 넣었어요.` : "");
    setAdding(true);
    try {
      // 업로드 화면과 같이 브라우저에서 먼저 줄인다(HEIC 등 못 여는 형식은 그대로 보내고 서버가 바꾼다)
      const files = await shrinkPhotos(picked.slice(0, room));
      const added: Slot[] = files.map((photo) => {
        const url = URL.createObjectURL(photo);
        previews.current.add(url);
        newKey += 1;
        return { kind: "new", key: `n${newKey}`, file: photo, url, label: "새 사진", blur: false };
      });
      setSlots((current) => [...current, ...added].slice(0, MAX_SLOTS));
    } catch {
      setError("사진을 읽지 못했어요. 다른 사진을 골라 주세요.");
    } finally {
      setAdding(false);
    }
  }

  async function generate(options: { style: string; previous_style?: string }) {
    setBusy(true);
    setError("");
    setMessage("");
    setFile(null);
    try {
      const common = { title, subtitle, style: options.style, previous_style: options.previous_style, seed: newSeed() };
      const extras = slots.filter((slot): slot is Extract<Slot, { kind: "new" }> => slot.kind === "new");
      const result = extras.length
        ? await api.createCoverWithPhotos(post.id, {
            ...common,
            slots: slots.map((slot) => (slot.kind === "post" ? `p${slot.id}` : `e${extras.indexOf(slot)}`)),
            extra: extras.map((slot) => ({ file: slot.file, blur: slot.blur })),
          })
        : await api.createCover(post.id, {
            ...common,
            photo_ids: slots.flatMap((slot) => (slot.kind === "post" ? [slot.id] : [])),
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
  const canMake = !busy && !adding && slots.length > 0 && Boolean(title.trim());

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
            <span className="hint">
              최대 4장. 글 사진을 누르거나 [사진 추가]로 다른 사진을 넣어요. 새로 넣은 사진은 대표 이미지에만 쓰고 글에는 더하지 않아요.
            </span>
          </span>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(72px, 1fr))", gap: 6, marginTop: 8 }}>
            {post.photos.map((photo) => {
              const at = slotIndex(`p${photo.id}`);
              return (
                <button
                  key={photo.id}
                  type="button"
                  aria-pressed={at >= 0}
                  aria-label={`사진 ${photo.position}${at >= 0 ? `, ${at + 1}번 칸` : " 넣기"}`}
                  disabled={busy || (full && at < 0)}
                  onClick={() => toggle(photo)}
                  style={{
                    padding: 0,
                    border: `3px solid ${at >= 0 ? "var(--green)" : "transparent"}`,
                    borderRadius: 6,
                    position: "relative",
                    background: "none",
                    cursor: "pointer",
                    opacity: full && at < 0 ? 0.4 : 1,
                  }}
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={photo.url}
                    alt=""
                    loading="lazy"
                    style={{ width: "100%", aspectRatio: "1", objectFit: "cover", display: "block", borderRadius: 3 }}
                  />
                  {at >= 0 && <SlotNumber n={at + 1} />}
                </button>
              );
            })}
          </div>
          <input
            ref={fileInput}
            type="file"
            accept="image/*,.heic,.heif"
            multiple
            hidden
            onChange={(e) => addFiles(e.target.files)}
          />
          <div className="actions" style={{ marginTop: 8 }}>
            <button type="button" className="btn small" disabled={busy || adding || full} onClick={() => fileInput.current?.click()}>
              {adding ? "사진 준비 중…" : "+ 사진 추가"}
            </button>
          </div>

          {slots.length > 0 && (
            <>
              <span className="label">
                들어갈 순서
                <span className="hint">1번이 가장 크게 들어가요. 화살표로 순서를 바꿔요</span>
              </span>
              <ol style={{ listStyle: "none", padding: 0, margin: "8px 0 0", display: "grid", gap: 6 }}>
                {slots.map((slot, index) => (
                  <li key={slot.key} style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <span style={{ position: "relative", width: 56, flex: "none" }}>
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={slot.url}
                        alt=""
                        style={{
                          width: 56,
                          height: 56,
                          objectFit: "cover",
                          display: "block",
                          borderRadius: 4,
                          background: "var(--canvas)",
                        }}
                      />
                      <SlotNumber n={index + 1} />
                    </span>
                    <span style={{ flex: 1, minWidth: 0 }}>
                      <span className="small" style={{ display: "block" }}>
                        {slot.label}
                      </span>
                      {slot.kind === "new" && (
                        <label className="small" style={{ display: "inline-flex", alignItems: "center", gap: 4, margin: 0, fontWeight: 400 }}>
                          <input type="checkbox" checked={slot.blur} disabled={busy} onChange={(e) => setBlur(slot.key, e.target.checked)} />
                          얼굴 가리기
                        </label>
                      )}
                    </span>
                    <button
                      type="button"
                      className="btn small"
                      aria-label={`${index + 1}번 칸을 앞으로`}
                      disabled={busy || index === 0}
                      onClick={() => move(slot.key, -1)}
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      className="btn small"
                      aria-label={`${index + 1}번 칸을 뒤로`}
                      disabled={busy || index === slots.length - 1}
                      onClick={() => move(slot.key, 1)}
                    >
                      ↓
                    </button>
                    <button type="button" className="btn small" disabled={busy} onClick={() => remove(slot.key)}>
                      빼기
                    </button>
                  </li>
                ))}
              </ol>
            </>
          )}
          <p className="muted small" aria-live="polite" style={{ margin: "6px 0 0" }}>
            {slots.length}/4장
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
              <div role="radiogroup" aria-labelledby={`cover-style-${post.id}`}>
                {STYLE_GROUPS.map(({ group, title }) => {
                  const items = styles.filter((item) => (item.group ?? "") === group);
                  if (!items.length) return null;
                  return (
                    <div key={group || "top"} style={{ marginTop: group ? 10 : 6 }}>
                      {title && <span className="muted small" style={{ display: "block", marginBottom: 4 }}>{title}</span>}
                      <div className="chips">
                        {items.map((item) => (
                          <button
                            key={item.id}
                            type="button"
                            role="radio"
                            className="chip"
                            aria-checked={style === item.id}
                            disabled={busy}
                            onClick={() => setStyle(item.id)}
                          >
                            {item.label.replace(/^기본: /, "")}
                          </button>
                        ))}
                      </div>
                    </div>
                  );
                })}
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

/** 칸 번호 표시(사진 왼쪽 위 동그라미). */
function SlotNumber({ n }: { n: number }) {
  return (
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
        textAlign: "center",
      }}
    >
      {n}
    </span>
  );
}
