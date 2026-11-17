"use client";

import { useEffect, useState } from "react";

import styles from "./Reviews.module.css";

export type GridPhoto = { key: number; src: string; blurFaces: boolean; name: string };

/** 후기 사진 칸: 순서(쇼핑몰에 붙는 순서), 앞뒤로 옮기기, 빼기, 얼굴 가리기. 새 후기·후기 편집이 같이 쓴다. */
export function PhotoGrid({
  photos,
  disabled,
  onMove,
  onRemove,
  onBlur,
}: {
  photos: GridPhoto[];
  disabled?: boolean;
  onMove: (index: number, offset: -1 | 1) => void;
  onRemove: (index: number) => void;
  onBlur: (index: number, blur: boolean) => void;
}) {
  if (photos.length === 0) return null;
  return (
    <ol className={styles.photos}>
      {photos.map((photo, index) => {
        const label = `사진 ${index + 1}`;
        return (
          <li key={photo.key} className={styles.photo}>
            <div className={styles.photoThumb}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={photo.src} alt={photo.name || label} loading="lazy" />
              <span className={styles.photoOrder}>{index + 1}</span>
            </div>
            <label className={styles.photoBlur}>
              <input
                type="checkbox"
                checked={photo.blurFaces}
                disabled={disabled}
                aria-label={`${label} 얼굴 가리기`}
                onChange={(e) => onBlur(index, e.target.checked)}
              />
              얼굴 가리기
            </label>
            <div className={styles.photoControls}>
              <button type="button" className="btn small" aria-label={`${label} 앞으로`} disabled={disabled || index === 0} onClick={() => onMove(index, -1)}>
                ←
              </button>
              <button
                type="button"
                className="btn small"
                aria-label={`${label} 뒤로`}
                disabled={disabled || index === photos.length - 1}
                onClick={() => onMove(index, 1)}
              >
                →
              </button>
              <button type="button" className="btn small danger" aria-label={`${label} 빼기`} disabled={disabled} onClick={() => onRemove(index)}>
                빼기
              </button>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** 고른 파일의 미리보기 주소. 파일이 화면에서 빠지면 해제한다(HEIC는 브라우저가 못 그려 빈 칸, 서버가 변환). */
export function useObjectUrls(files: { key: number; file: File }[]): Record<number, string> {
  const [urls, setUrls] = useState<Record<number, string>>({});
  useEffect(() => {
    const made: Record<number, string> = {};
    for (const { key, file } of files) made[key] = URL.createObjectURL(file);
    setUrls(made);
    return () => Object.values(made).forEach((url) => URL.revokeObjectURL(url));
  }, [files]);
  return urls;
}
