"use client";

import { useState } from "react";

import { api, type Photo, type Post } from "@/lib/api";

import styles from "./PhotoBlurPanel.module.css";

/** 사진 하나의 얼굴 가리기 상태를 쉬운 말로. */
function blurStatus(photo: Photo): string {
  if (!photo.blur_faces) return "원본 그대로";
  if (photo.faces_found === 0) return "얼굴을 찾지 못했어요(원본과 같아요)";
  if (photo.faces_found && photo.faces_found > 0) return `얼굴 ${photo.faces_found}개를 가렸어요`;
  return "얼굴을 가려요";
}

/**
 * 올린 뒤에 사진마다 얼굴 가리기(미세 모자이크)를 켜고 끈다. 켜면 서버가 그때 모자이크 사진을 만들고,
 * 미리보기, 사진 저장, AI에게 보내는 사진이 모두 모자이크 사진을 쓴다(원본은 서버에 그대로 남는다).
 */
export function PhotoBlurPanel({
  post,
  onPhoto,
  disabled,
}: {
  post: Post;
  onPhoto: (photo: Photo) => void;
  disabled?: boolean;
}) {
  const [pending, setPending] = useState<number | null>(null); // 바꾸는 중인 사진 id
  const [error, setError] = useState("");
  const blurred = post.photos.filter((photo) => photo.blur_faces).length;

  async function toggle(photo: Photo, blurFaces: boolean) {
    setPending(photo.id);
    setError("");
    try {
      onPhoto(await api.setPhotoBlur(post.id, photo.id, blurFaces));
    } catch (e) {
      setError(`사진 ${photo.position}: ${(e as Error).message || "바꾸지 못했어요."}`);
    } finally {
      setPending(null);
    }
  }

  if (post.photos.length === 0) return null;

  return (
    <details className="card" open={blurred > 0}>
      <summary>
        얼굴 가리기
        <span className="hint">{blurred ? `${blurred}장 가림` : "사람 얼굴이 나온 사진만 켜세요"}</span>
      </summary>
      <p className="card-sub" style={{ marginTop: 8 }}>
        켜면 얼굴만 살짝 모자이크하고 나머지는 그대로예요. 미리보기와 사진 저장에 바로 반영돼요. 이미 만든 대표 이미지는 다시 만들어야 바뀌어요.
      </p>
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      <ul className={styles.list}>
        {post.photos.map((photo) => {
          const busy = pending === photo.id;
          return (
            <li key={photo.id} className={styles.item}>
              <div className={styles.thumb}>
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={photo.url} alt="" loading="lazy" />
                <span className={styles.order}>{photo.position}</span>
              </div>
              <div className={styles.body}>
                <label className={styles.toggle}>
                  <input
                    type="checkbox"
                    checked={photo.blur_faces}
                    disabled={disabled || pending !== null}
                    aria-label={`사진 ${photo.position} 얼굴 가리기`}
                    onChange={(e) => toggle(photo, e.target.checked)}
                  />
                  얼굴 가리기
                </label>
                <span className={photo.blur_faces && photo.faces_found === 0 ? styles.warn : styles.status} role="status">
                  {busy ? "바꾸는 중…" : blurStatus(photo)}
                </span>
              </div>
            </li>
          );
        })}
      </ul>
    </details>
  );
}
