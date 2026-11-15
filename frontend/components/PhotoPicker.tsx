"use client";

import { useEffect, useState } from "react";

import styles from "./PhotoPicker.module.css";

export type PickedPhoto = {
  key: number; // 화면에서만 쓰는 고유 번호(순서를 바꿔도 그대로)
  file: File;
  note: string;
  blurFaces: boolean; // 얼굴 가리기(올린 뒤 서버가 얼굴만 미세 모자이크)
};

export const MAX_PHOTO_NOTE_CHARS = 300;

/** 고른 사진 목록. 순서 바꾸기, 빼기, 사진별 한 줄 메모, 얼굴 가리기. */
export function PhotoPicker({
  photos,
  onChange,
  disabled,
}: {
  photos: PickedPhoto[];
  onChange: (photos: PickedPhoto[]) => void;
  disabled?: boolean;
}) {
  function move(index: number, offset: -1 | 1) {
    const target = index + offset;
    if (target < 0 || target >= photos.length) return;
    const next = [...photos];
    [next[index], next[target]] = [next[target], next[index]];
    onChange(next);
  }

  const remove = (index: number) => onChange(photos.filter((_, i) => i !== index));
  const setNote = (index: number, note: string) =>
    onChange(photos.map((photo, i) => (i === index ? { ...photo, note } : photo)));
  const setBlur = (index: number, blurFaces: boolean) =>
    onChange(photos.map((photo, i) => (i === index ? { ...photo, blurFaces } : photo)));

  return (
    <ol className={styles.list}>
      {photos.map((photo, index) => {
        const label = `사진 ${index + 1}`;
        return (
          <li key={photo.key} className={styles.item}>
            <div className={styles.thumb}>
              <Thumbnail file={photo.file} />
              <span className={styles.order}>{index + 1}</span>
            </div>
            <div className={styles.body}>
              <input
                type="text"
                className={styles.note}
                value={photo.note}
                maxLength={MAX_PHOTO_NOTE_CHARS}
                placeholder="예: 국물이 진하고 면이 쫄깃 (선택)"
                aria-label={`${label} 메모`}
                disabled={disabled}
                onChange={(e) => setNote(index, e.target.value)}
              />
              <label className={styles.blur}>
                <input
                  type="checkbox"
                  checked={photo.blurFaces}
                  aria-label={`${label} 얼굴 가리기`}
                  disabled={disabled}
                  onChange={(e) => setBlur(index, e.target.checked)}
                />
                얼굴 가리기
              </label>
              <div className={styles.controls}>
                <button
                  type="button"
                  className="btn"
                  aria-label={`${label} 앞으로`}
                  disabled={disabled || index === 0}
                  onClick={() => move(index, -1)}
                >
                  ↑
                </button>
                <button
                  type="button"
                  className="btn"
                  aria-label={`${label} 뒤로`}
                  disabled={disabled || index === photos.length - 1}
                  onClick={() => move(index, 1)}
                >
                  ↓
                </button>
                <button
                  type="button"
                  className={`btn danger ${styles.remove}`}
                  aria-label={`${label} 빼기`}
                  disabled={disabled}
                  onClick={() => remove(index)}
                >
                  빼기
                </button>
              </div>
              <span className={styles.name}>{photo.file.name}</span>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** 고른 파일의 미리보기. 주소는 이 사진이 화면에 있는 동안만 쓰고 해제한다. */
function Thumbnail({ file }: { file: File }) {
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    const objectUrl = URL.createObjectURL(file);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [file]);
  // HEIC처럼 브라우저가 못 그리는 형식은 빈 칸으로 보인다(서버에서 변환된다)
  // eslint-disable-next-line @next/next/no-img-element
  return url ? <img src={url} alt={file.name} /> : null;
}
