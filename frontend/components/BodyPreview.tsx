import { RATING_FIELDS, type Decor, type Photo } from "@/lib/api";

/*
 * 본문 표시 형식 (AI 지시문 backend/app/ai/base.py 의 FORMAT_RULES 와 맞춘다)
 *   블록: ## 소제목 · [사진N] · [가게정보] · [지도] · > 강조 문장 · ---
 *         [해시태그] 는 예전 글에만 있다. 태그는 따로 복사하므로 미리보기·서식 복사·글자 복사 모두에서 뺀다
 *         :::center ~ ::: (가운데 짧은 줄) · :::title ~ ::: (제목 블록) · :::rating ~ ::: (별점, "항목: 이유")
 *   문장 안: **굵게** · ==형광펜== · {파랑:…} {분홍:…} {보라:…} {회색:…}
 * 블록은 빈 줄로 나눈다. 미리보기와 서식 복사는 같은 HTML(blockHtml)을 쓰고, 글자 복사는 bodyForPaste를 쓴다.
 * 서식은 네이버 에디터 붙여넣기 시험(/paste-test)에서 살아남는 것만 쓴다.
 * 컨셉이 review(맛집 리뷰형)이면 글 전체를 가운데 정렬하고 가게 정보를 가운데 블록으로 그린다.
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

/** 본문을 그리는 데 필요한 글의 값: 컨셉, 가게 정보, 별점, 태그. */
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

function storeItems(ctx: BodyContext): StoreItem[] {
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

const hasStore = (ctx: BodyContext) => Boolean(ctx.store_name.trim()) || storeItems(ctx).length > 0;

/** 별점 블록의 "항목: 이유" 줄을 사용자가 매긴 점수와 짝짓는다. 점수가 없는 항목은 뺀다. */
function ratingRows(lines: string[], ctx: BodyContext): [label: string, score: number, reason: string][] {
  return lines.flatMap((line) => {
    const match = line.match(/^([^:：]+)[:：]\s*(.*)$/);
    const label = (match ? match[1] : line).replace(/[⭐★☆\d/]/g, "").trim();
    const field = RATING_FIELDS.find(([, name]) => name === label);
    const score = field ? ctx[field[0]] : 0;
    return score > 0 ? [[label, score, match ? match[2].trim() : ""] as [string, number, string]] : [];
  });
}

const stars = (score: number) => "⭐".repeat(score);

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
    case "rating": {
      const rows = ratingRows(block.lines, ctx);
      if (!rows.length) return "";
      return rows
        .map(([label, score, reason]) => p(sized(`<b>${escapeHtml(label)}</b> ${stars(score)}${reason ? `<br>${inlineHtml(reason)}` : ""}`)))
        .join("");
    }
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
      {parseBody(body).map((block, index) => {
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
        if (block.kind === "store" && !hasStore(ctx)) {
          return <p key={index} className="muted">[가게정보] (가게 정보를 적지 않아 붙여넣을 때는 빠집니다)</p>;
        }
        if (block.kind === "rating" && !ratingRows(block.lines, ctx).length) {
          return <p key={index} className="muted">[별점] (별점을 매기지 않아 붙여넣을 때는 빠집니다)</p>;
        }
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
  parseBody(body).forEach((block) => {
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
  return parseBody(body)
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
          return ratingRows(block.lines, ctx)
            .map(([label, score, reason]) => `${label} ${stars(score)}${reason ? `\n${stripInline(reason)}` : ""}`)
            .join("\n");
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
