import type { Photo } from "@/lib/api";

const PHOTO_MARKER = /^\[사진(\d+)\]$/;

/** 본문(마크다운 소제목 + [사진N] 자리 표시)을 블로그에 올라갈 모습에 가깝게 보여준다. */
export function BodyPreview({ body, photos }: { body: string; photos: Photo[] }) {
  const byPosition = new Map(photos.map((photo) => [photo.position, photo]));
  const blocks = body
    .split(/\n\s*\n/)
    .map((block) => block.trim())
    .filter(Boolean);

  return (
    <div className="preview">
      {blocks.map((block, index) => {
        const marker = block.match(PHOTO_MARKER);
        if (marker) {
          const photo = byPosition.get(Number(marker[1]));
          if (!photo) return <p key={index} className="muted">{block} (해당 사진 없음)</p>;
          return (
            <figure key={index}>
              {/* 업로드한 사진은 백엔드가 직접 내려준다 */}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={photo.url} alt={photo.caption} width={photo.width} height={photo.height} loading="lazy" />
              {photo.caption && <figcaption>{photo.caption}</figcaption>}
            </figure>
          );
        }
        if (block.startsWith("#")) return <h3 key={index}>{block.replace(/^#+\s*/, "")}</h3>;
        return <p key={index}>{block}</p>;
      })}
    </div>
  );
}

/** 네이버 에디터에 붙여넣을 수 있게 마크다운 기호를 뺀 본문. 사진 자리는 (사진 N) 으로 남긴다. */
export function bodyForPaste(body: string): string {
  return body
    .split("\n")
    .map((line) => line.replace(/^#+\s*/, "").replace(/^\[사진(\d+)\]$/, "(사진 $1)"))
    .join("\n");
}
