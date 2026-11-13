import type { CSSProperties } from "react";

import type { Decor, Photo } from "@/lib/api";

/*
 * 본문 표시 형식 (AI 지시문 backend/app/ai/base.py 의 FORMAT_RULES 와 맞춘다)
 *   ## 소제목 · [사진N] · [가게정보] · :::center ~ ::: · > 강조 문장 · --- · **굵게** · ==형광펜==
 * 블록은 빈 줄로 나눈다. 미리보기, 서식 복사(HTML), 글자 복사가 모두 같은 해석을 쓴다.
 * 서식은 네이버 에디터 붙여넣기 시험(/paste-test)에서 살아남는 것만 쓴다.
 */

type Block =
  | { kind: "heading"; text: string }
  | { kind: "photo"; position: number }
  | { kind: "store" }
  | { kind: "center"; lines: string[] }
  | { kind: "quote"; text: string }
  | { kind: "divider" }
  | { kind: "paragraph"; text: string };

type Store = Pick<Decor, "store_name" | "store_address" | "store_phone" | "store_hours">;

const PHOTO_MARKER = /^\[사진\s*(\d+)\]$/;
const STORE_MARKER = /^\[가게\s*정보\]$/;

export function parseBody(body: string): Block[] {
  const blocks: Block[] = [];
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length) blocks.push({ kind: "paragraph", text: paragraph.join("\n") });
    paragraph = [];
  };

  const lines = body.replace(/\r\n?/g, "\n").split("\n");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) {
      flush();
      continue;
    }
    if (/^:::\s*center$/i.test(line)) {
      flush();
      const centered: string[] = [];
      for (i++; i < lines.length && lines[i].trim() !== ":::"; i++) {
        if (lines[i].trim()) centered.push(lines[i].trim());
      }
      if (centered.length) blocks.push({ kind: "center", lines: centered });
      continue;
    }
    if (line === ":::") continue; // 짝이 맞지 않는 닫는 표시는 버린다
    const photo = line.match(PHOTO_MARKER);
    if (photo) {
      flush();
      blocks.push({ kind: "photo", position: Number(photo[1]) });
    } else if (STORE_MARKER.test(line)) {
      flush();
      blocks.push({ kind: "store" });
    } else if (line.startsWith("#")) {
      flush();
      blocks.push({ kind: "heading", text: line.replace(/^#+\s*/, "") });
    } else if (/^(-{3,}|\*{3,})$/.test(line)) {
      flush();
      blocks.push({ kind: "divider" });
    } else if (line.startsWith(">")) {
      flush();
      blocks.push({ kind: "quote", text: line.replace(/^>\s*/, "") });
    } else {
      paragraph.push(line);
    }
  }
  flush();
  return blocks;
}

const escapeHtml = (text: string) =>
  text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/** 문장 안의 **굵게**, ==형광펜== 을 HTML로. */
function inlineHtml(text: string): string {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/==(.+?)==/g, '<span style="background-color:#fff3a0">$1</span>');
}

const stripInline = (text: string) => text.replace(/\*\*(.+?)\*\*/g, "$1").replace(/==(.+?)==/g, "$1");

function storeItems(store: Store): [string, string[]][] {
  const items: [string, string][] = [
    ["위치", store.store_address],
    ["전화번호", store.store_phone],
    ["영업시간", store.store_hours],
  ];
  return items
    .map(([label, value]) => [label, value.split("\n").map((l) => l.trim()).filter(Boolean)] as [string, string[]])
    .filter(([, values]) => values.length > 0);
}

const hasStore = (store: Store) => Boolean(store.store_name.trim()) || storeItems(store).length > 0;

// 서식 (붙여넣기 시험 [2] 세로줄 상자, [5] 가운데 정렬, [7] 구분선, [12] 강조 문장)
// 글씨 크기는 모든 글자에 직접 준다. 안 주면 네이버 에디터가 붙여넣는 커서 위치의 크기를 따라가서
// 소제목과 본문 크기가 같아지거나 정보 상자가 본문보다 작아진다. 크기는 에디터의 단계(15, 16, 19, 24 …) 중에서 고른다.
const STYLE = {
  text: "font-size:16px",
  heading: "font-size:19px;font-weight:bold",
  storeBox: "border-left:4px solid #555;padding:4px 0 4px 16px",
  storeName: "font-size:19px;font-weight:bold",
  storeLine: "font-size:16px",
  center: "text-align:center",
  quote: "font-size:24px;color:#555",
};

/** 본문 글자 크기를 지정한 span으로 감싼다. */
const sized = (html: string) => `<span style="${STYLE.text}">${html}</span>`;

function storeHtml(store: Store): string {
  const name = store.store_name.trim()
    ? `<p><b><span style="${STYLE.storeName}">${escapeHtml(store.store_name.trim())}</span></b></p>`
    : "";
  const rows = storeItems(store)
    .map(([label, values]) => `<p><span style="${STYLE.storeLine}">${escapeHtml(label)} : ${values.map(escapeHtml).join("<br>")}</span></p>`)
    .join("");
  return `<div style="${STYLE.storeBox}">${name}${rows}</div>`;
}

function blockHtml(block: Block, store: Store): string {
  switch (block.kind) {
    case "heading":
      return `<p><b><span style="${STYLE.heading}">${escapeHtml(stripInline(block.text))}</span></b></p>`;
    case "photo":
      return `<p>${sized(`(사진 ${block.position})`)}</p>`;
    case "store":
      return hasStore(store) ? storeHtml(store) : "";
    case "center":
      return `<p style="${STYLE.center}">${sized(block.lines.map(inlineHtml).join("<br>"))}</p>`;
    case "quote":
      return `<p style="${STYLE.center}"><span style="${STYLE.quote}">“ ${inlineHtml(block.text)} ”</span></p>`;
    case "divider":
      return "<hr>";
    case "paragraph":
      return `<p>${sized(inlineHtml(block.text).replace(/\n/g, "<br>"))}</p>`;
  }
}

/** React 미리보기에서 쓰는 style 객체 (위 STYLE 문자열과 같은 모양). */
const css = (rule: string): CSSProperties =>
  Object.fromEntries(
    rule
      .split(";")
      .filter(Boolean)
      .map((pair) => {
        const [key, value] = pair.split(":");
        return [key.trim().replace(/-([a-z])/g, (_, c: string) => c.toUpperCase()), value.trim()];
      }),
  );

/** 본문을 블로그에 올라갈 모습에 가깝게 보여준다. 복사(bodyAsHtml)와 같은 서식을 쓴다. */
export function BodyPreview({ body, photos, store }: { body: string; photos: Photo[]; store: Store }) {
  const byPosition = new Map(photos.map((photo) => [photo.position, photo]));
  return (
    <div className="preview">
      {parseBody(body).map((block, index) => {
        switch (block.kind) {
          case "photo": {
            const photo = byPosition.get(block.position);
            if (!photo) return <p key={index} className="muted">[사진{block.position}] (해당 사진 없음)</p>;
            return (
              <figure key={index}>
                {/* 업로드한 사진은 백엔드가 직접 내려준다 */}
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={photo.url} alt={photo.caption} width={photo.width} height={photo.height} loading="lazy" />
                {photo.caption && <figcaption>{photo.caption}</figcaption>}
              </figure>
            );
          }
          case "heading":
            return <h3 key={index}>{stripInline(block.text)}</h3>;
          case "store":
            if (!hasStore(store)) return <p key={index} className="muted">[가게정보] (업로드 화면에서 가게 정보를 적지 않았습니다)</p>;
            return <div key={index} className="decor-store" dangerouslySetInnerHTML={{ __html: storeHtml(store) }} />;
          case "center":
            return <p key={index} style={css(STYLE.center)} dangerouslySetInnerHTML={{ __html: block.lines.map(inlineHtml).join("<br>") }} />;
          case "quote":
            return (
              <p key={index} style={css(STYLE.center)}>
                <span style={css(STYLE.quote)} dangerouslySetInnerHTML={{ __html: `“ ${inlineHtml(block.text)} ”` }} />
              </p>
            );
          case "divider":
            return <hr key={index} />;
          case "paragraph":
            return <p key={index} dangerouslySetInnerHTML={{ __html: inlineHtml(block.text).replace(/\n/g, "<br>") }} />;
        }
      })}
    </div>
  );
}

/**
 * 네이버 에디터에 서식째 붙여넣을 HTML. 에디터가 제목 태그를 버려도 남도록 서식을 인라인 스타일로 준다.
 * 블록 사이에는 빈 줄(<p><br></p>)을 하나씩 넣는다. 소제목 바로 뒤에는 넣지 않는다.
 */
export function bodyAsHtml(body: string, store: Store): string {
  const BLANK = "<p><br></p>";
  let html = "";
  let afterHeading = false;
  parseBody(body).forEach((block, index) => {
    const part = blockHtml(block, store);
    if (!part) return;
    if (index > 0 && html && !afterHeading) html += BLANK;
    html += part;
    afterHeading = block.kind === "heading";
  });
  return html;
}

/** 서식을 받지 못하는 곳에 붙여넣을 글자. 표시 기호를 빼고 사진 자리는 (사진 N) 으로 남긴다. */
export function bodyForPaste(body: string, store: Store): string {
  return parseBody(body)
    .map((block) => {
      switch (block.kind) {
        case "heading":
          return stripInline(block.text);
        case "photo":
          return `(사진 ${block.position})`;
        case "store":
          if (!hasStore(store)) return "";
          return [store.store_name.trim(), ...storeItems(store).map(([label, values]) => `${label} : ${values.join(" / ")}`)]
            .filter(Boolean)
            .join("\n");
        case "center":
          return block.lines.map(stripInline).join("\n");
        case "quote":
          return `“ ${stripInline(block.text)} ”`;
        case "divider":
          return "―――――";
        case "paragraph":
          return stripInline(block.text);
      }
    })
    .filter(Boolean)
    .join("\n\n");
}
