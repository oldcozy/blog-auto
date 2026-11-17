"use client";

import { useEffect, useRef, useState } from "react";

import { api, type CoverMove, type CoverPosition, type CoverStyle, type Post } from "@/lib/api";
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

/** 정해진 자리 이름(서버 ANCHORS) → 화면 글자 */
const ANCHOR_LABEL: Record<string, string> = { top: "위", bottom: "아래", left: "왼쪽", right: "오른쪽" };

/** 스타일마다 꾸밈을 옮기는 방법 안내 */
const MOVE_HINT: Record<CoverMove, string> = {
  free: "글씨 덩어리를 끌어서 옮길 수 있어요. 놓으면 그 자리로 다시 그려요.",
  band: "가로 띠라 위아래로만 옮겨져요. 끌어서 놓으면 다시 그려요.",
  corner: "모서리 라벨이라 놓은 곳에서 가장 가까운 모서리에 붙어요.",
  anchor: "틀이 정해진 스타일이라 끌 수 없어요. 아래에서 자리를 골라 주세요.",
};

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
  const defaultTitle = (post.store_name || post.place).slice(0, 200);
  const [title, setTitle] = useState(defaultTitle);
  const [subtitle, setSubtitle] = useState("");
  const [styles, setStyles] = useState<CoverStyle[]>([]);
  const [style, setStyle] = useState("random");
  const [made, setMade] = useState<{
    url: string;
    style?: string;
    label?: string;
    seed?: number;
    box?: [number, number, number, number] | null;
    move?: CoverMove;
    anchor?: string | null;
    moved?: boolean; // 처음 자리에서 옮겼는지([위치 초기화] 보이기)
    position?: CoverPosition | null; // 끌어 놓은 자리(같은 스타일로 다시 섞을 때 유지)
    content?: string; // 만들 때의 사진·글씨(바뀌었으면 [바꾼 사진·글씨로 다시 그리기]를 켠다)
  } | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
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

  /** 기기에서 새로 넣은 사진 전체의 얼굴 가리기(새로 넣는 사진도 같은 값으로). */
  function setNewBlur(blur: boolean) {
    setSlots((current) => current.map((slot) => (slot.kind === "new" ? { ...slot, blur } : slot)));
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
      const blurNew = slots.some((slot) => slot.kind === "new" && slot.blur);
      const files = await shrinkPhotos(picked.slice(0, room));
      const added: Slot[] = files.map((photo) => {
        const url = URL.createObjectURL(photo);
        previews.current.add(url);
        newKey += 1;
        return { kind: "new", key: `n${newKey}`, file: photo, url, label: "새 사진", blur: blurNew };
      });
      setSlots((current) => [...current, ...added].slice(0, MAX_SLOTS));
    } catch {
      setError("사진을 읽지 못했어요. 다른 사진을 골라 주세요.");
    } finally {
      setAdding(false);
    }
  }

  /**
   * 만들기. seed를 주지 않으면 새로 뽑는다(새 모양). 위치만 바꿀 때는 같은 스타일·seed에 position/anchor를 준다.
   * 스타일을 바꾸거나 새로 만들면 위치는 처음 자리로 돌아간다(position 없이 보냄).
   */
  async function generate(options: {
    style: string;
    previous_style?: string;
    seed?: number;
    position?: CoverPosition | null;
    anchor?: string | null;
    content?: { slots: Slot[]; title: string; subtitle: string }; // 없으면 지금 화면 값
  }) {
    const use = options.content ?? { slots, title, subtitle };
    setBusy(true);
    setError("");
    setMessage("");
    setFile(null);
    const seed = options.seed ?? newSeed();
    try {
      const common = {
        title: use.title,
        subtitle: use.subtitle,
        style: options.style,
        previous_style: options.previous_style,
        seed,
        position: options.position ?? null,
        anchor: options.anchor ?? null,
      };
      const extras = use.slots.filter((slot): slot is Extract<Slot, { kind: "new" }> => slot.kind === "new");
      const result = extras.length
        ? await api.createCoverWithPhotos(post.id, {
            ...common,
            slots: use.slots.map((slot) => (slot.kind === "post" ? `p${slot.id}` : `e${extras.indexOf(slot)}`)),
            extra: extras.map((slot) => ({ file: slot.file, blur: slot.blur })),
          })
        : await api.createCover(post.id, {
            ...common,
            photo_ids: use.slots.flatMap((slot) => (slot.kind === "post" ? [slot.id] : [])),
          });
      // 같은 주소에 새 이미지가 덮어써지므로 브라우저가 예전 이미지를 쓰지 않게 주소를 바꾼다
      // (새 백엔드는 주소에 ?v=를 붙여 준다)
      const url = result.url.includes("?") ? result.url : `${result.url}?v=${Date.now()}`;
      setMade({
        url,
        style: result.style,
        label: result.style_label,
        seed,
        box: result.box ?? null,
        move: result.move,
        anchor: result.anchor ?? null,
        moved: Boolean(options.position || options.anchor),
        position: options.position ?? null,
        content: contentKey(use.slots, use.title, use.subtitle),
      });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      updateDrag(null);
    }
  }

  /** 지금 자리(끌어 놓은 곳·정해진 자리·모서리)를 다시 그릴 때 그대로 보내는 값. */
  function keepPlace() {
    if (!made) return {};
    if (made.move === "anchor" || made.move === "corner") return { anchor: made.moved ? made.anchor : null };
    return { position: made.position ?? null };
  }

  /** ① 같은 스타일로 다시 섞기: 스타일·위치 그대로, 색·꾸밈 변형(seed)만 새로. */
  function remix() {
    if (!made?.style) return;
    generate({ style: made.style, ...keepPlace() });
  }

  /** ② 다른 스타일로: 직전과 다른 스타일을 무작위로(또는 고른 스타일로). 위치는 처음 자리. */
  function changeStyle(next: string) {
    setStyle(next);
    if (!made) return; // 처음 만들기 전에는 고르기만
    generate({ style: next, previous_style: next === "random" ? made.style : undefined });
  }

  /** 사진·글씨만 바꾼 대로 다시 그린다(스타일·색·위치 그대로). */
  function applyContent() {
    if (!made?.style) return;
    generate({ style: made.style, seed: made.seed, ...keepPlace() });
  }

  /** ③ 처음부터 다시: 사진·글씨·스타일·위치를 모두 처음 값으로 돌리고 새로 만든다. */
  function startOver() {
    setConfirmReset(false);
    previews.current.forEach((url) => URL.revokeObjectURL(url));
    previews.current.clear();
    const first = { slots: post.photos.slice(0, MAX_SLOTS).map(postSlot), title: defaultTitle, subtitle: "" };
    setSlots(first.slots);
    setTitle(first.title);
    setSubtitle("");
    setStyle("random");
    generate({ style: "random", content: first });
  }

  /** 꾸밈 위치만 바꿔 다시 그린다(같은 스타일·같은 seed). */
  function reposition(change: { position?: CoverPosition; anchor?: string } | null) {
    if (!made?.style || made.seed === undefined) return;
    generate({ style: made.style, seed: made.seed, position: change?.position, anchor: change?.anchor });
  }

  // ---- 미리보기 위 꾸밈 끌기(마우스·손가락 공용: Pointer Events) ----
  const frame = useRef<HTMLDivElement>(null);
  const dragFrom = useRef<{ x: number; y: number } | null>(null);
  const [drag, setDrag] = useState<{ dx: number; dy: number } | null>(null);
  const dragRef = useRef<{ dx: number; dy: number } | null>(null);
  const nudgeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const canDrag = Boolean(made?.box && (made.move === "free" || made.move === "band" || made.move === "corner"));

  function limit(dx: number, dy: number) {
    const box = made?.box;
    if (!box) return { dx: 0, dy: 0 };
    // 꾸밈이 사진 밖(화면 밖)으로 나가지 않게, 띠는 위아래로만
    const x = made?.move === "band" ? 0 : Math.min(Math.max(dx, -box[0]), 1 - box[2]);
    const y = Math.min(Math.max(dy, -box[1]), 1 - box[3]);
    return { dx: x, dy: y };
  }

  function updateDrag(next: { dx: number; dy: number } | null) {
    dragRef.current = next;
    setDrag(next);
  }

  function commitDrag() {
    const box = made?.box;
    const moved = dragRef.current;
    if (!box || !moved || (Math.abs(moved.dx) < 0.01 && Math.abs(moved.dy) < 0.01)) {
      updateDrag(null);
      return;
    }
    const clamp = (v: number) => Math.min(1, Math.max(0, Math.round(v * 1000) / 1000));
    reposition({ position: { x: clamp((box[0] + box[2]) / 2 + moved.dx), y: clamp((box[1] + box[3]) / 2 + moved.dy) } });
  }

  function onPointerDown(e: React.PointerEvent<HTMLDivElement>) {
    if (busy || !canDrag) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragFrom.current = { x: e.clientX, y: e.clientY };
    updateDrag({ dx: 0, dy: 0 });
  }

  function onPointerMove(e: React.PointerEvent<HTMLDivElement>) {
    const from = dragFrom.current;
    const rect = frame.current?.getBoundingClientRect();
    if (!from || !rect) return;
    updateDrag(limit((e.clientX - from.x) / rect.width, (e.clientY - from.y) / rect.height));
  }

  function onPointerUp() {
    if (!dragFrom.current) return;
    dragFrom.current = null;
    commitDrag();
  }

  /** 키보드: 화살표로 조금씩 옮기고 잠시 멈추면 다시 그린다. */
  function onKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    const step = e.shiftKey ? 0.1 : 0.03;
    const keys: Record<string, [number, number]> = {
      ArrowLeft: [-step, 0],
      ArrowRight: [step, 0],
      ArrowUp: [0, -step],
      ArrowDown: [0, step],
    };
    const delta = keys[e.key];
    if (!delta || busy) return;
    e.preventDefault();
    const current = dragRef.current ?? { dx: 0, dy: 0 };
    updateDrag(limit(current.dx + delta[0], current.dy + delta[1]));
    if (nudgeTimer.current) clearTimeout(nudgeTimer.current);
    nudgeTimer.current = setTimeout(commitDrag, 700);
  }

  useEffect(
    () => () => {
      if (nudgeTimer.current) clearTimeout(nudgeTimer.current);
    },
    [],
  );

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

  const canMake = !busy && !adding && slots.length > 0 && Boolean(title.trim());
  const contentChanged = Boolean(made?.content) && made?.content !== contentKey(slots, title, subtitle);

  /** 꾸밈 스타일 고르기(15종 묶음). 만든 뒤에는 누르면 바로 그 스타일로 다시 그린다(②와 같은 동작). */
  const styleChips = styles.length > 0 && (
    <>
      <span className="label" id={`cover-style-${post.id}`}>
        {made ? "스타일 직접 고르기" : "꾸밈 스타일"}
        <span className="hint">
          {made
            ? "누르면 바로 그 스타일로 다시 그려요. 위치는 처음 자리로 돌아가요"
            : "랜덤이면 만들 때마다 다른 모양이 나와요"}
        </span>
      </span>
      <div role="radiogroup" aria-labelledby={`cover-style-${post.id}`}>
        {STYLE_GROUPS.map(({ group, title: groupTitle }) => {
          // 만든 뒤의 '랜덤'은 [다른 스타일로]와 같아 빼고, 지금 스타일에 표시한다
          const items = styles.filter((item) => (item.group ?? "") === group && !(made && item.id === "random"));
          if (!items.length) return null;
          return (
            <div key={group || "top"} style={{ marginTop: group ? 10 : 6 }}>
              {groupTitle && <span className="muted small" style={{ display: "block", marginBottom: 4 }}>{groupTitle}</span>}
              <div className="chips">
                {items.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    role="radio"
                    className="chip"
                    aria-checked={(made?.style ?? style) === item.id}
                    disabled={busy || (Boolean(made) && !canMake)}
                    onClick={() => (made?.style === item.id ? undefined : changeStyle(item.id))}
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
  );

  return (
    <details className="cover" open={open} onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
      <summary>{open ? "대표 이미지 접기" : "대표 이미지 만들기 / 보기"}</summary>
      {open && (
        <div>
          {imageUrl && (
            <figure style={{ margin: "8px 0 0" }}>
              <div ref={frame} style={{ position: "relative" }}>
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
                {canDrag && made?.box && (
                  <div
                    role="button"
                    tabIndex={0}
                    aria-label="꾸밈 위치. 끌거나 화살표 키로 옮겨요"
                    aria-disabled={busy}
                    onPointerDown={onPointerDown}
                    onPointerMove={onPointerMove}
                    onPointerUp={onPointerUp}
                    onPointerCancel={() => {
                      dragFrom.current = null;
                      updateDrag(null);
                    }}
                    onKeyDown={onKeyDown}
                    style={{
                      position: "absolute",
                      left: `${(made.box[0] + (drag?.dx ?? 0)) * 100}%`,
                      top: `${(made.box[1] + (drag?.dy ?? 0)) * 100}%`,
                      width: `${(made.box[2] - made.box[0]) * 100}%`,
                      height: `${(made.box[3] - made.box[1]) * 100}%`,
                      border: "2px dashed var(--accent)",
                      borderRadius: 6,
                      background: drag ? "rgba(255, 255, 255, 0.18)" : "transparent",
                      cursor: busy ? "progress" : drag ? "grabbing" : "grab",
                      touchAction: "none", // 손가락으로 끌 때 화면이 스크롤되지 않게
                      opacity: busy ? 0.5 : 1,
                    }}
                  />
                )}
              </div>
              <figcaption className="muted small" style={{ marginTop: 6 }}>
                {made ? (made.label ? `이번 스타일: ${made.label}` : "새로 만든 이미지") : "예전에 만든 이미지"}
                {made?.move && <span style={{ display: "block" }}>{busy && made.box ? "옮긴 자리로 다시 그리는 중…" : MOVE_HINT[made.move]}</span>}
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

          {made?.move === "anchor" && made.style && (
            <div className="chips" role="radiogroup" aria-label="꾸밈 자리" style={{ marginTop: 8 }}>
              {(styles.find((item) => item.id === made.style)?.anchors ?? []).map((anchor) => (
                <button
                  key={anchor}
                  type="button"
                  role="radio"
                  className="chip"
                  aria-checked={made.anchor === anchor}
                  disabled={busy}
                  onClick={() => made.anchor !== anchor && reposition({ anchor })}
                >
                  {ANCHOR_LABEL[anchor] ?? anchor}
                </button>
              ))}
            </div>
          )}
          {made?.moved && (
            <div className="actions">
              <button type="button" className="btn small" disabled={busy} onClick={() => reposition(null)}>
                위치 초기화
              </button>
            </div>
          )}

          {made && (
            <>
              <span className="label">
                모양 바꾸기
                <span className="hint">
                  다시 섞기는 스타일과 위치를 그대로 두고 색·꾸밈만 바꿔요. 다른 스타일은 위치가 처음 자리로 돌아가요
                </span>
              </span>
              <div className="actions" style={{ marginTop: 6 }}>
                <button type="button" className="btn soft grow" disabled={!canMake} onClick={remix}>
                  {busy ? "만드는 중…" : "같은 스타일로 다시 섞기"}
                </button>
                <button type="button" className="btn grow" disabled={!canMake} onClick={() => changeStyle("random")}>
                  다른 스타일로
                </button>
              </div>
              {styleChips}
            </>
          )}

          <hr className="divide" />
          <span className="label" style={{ marginTop: 0 }}>
            사진 고르기{" "}
            <span className="muted small" aria-live="polite">
              {slots.length}/4장
            </span>
            <span className="hint">
              누른 순서대로 들어가고 1번이 가장 크게 들어가요. +로 다른 사진도 넣을 수 있어요(대표 이미지에만 쓰고 글에는 안 더해요).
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
                  aria-label={`사진 ${photo.position}${at >= 0 ? `, ${at + 1}번. 누르면 빼요` : ", 누르면 넣어요"}`}
                  disabled={busy || (full && at < 0)}
                  onClick={() => toggle(photo)}
                  style={tileStyle(at >= 0, full && at < 0)}
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={photo.url} alt="" loading="lazy" style={TILE_IMG} />
                  {at >= 0 && <SlotNumber n={at + 1} />}
                </button>
              );
            })}
            {slots
              .filter((slot): slot is Extract<Slot, { kind: "new" }> => slot.kind === "new")
              .map((slot) => (
                <button
                  key={slot.key}
                  type="button"
                  aria-label={`새 사진, ${slotIndex(slot.key) + 1}번. 누르면 빼요`}
                  disabled={busy}
                  onClick={() => remove(slot.key)}
                  style={tileStyle(true, false)}
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={slot.url} alt="" style={{ ...TILE_IMG, background: "var(--canvas)" }} />
                  <SlotNumber n={slotIndex(slot.key) + 1} />
                  <span aria-hidden="true" style={REMOVE_MARK}>
                    ×
                  </span>
                </button>
              ))}
            <button
              type="button"
              aria-label="기기에서 사진 추가"
              disabled={busy || adding || full}
              onClick={() => fileInput.current?.click()}
              style={{
                ...tileStyle(false, full),
                aspectRatio: "1",
                border: "2px dashed var(--border-strong)",
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
                gap: 2,
                color: "var(--muted)",
              }}
            >
              <span aria-hidden="true" style={{ fontSize: 26, lineHeight: 1 }}>
                +
              </span>
              <span className="small">{adding ? "준비 중…" : "사진 추가"}</span>
            </button>
          </div>
          <input
            ref={fileInput}
            type="file"
            accept="image/*,.heic,.heif"
            multiple
            hidden
            onChange={(e) => addFiles(e.target.files)}
          />
          {slots.some((slot) => slot.kind === "new") && (
            <label className="small" style={{ display: "inline-flex", alignItems: "center", gap: 6, marginTop: 8, fontWeight: 400 }}>
              <input
                type="checkbox"
                checked={slots.some((slot) => slot.kind === "new" && slot.blur)}
                disabled={busy}
                onChange={(e) => setNewBlur(e.target.checked)}
              />
              새로 넣은 사진의 얼굴 가리기
            </label>
          )}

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

          {!made && styleChips}

          <div className="actions">
            {made ? (
              <button type="button" className="btn grow" disabled={!canMake || !contentChanged} onClick={applyContent}>
                {busy ? "만드는 중…" : contentChanged ? "바꾼 사진·글씨로 다시 그리기" : "사진·글씨를 바꾸면 여기서 반영해요"}
              </button>
            ) : (
              <button type="button" className="btn primary grow" disabled={!canMake} onClick={() => generate({ style })}>
                {busy ? "만드는 중…" : "만들기"}
              </button>
            )}
          </div>
          {made && !confirmReset && (
            <div className="actions">
              <button type="button" className="link-btn" disabled={busy} onClick={() => setConfirmReset(true)}>
                처음부터 다시
              </button>
            </div>
          )}
          {confirmReset && (
            <div className="confirm" role="group" aria-label="처음부터 다시 확인">
              <p style={{ margin: 0 }}>사진·글씨·스타일·위치를 모두 처음으로 돌리고 새로 만들어요.</p>
              <div className="actions">
                <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirmReset(false)}>
                  취소
                </button>
                <button type="button" className="btn soft grow" disabled={busy || post.photos.length === 0} onClick={startOver}>
                  처음부터 다시 만들기
                </button>
              </div>
            </div>
          )}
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

/** 만들 때의 사진(순서·얼굴 가리기)·글씨. 지금 값과 다르면 [바꾼 사진·글씨로 다시 그리기]를 켠다. */
function contentKey(slots: Slot[], title: string, subtitle: string): string {
  const photos = slots.map((slot) => (slot.kind === "new" ? `${slot.key}:${slot.blur ? 1 : 0}` : slot.key));
  return JSON.stringify([photos, title.trim(), subtitle.trim()]);
}

const TILE_IMG = { width: "100%", aspectRatio: "1", objectFit: "cover", display: "block", borderRadius: 3 } as const;

/** 사진 고르기 칸: 고른 칸은 검은 테두리, 더 못 고를 때는 흐리게. */
function tileStyle(picked: boolean, dim: boolean): React.CSSProperties {
  return {
    padding: 0,
    border: `3px solid ${picked ? "var(--green)" : "transparent"}`,
    borderRadius: 6,
    position: "relative",
    background: "none",
    cursor: "pointer",
    opacity: dim ? 0.4 : 1,
  };
}

/** 새로 넣은 사진의 지우기 표시(오른쪽 위 작은 x). 칸 전체가 누르면 빼는 버튼이다. */
const REMOVE_MARK: React.CSSProperties = {
  position: "absolute",
  top: 4,
  right: 4,
  width: 22,
  height: 22,
  borderRadius: 999,
  background: "rgba(0, 0, 0, 0.6)",
  color: "#fff",
  fontSize: 16,
  lineHeight: "22px",
  textAlign: "center",
};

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
