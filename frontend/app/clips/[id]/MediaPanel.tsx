"use client";

import { useRef, useState } from "react";

import { CLIP_MEDIA, clipApi, type Clip, type ClipMedia } from "@/lib/api";

import css from "../clips.module.css";

const sizeLabel = (bytes: number) => (bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)}MB` : `${Math.round(bytes / 1024)}KB`);

export const mediaLabel = (item: ClipMedia, index: number) =>
  `${item.kind === "video" ? "내 영상" : "내 사진"} ${index + 1}${item.note ? ` · ${item.note.slice(0, 12)}` : ""}`;

/** 직접 찍은 영상·세로 사진(클립마다). 한 번에 하나씩 올리고, 메모는 대본 재료가 된다. */
export function MediaPanel({
  clip,
  canEdit,
  onChange,
  onUploaded,
}: {
  clip: Clip;
  canEdit: boolean;
  onChange: (media: ClipMedia[]) => void;
  /** 올린 직후(장면에 바로 넣기, 추가 5). */
  onUploaded?: (item: ClipMedia) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [note, setNote] = useState("");
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [removing, setRemoving] = useState<number | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const media = clip.media ?? [];
  const full = media.length >= clip.media_max_files;
  const uploading = progress !== null;
  const usedBy = (id: number) => clip.scenes.findIndex((scene) => scene.media === id);

  function pick(next: File | null) {
    setError("");
    if (next && next.size > clip.media_max_mb * 1024 * 1024) {
      setError(`파일 하나는 ${clip.media_max_mb}MB까지 올릴 수 있어요. 휴대폰 사진 앱에서 영상을 짧게 잘라 올려 주세요.`);
      next = null;
      if (input.current) input.current.value = "";
    }
    setFile(next);
  }

  async function send() {
    if (!file) return;
    setError("");
    setProgress(0);
    try {
      const item = await clipApi.media.upload(clip.id, file, note.trim(), setProgress);
      onChange([...media, item]);
      onUploaded?.(item);
      setFile(null);
      setNote("");
      if (input.current) input.current.value = "";
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setProgress(null);
    }
  }

  async function saveNote(item: ClipMedia) {
    const text = notes[item.id];
    if (text === undefined || text.trim() === item.note) return;
    try {
      const saved = await clipApi.media.note(clip.id, item.id, text.trim());
      onChange(media.map((m) => (m.id === saved.id ? saved : m)));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function remove(item: ClipMedia) {
    setError("");
    setRemoving(item.id);
    try {
      await clipApi.media.remove(clip.id, item.id);
      onChange(media.filter((m) => m.id !== item.id));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRemoving(null);
    }
  }

  return (
    <section className="card" aria-labelledby="media-heading">
      <h2 id="media-heading">직접 찍은 영상·사진</h2>
      <p className="card-sub">
        현장에서 찍은 휴대폰 영상이나 세로 사진을 넣으면 블로그 사진보다 생생해져요. 영상은 앞 {CLIP_MEDIA.maxSeconds}초까지 쓰고, 서버가 바꾸는 데
        1~2분 걸려요. 메모를 적어 두면 AI가 대본에서 알맞은 장면에 넣어요(AI는 영상을 직접 보지 못해요).
      </p>
      <p className="notice warn" role="note">
        올린 영상·사진 속 얼굴은 가려지지 않아요. 다른 사람 얼굴이 나오면 빼거나 다른 장면을 써 주세요.
      </p>
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      {media.length === 0 && <p className="muted small">아직 올린 영상·사진이 없어요.</p>}
      {media.map((item, index) => {
        const scene = usedBy(item.id);
        return (
          <div key={item.id} className={css.mediaRow}>
            {item.thumb_url ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img className={css.scenePhoto} src={item.thumb_url} alt={mediaLabel(item, index)} loading="lazy" />
            ) : (
              <span className={css.scenePhoto} aria-hidden="true" />
            )}
            <div className={css.sceneFields}>
              <strong>{mediaLabel(item, index)}</strong>
              <span className="muted small">
                {item.status !== "ready" ? `${item.status_label} · ` : ""}
                {item.kind === "video" && item.status === "ready"
                  ? `${item.seconds.toFixed(1)}초 · ${item.has_audio ? "현장 소리 있음" : "소리 없음"} · `
                  : ""}
                {item.original_name} · {sizeLabel(item.size_bytes)}
                {scene >= 0 ? ` · ${scene + 1}번째 장면에서 씀` : ""}
              </span>
              {item.status === "failed" && <span className="notice error small">{item.error}</span>}
              {item.kind === "video" && item.url && <video className={css.mediaVideo} src={item.url} controls playsInline preload="none" />}
              {canEdit ? (
                <input
                  type="text"
                  maxLength={CLIP_MEDIA.noteMax}
                  value={notes[item.id] ?? item.note}
                  aria-label={`${mediaLabel(item, index)} 메모`}
                  placeholder="메모: 무엇이 나오는지(예: 불꽃 쇼, 3초부터 케이크 자르기)"
                  onChange={(e) => setNotes({ ...notes, [item.id]: e.target.value })}
                  onBlur={() => saveNote(item)}
                />
              ) : (
                item.note && <span className="small">{item.note}</span>
              )}
              {canEdit && (
                <div className="actions">
                  <button
                    type="button"
                    className="btn small danger"
                    disabled={removing === item.id || scene >= 0}
                    title={scene >= 0 ? "장면에서 먼저 바꾼 뒤 지울 수 있어요" : undefined}
                    onClick={() => remove(item)}
                  >
                    {removing === item.id ? "지우는 중…" : "지우기"}
                  </button>
                </div>
              )}
            </div>
          </div>
        );
      })}

      {canEdit && (
        <>
          <label htmlFor="clip-media-file">
            올리기{" "}
            <span className="hint">
              영상(mp4, mov)이나 사진 · 파일 하나 {clip.media_max_mb}MB까지 · 한 번에 하나 · {clip.media_max_files}개까지(지금 {media.length}개)
            </span>
          </label>
          <input
            id="clip-media-file"
            ref={input}
            type="file"
            accept={`${CLIP_MEDIA.videoAccept},${CLIP_MEDIA.photoAccept}`}
            disabled={uploading || full}
            onChange={(e) => pick(e.target.files?.[0] ?? null)}
          />
          <input
            type="text"
            maxLength={CLIP_MEDIA.noteMax}
            value={note}
            disabled={uploading || full}
            aria-label="올릴 파일 메모"
            placeholder="메모(선택): 무엇이 나오는지"
            onChange={(e) => setNote(e.target.value)}
          />
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={!file || uploading || full} onClick={send}>
              {uploading ? `올리는 중… ${Math.round((progress ?? 0) * 100)}%` : full ? "더 올릴 수 없어요" : "올리기"}
            </button>
          </div>
        </>
      )}
    </section>
  );
}
