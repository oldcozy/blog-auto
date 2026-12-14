import type { Decor, Photo, StoreFields } from "@/lib/api";

/*
 * 본문 표시 형식 (AI 지시문 backend/app/ai/base.py 의 FORMAT_RULES 와 맞춘다)
 *   블록: ## 소제목 · [사진N] · [가게정보] · [지도] · > 강조 문장 · ---
 *         [해시태그] 는 예전 글에만 있다. 태그는 따로 복사하므로 미리보기·서식 복사·글자 복사 모두에서 뺀다
 *         :::center ~ ::: (가운데 짧은 줄) · :::title ~ ::: (제목 블록)
 *         :::rating ~ ::: 는 예전 글의 별점 블록이다(2026-12-14에 별점을 없앰). 블록째 조용히 뺀다
 *   문장 안: **굵게** · ==형광펜== · {파랑:…} {분홍:…} {보라:…} {회색:…}
 * 블록은 빈 줄로 나눈다. 미리보기와 서식 복사는 같은 HTML(blockHtml)을 쓰고, 글자 복사는 bodyForPaste를 쓴다.
 * 서식은 네이버 에디터 붙여넣기 시험(/paste-test)에서 살아남는 것만 쓴다.
 * 컨셉이 review(맛집 리뷰형, 예전 글)이면 글 전체를 가운데 정렬하고 가게 정보를 가운데 블록으로 그린다.
 * 가게 정보는 초안이 나온 뒤에 적어도 된다: 비어 있으면 [가게정보] 블록을 그리지 않고, 적었는데 본문에 [가게정보]가
 * 없으면(예전 글) 첫 사진 바로 뒤(사진이 없으면 맨 앞)에 넣는다(withStore). 미리보기·서식 복사·글자 복사 모두 같다.
 */

type Block =
  | { kind: "heading"; text: string }
  | { kind: "photo"; position: number }
  | { kind: "store" }
  | { kind: "map" }
  | { kind: "hashtags" }
  | { kind: "center"; lines: string[] }
  | { kind: "title"; lines: string[] }
  | { kind: "rating"; lines: string[] }
  | { kind: "quote"; text: string }
  | { kind: "divider" }
  | { kind: "paragraph"; text: string };

/** 본문을 그리는 데 필요한 글의 값: 컨셉, 가게 정보, 태그. */
export type BodyContext = Decor & { tags: string[] };

const PHOTO_MARKER = /^\[사진\s*(\d+)\]$/;
const SINGLE_MARKERS: [RegExp, Block][] = [
  [/^\[가게\s*정보\]$/, { kind: "store" }],
  [/^\[지도\]$/, { kind: "map" }],
  [/^\[해시\s*태그\]$/, { kind: "hashtags" }],
];
const FENCES = ["center", "title", "rating"] as const;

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
    const fence = line.match(/^:::\s*([a-z]+)$/i);
    if (fence && (FENCES as readonly string[]).includes(fence[1].toLowerCase())) {
      flush();
      const inner: string[] = [];
      for (i++; i < lines.length && lines[i].trim() !== ":::"; i++) {
        if (lines[i].trim()) inner.push(lines[i].trim());
      }
      if (inner.length) blocks.push({ kind: fence[1].toLowerCase() as (typeof FENCES)[number], lines: inner });
      continue;
    }
    if (line.startsWith(":::")) continue; // 모르는 블록 표시나 짝이 맞지 않는 닫는 표시는 버린다
    const photo = line.match(PHOTO_MARKER);
    const single = SINGLE_MARKERS.find(([pattern]) => pattern.test(line));
    if (photo) {
      flush();
      blocks.push({ kind: "photo", position: Number(photo[1]) });
    } else if (single) {
      flush();
      blocks.push(single[1]);
    } else if (/^#{1,6}\s/.test(line)) {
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

// 참고한 맛집 블로그의 강조 색
const COLORS: Record<string, string> = { 파랑: "#0076c8", 분홍: "#f02c8c", 보라: "#93338f", 회색: "#999999" };
const COLOR_PATTERN = /\{(파랑|분홍|보라|회색):(.+?)\}/g;

/** 문장 안의 **굵게**, ==형광펜==, {색:문구} 를 HTML로. */
function inlineHtml(text: string): string {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/==(.+?)==/g, '<span style="background-color:#fff3a0">$1</span>')
    .replace(COLOR_PATTERN, (_, color: string, words: string) => `<b><span style="color:${COLORS[color]}">${words}</span></b>`);
}

const stripInline = (text: string) =>
  text
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/==(.+?)==/g, "$1")
    .replace(COLOR_PATTERN, "$2");

/** inline: 값을 항목 이름과 같은 줄에(전화번호, 주차). 아니면 값을 다음 문단에(위치, 찾아가는 길, 영업시간). */
type StoreItem = [label: string, values: string[], inline: boolean];

/** 띄어쓰기·문장부호 차이만 있는 같은 값인지 비교할 때 쓴다. */
const sameText = (a: string, b: string) => {
  const norm = (text: string) => text.replace(/[\s,.·\-]/g, "").toLowerCase();
  return norm(a) !== "" && norm(a) === norm(b);
};

function storeItems(ctx: StoreFields): StoreItem[] {
  // "찾아가는 길"에 주소를 그대로 다시 적었으면 같은 줄이 두 번 나오지 않게 뺀다(미리보기·서식 복사·글자 복사 공통)
  const transit = sameText(ctx.store_transit, ctx.store_address) ? "" : ctx.store_transit;
  const items: [string, string, boolean][] = [
    ["📍위치", ctx.store_address, false],
    ["📍찾아가는 길", transit, false],
    ["⏰영업시간", ctx.store_hours, false],
    ["📞전화번호", ctx.store_phone, true],
    ["🅿️주차", ctx.store_parking, true],
  ];
  return items
    .map(([label, value, inline]) => [label, value.split("\n").map((l) => l.trim()).filter(Boolean), inline] as StoreItem)
    .filter(([, values]) => values.length > 0);
}

/** 가게 정보를 하나라도 적었는지. 없으면 [가게정보] 블록을 그리지 않는다. */
export const hasStore = (ctx: StoreFields) => Boolean(ctx.store_name.trim()) || storeItems(ctx).length > 0;

/**
 * 그릴 블록 목록. 가게 정보를 적었는데 본문에 [가게정보]가 없으면 첫 사진 바로 뒤(사진이 없으면 맨 앞)에 넣는다.
 * 가게 정보 없이 초안을 먼저 만든 예전 글도 나중에 적은 가게 정보가 바로 보이게(2026-12-14).
 */
function withStore(blocks: Block[], ctx: BodyContext): Block[] {
  if (!hasStore(ctx) || blocks.some((block) => block.kind === "store")) return blocks;
  const at = blocks.findIndex((block) => block.kind === "photo") + 1;
  return [...blocks.slice(0, at), { kind: "store" }, ...blocks.slice(at)];
}

/** 글 화면·복사가 쓰는 블록 목록(parseBody + withStore). */
export const bodyBlocks = (body: string, ctx: BodyContext) => withStore(parseBody(body), ctx);

// 서식. 글씨 크기는 모든 글자에 직접 준다. 안 주면 네이버 에디터가 붙여넣는 커서 위치의 크기를 따라가서
// 소제목과 본문 크기가 같아지거나 정보 블록이 본문보다 작아진다. 크기는 에디터의 단계(13, 15, 16, 19, 24 …) 중에서 고른다.
const STYLE = {
  text: "font-size:16px",
  small: "font-size:13px;color:#999999",
  heading: "font-size:19px;font-weight:bold",
  title: "font-size:24px;font-weight:bold",
  subtitle: "font-size:16px;font-weight:bold;color:#999999",
  storeBox: "border-left:4px solid #555;padding:4px 0 4px 16px",
  storeName: "font-size:19px;font-weight:bold",
  center: "text-align:center",
  quote: "font-size:24px;color:#555",
};

const span = (style: string, html: string) => `<span style="${style}">${html}</span>`;
const sized = (html: string) => span(STYLE.text, html);

/**
 * 가게 정보 상자의 문단들(각 문단은 줄 목록). 문단 사이에는 빈 줄이 들어간다.
 *   📍위치 : / (빈 줄) / 주소 / (빈 줄) / … / 📞전화번호 : 0507-… / (빈 줄) / 🅿️주차 : …
 * 위치·찾아가는 길·영업시간은 값을 다음 문단에(영업시간 여러 줄은 줄 유지), 전화·주차는 같은 줄에.
 */
function storeParagraphs(ctx: BodyContext): string[][] {
  return storeItems(ctx).flatMap(([label, values, inline]) =>
    inline ? [[`${label} : ${values.join(" / ")}`]] : [[`${label} : `], values],
  );
}

/** 문단 사이 빈 줄. 네이버 에디터에 붙여도 빈 줄이 남는 모양(bodyAsHtml과 같다). */
const BLANK = "<p><br></p>";

function storeHtml(ctx: BodyContext, review: boolean): string {
  const name = ctx.store_name.trim();
  const p = (html: string) => (review ? `<p style="${STYLE.center}">${html}</p>` : `<p>${html}</p>`);
  const rows = storeParagraphs(ctx).map((lines) => p(sized(lines.map(escapeHtml).join("<br>"))));
  // 맛집 리뷰형: 가게 이름은 :::title 블록이 맡고, 항목을 가운데로 쌓는다
  if (review) return rows.join(BLANK);
  const title = name ? [`<p><b>${span(STYLE.storeName, escapeHtml(name))}</b></p>`] : [];
  return `<div style="${STYLE.storeBox}">${[...title, ...rows].join(BLANK)}</div>`;
}

/** 블록 하나의 HTML. 사진은 붙여넣기용 자리 표시 "(사진 N)"이 된다. 그릴 것이 없으면 빈 문자열. */
function blockHtml(block: Block, ctx: BodyContext): string {
  const review = ctx.decor_style === "review";
  const p = (html: string) => (review ? `<p style="${STYLE.center}">${html}</p>` : `<p>${html}</p>`);
  switch (block.kind) {
    case "heading":
      return p(`<b>${span(STYLE.heading, escapeHtml(stripInline(block.text)))}</b>`);
    case "photo":
      return p(sized(`(사진 ${block.position})`));
    case "store":
      return hasStore(ctx) ? storeHtml(ctx, review) : "";
    case "map":
      return ctx.store_address.trim() ? p(span(STYLE.small, "(지도: 네이버 글쓰기의 '장소' 버튼으로 추가)")) : "";
    case "hashtags":
      return ""; // 태그는 따로 복사한다(예전 글의 [해시태그] 줄)
    case "center":
      return `<p style="${STYLE.center}">${sized(block.lines.map(inlineHtml).join("<br>"))}</p>`;
    case "title": {
      const [first, ...rest] = block.lines;
      const sub = rest.map((line) => span(STYLE.subtitle, inlineHtml(line))).join("<br>");
      return `<p style="${STYLE.center}"><b>${span(STYLE.title, inlineHtml(first))}</b></p>${sub ? `<p style="${STYLE.center}"><b>${sub}</b></p>` : ""}`;
    }
    case "rating":
      return ""; // 예전 글의 별점 블록(별점은 없앴다)
    case "quote":
      return `<p style="${STYLE.center}">${span(STYLE.quote, `“ ${inlineHtml(block.text)} ”`)}</p>`;
    case "divider":
      return "<hr>";
    case "paragraph":
      return p(sized(inlineHtml(block.text).replace(/\n/g, "<br>")));
  }
}

/** 본문을 블로그에 올라갈 모습으로 보여준다. 사진 말고는 복사(bodyAsHtml)와 같은 HTML을 그린다. */
export function BodyPreview({ body, photos, ctx }: { body: string; photos: Photo[]; ctx: BodyContext }) {
  const byPosition = new Map(photos.map((photo) => [photo.position, photo]));
  return (
    <div className="preview">
      {bodyBlocks(body, ctx).map((block, index) => {
        if (block.kind === "photo") {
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
        if (block.kind === "divider") return <hr key={index} />;
        const html = blockHtml(block, ctx);
        return html ? <div key={index} className="decor-block" dangerouslySetInnerHTML={{ __html: html }} /> : null;
      })}
    </div>
  );
}

/**
 * 네이버 에디터에 서식째 붙여넣을 HTML. 에디터가 제목 태그를 버려도 남도록 서식을 인라인 스타일로 준다.
 * 블록 사이에는 빈 줄(<p><br></p>)을 하나씩 넣는다. 소제목 바로 뒤에는 넣지 않는다.
 */
export function bodyAsHtml(body: string, ctx: BodyContext): string {
  let html = "";
  let afterHeading = false;
  bodyBlocks(body, ctx).forEach((block) => {
    const part = blockHtml(block, ctx);
    if (!part) return;
    if (html && !afterHeading) html += BLANK;
    html += part;
    afterHeading = block.kind === "heading";
  });
  return html;
}

/** 서식을 받지 못하는 곳에 붙여넣을 글자. 표시 기호를 빼고 사진 자리는 (사진 N) 으로 남긴다. */
export function bodyForPaste(body: string, ctx: BodyContext): string {
  return bodyBlocks(body, ctx)
    .map((block) => {
      switch (block.kind) {
        case "heading":
          return stripInline(block.text);
        case "photo":
          return `(사진 ${block.position})`;
        case "store":
          if (!hasStore(ctx)) return "";
          return [ctx.store_name.trim(), ...storeParagraphs(ctx).map((lines) => lines.join("\n"))]
            .filter(Boolean)
            .join("\n\n");
        case "map":
          return ctx.store_address.trim() ? "(지도: 네이버 글쓰기의 '장소' 버튼으로 추가)" : "";
        case "hashtags":
          return ""; // 태그는 따로 복사한다
        case "center":
        case "title":
          return block.lines.map(stripInline).join("\n");
        case "rating":
          return ""; // 예전 글의 별점 블록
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

/** 휴대폰 앱에 붙여 넣은 뒤 직접 칠할 곳 한 군데. paragraph: 본문 글이 있는 블록(소제목·문단·가운데 줄·제목·강조 문장)을 센 번호. */
export type ColorSpot = { paragraph: number; text: string; color: string };

/**
 * 본문의 {파랑:…} {분홍:…} {보라:…} {회색:…} ==형광펜== 문구를 나오는 순서대로 모은다.
 * 서식 복사(blockHtml)가 색을 그리는 블록(문단·가운데 줄·제목·강조 문장)만 센다. 소제목은 색을 그리지 않아 뺀다.
 */
export function colorSpots(body: string, ctx: BodyContext): ColorSpot[] {
  const spots: ColorSpot[] = [];
  let paragraph = 0;
  for (const block of bodyBlocks(body, ctx)) {
    let texts: string[];
    if (block.kind === "paragraph" || block.kind === "quote") texts = [block.text];
    else if (block.kind === "center" || block.kind === "title") texts = block.lines;
    else if (block.kind === "heading") texts = [];
    else continue;
    paragraph += 1;
    for (const text of texts) {
      for (const m of text.matchAll(/==(.+?)==|\{(파랑|분홍|보라|회색):(.+?)\}/g)) {
        spots.push(
          m[1] !== undefined
            ? { paragraph, text: stripInline(m[1]), color: "형광펜(노랑)" }
            : { paragraph, text: stripInline(m[3]), color: m[2] },
        );
      }
    }
  }
  return spots;
}

/**
 * 본문을 블록 단위 원문으로 나눈다(빈 줄 기준, ::: 블록은 안의 빈 줄과 상관없이 한 덩어리).
 * 수정 요청에서 "이 부분만 고치기"의 대상으로 쓰며, 서버는 이 원문을 본문에서 찾아 바꾼다.
 */
export function rawBlocks(body: string): string[] {
  const blocks: string[] = [];
  let current: string[] = [];
  let inFence = false;
  const flush = () => {
    if (current.some((line) => line.trim())) blocks.push(current.join("\n").trim());
    current = [];
  };
  for (const line of body.replace(/\r\n?/g, "\n").split("\n")) {
    const trimmed = line.trim();
    if (!inFence && /^:::\s*[a-z]+$/i.test(trimmed)) {
      flush();
      inFence = true;
      current.push(line);
      continue;
    }
    if (inFence) {
      current.push(line);
      if (trimmed === ":::") {
        inFence = false;
        flush();
      }
      continue;
    }
    if (!trimmed) flush();
    else current.push(line);
  }
  flush();
  return blocks;
}
