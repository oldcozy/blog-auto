"use client";

import { useRef, useState } from "react";

import { ApiError, CLIP_MEDIA, clipApi, type Clip, type ClipMedia } from "@/lib/api";

import css from "../clips.module.css";
import { splitClipError } from "../clipText";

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
  const [label, setLabel] = useState("");
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [removing, setRemoving] = useState<number | null>(null);
  const [keepOpen, setKeepOpen] = useState(false); // 올리는 동안과 그 뒤에는 접지 않는다(까닭이 안 보이지 않게)
  const input = useRef<HTMLInputElement>(null);
  const media = clip.media ?? [];
  const full = media.length >= clip.media_max_files;
  const uploading = progress !== null;
  const usedBy = (id: number) => clip.scenes.findIndex((scene) => scene.media === id);

  // 여러 개를 골라도 한 번에 하나씩 올린다(Cloudflare 요청당 100MB). 메모는 올린 뒤 목록에서 적는다.
  async function send(list: FileList | null) {
    const files = Array.from(list ?? []).slice(0, Math.max(clip.media_max_files - media.length, 0)); // 비우기 전에 복사
    if (input.current) input.current.value = "";
    if (!files.length) return;
    setError("");
    setKeepOpen(true);
    let current = media;
    const skipped: string[] = [];
    const refused: string[] = []; // 그 파일만 못 받은 까닭. 나머지는 이어서 올린다
    for (const [index, file] of files.entries()) {
      if (file.size > clip.media_max_mb * 1024 * 1024) {
        skipped.push(file.name);
        continue;
      }
      setLabel(files.length > 1 ? `${index + 1}/${files.length} ` : "");
      setProgress(0);
      try {
        const item = await clipApi.media.upload(clip.id, file, "", setProgress);
        current = [...current, item];
        onChange(current);
        onUploaded?.(item);
      } catch (e) {
        const fileProblem = e instanceof ApiError && [400, 413, 415].includes(e.status);
        refused.push(`${file.name}: ${(e as Error).message}`);
        if (!fileProblem) break;
      } finally {
        setProgress(null);
      }
    }
    if (skipped.length) refused.push(`${clip.media_max_mb}MB가 넘어 뺐어요: ${skipped.join(", ")}. 휴대폰 사진 앱에서 짧게 잘라 올려 주세요.`);
    setError(refused.join("\n"));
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
    // 소재가 있으면 접어 둔다(영상 대여섯 개면 편집 단계가 너무 길어진다). 없으면 펼쳐서 올리기를 보인다.
    <details className="card" open={media.length === 0 || keepOpen || undefined}>
      <summary>
        <strong>찍은 영상·사진</strong>
        {media.length > 0 && <span className="muted"> · {media.length}개</span>}
      </summary>
      <p className="card-sub" style={{ marginTop: 8 }}>
        올리면 바로 장면에 들어가요. 메모를 적어 두면 대본을 다시 쓸 때 AI가 알맞은 자리에 넣어요. 영상은 앞 {CLIP_MEDIA.maxSeconds}초까지
        쓰고, 서버가 다듬는 데 1~2분 걸려요.
      </p>
      <p className="hint" role="note">
        올린 영상·사진 속 얼굴은 가려지지 않아요.
      </p>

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
              {item.status === "failed" && <span className="notice error small">{splitClipError(item.error).head}</span>}
              {item.kind === "video" && item.url && (
                <details>
                  <summary className="small">영상 보기</summary>
                  <video className={css.mediaVideo} src={item.url} controls playsInline preload="none" />
                </details>
              )}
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
          <input
            ref={input}
            type="file"
            multiple
            hidden
            aria-hidden="true"
            tabIndex={-1}
            accept={`${CLIP_MEDIA.videoAccept},${CLIP_MEDIA.photoAccept}`}
            onChange={(e) => send(e.target.files)}
          />
          {error && (
            <p className="notice error" role="alert" style={{ whiteSpace: "pre-line" }}>
              {error}
            </p>
          )}
          <div className="actions" style={{ marginTop: 12 }}>
            <button type="button" className="btn grow" disabled={uploading || full} onClick={() => input.current?.click()}>
              {uploading ? `${label}올리는 중 ${Math.round((progress ?? 0) * 100)}%` : full ? "더 올릴 수 없어요" : "영상·사진 올리기"}
            </button>
          </div>
          <p className="hint" style={{ marginTop: 8 }}>
            파일 하나 {clip.media_max_mb}MB, {clip.media_max_files}개까지(지금 {media.length}개)
          </p>
        </>
      )}
    </details>
  );
}
