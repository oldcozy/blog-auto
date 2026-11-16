/**
 * 체험단 목록 가져오기: 북마크릿 코드 만들기(buildBookmarklet)와 그 북마크릿이 넘긴 주소 조각 해석(parseImportHash).
 * 둘은 짝이다. 북마크릿은 {v:1, items:[...]}를 JSON → UTF-8 → base64url로 바꿔 `/trials/import#d=<데이터>`를 연다.
 * 링크를 하나도 못 찾으면 `#none`을 붙여 연다. 북마크릿은 네트워크 요청을 하지 않는다(보이는 화면만 읽는다).
 *
 * 이 파일은 다른 모듈을 쓰지 않는 순수 함수만 둔다(Node에서 바로 돌려 짝을 확인할 수 있게).
 */
import type { TrialImportItem } from "./api";

export const IMPORT_MAX = 500;
const TITLE_MAX = 300;
const BRAND_MAX = 100;
const URL_MAX = 1000;

/**
 * 북마크릿 본문(무신사 체험단 목록 화면에서 실행된다). __ORIGIN__ 자리에 우리 앱 주소가 들어간다.
 * 오래된 휴대폰 브라우저에서도 돌게 ES5 문법만 쓴다. 코드 전체를 encodeURIComponent로 감싸 복사·붙여넣기에서 글자가 깨지지 않게 한다.
 * - href에 /preuser/events/<숫자>가 있는 링크를 모아 숫자로 중복을 없앤다.
 * - 같은 체험단 링크가 여러 번 나오면 글자는 처음 찾은 것, 사진은 처음 찾은 것을 쓴다.
 * - 링크 안 글자가 없거나 사진이 없으면, 다른 체험단 링크가 섞이지 않는 범위에서 위 요소(최대 3단계)까지 넓혀 읽는다.
 * - 줄 단위 글자에서 D-3, 숫자, 퍼센트 같은 줄은 뺀다. 첫 줄이 짧으면(20자 이하) 브랜드, 나머지 앞 4줄을 이름으로.
 */
const BOOKMARKLET_SOURCE = `(function(){
var O=__ORIGIN__,M=${IMPORT_MAX},re=/\\/preuser\\/events\\/(\\d+)/;
function lines(el){var t=(el&&(el.innerText||el.textContent))||"";return t.split(/[\\r\\n]+/).map(function(s){return s.replace(/\\s+/g," ").trim()}).filter(function(s){return s&&!/^(D-?\\d+|D-DAY|\\d+([.,]\\d+)*\\s*(%|명|개)?|NEW|HOT|BEST|UP)$/i.test(s)})}
function others(el,id){var a=el.querySelectorAll("a[href]");for(var i=0;i<a.length;i++){var m=re.exec(a[i].getAttribute("href")||"");if(m&&m[1]!==id)return true}return false}
function pic(el){var g=el.tagName==="IMG"?el:el.querySelector("img");if(!g)return "";var s=g.currentSrc||g.src||g.getAttribute("data-src")||g.getAttribute("data-original")||"";return /^https?:/i.test(s)?s:""}
var links=document.querySelectorAll("a[href]"),map={},order=[];
for(var i=0;i<links.length;i++){var a=links[i],m=re.exec(a.getAttribute("href")||"");if(!m)continue;var id=m[1],box=a,ls=lines(a),im=pic(a);
for(var k=0;k<3&&(!ls.length||!im)&&box.parentElement&&!others(box.parentElement,id);k++){box=box.parentElement;if(!ls.length)ls=lines(box);if(!im)im=pic(box)}
var it=map[id];if(!it){if(order.length>=M)continue;it=map[id]={url:a.href.split(/[?#]/)[0],lines:[],image:""};order.push(id)}
if(!it.lines.length)it.lines=ls;if(!it.image)it.image=im}
var items=order.map(function(id){var it=map[id],L=it.lines.slice(0,8),o={url:it.url},b="";if(L.length>1&&L[0].length<=20)b=L.shift();var t=L.slice(0,4).join(" ").slice(0,${TITLE_MAX});if(t)o.title=t;if(b)o.brand=b;if(it.image)o.image_url=it.image;return o});
function enc(s){var b=new TextEncoder().encode(s),r="";for(var i=0;i<b.length;i+=8192)r+=String.fromCharCode.apply(null,Array.prototype.slice.call(b,i,i+8192));return btoa(r).replace(/\\+/g,"-").replace(/\\//g,"_").replace(/=+$/,"")}
var url=O+"/trials/import"+(items.length?"#d="+enc(JSON.stringify({v:1,items:items})):"#none");
var w=window.open(url,"_blank");if(!w)location.href=url})()`;

/** 북마크 주소로 쓸 `javascript:` 코드. origin은 우리 앱 주소(예: window.location.origin). */
export function buildBookmarklet(origin: string): string {
  const source = BOOKMARKLET_SOURCE.replace("__ORIGIN__", JSON.stringify(origin.replace(/\/+$/, ""))).replace(/\n/g, "");
  return `javascript:${encodeURIComponent(source)}`;
}

/** 북마크릿의 enc와 같은 변환(JSON 글자 → UTF-8 → base64url). 시험과 앱 안 만들기용. */
export function encodeImportData(items: TrialImportItem[]): string {
  const bytes = new TextEncoder().encode(JSON.stringify({ v: 1, items }));
  let binary = "";
  for (let i = 0; i < bytes.length; i += 8192) binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function decodeBase64Url(data: string): string {
  const base64 = data.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = Uint8Array.from(binary, (ch) => ch.charCodeAt(0));
  return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
}

const isHttpUrl = (value: string) => /^https?:\/\/[^\s]+\.[^\s]+/i.test(value);

const cleanText = (value: unknown, max: number) =>
  typeof value === "string" ? value.replace(/\s+/g, " ").trim().slice(0, max) : "";

/** 북마크릿이 넘긴 값 하나를 API 모양으로 다듬는다. 주소가 틀리면 null. */
function cleanItem(raw: unknown): TrialImportItem | null {
  if (!raw || typeof raw !== "object") return null;
  const value = raw as Record<string, unknown>;
  const url = cleanText(value.url, URL_MAX);
  if (!isHttpUrl(url)) return null;
  const item: TrialImportItem = { url };
  const title = cleanText(value.title, TITLE_MAX);
  const brand = cleanText(value.brand, BRAND_MAX);
  const image = cleanText(value.image_url, URL_MAX);
  if (title) item.title = title;
  if (brand) item.brand = brand;
  if (image && isHttpUrl(image)) item.image_url = image;
  return item;
}

function dedupe(items: TrialImportItem[]): TrialImportItem[] {
  const seen = new Set<string>();
  return items.filter((item) => {
    const key = item.url.replace(/[?#].*$/, "").replace(/\/+$/, "");
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export type ImportHash =
  | { kind: "none" } // 가져올 데이터 없음(그냥 연 화면)
  | { kind: "empty" } // 북마크릿이 링크를 못 찾음(#none)
  | { kind: "data"; items: TrialImportItem[] }
  | { kind: "error"; message: string };

/** `/trials/import`의 주소 조각(window.location.hash)을 해석한다. */
export function parseImportHash(hash: string): ImportHash {
  const fragment = hash.replace(/^#/, "");
  if (fragment === "none") return { kind: "empty" };
  const match = /(?:^|&)d=([A-Za-z0-9_-]*)/.exec(fragment);
  if (!match) return { kind: "none" };
  let payload: unknown;
  try {
    payload = JSON.parse(decodeBase64Url(match[1]));
  } catch {
    return { kind: "error", message: "받은 데이터를 읽지 못했어요. 무신사 화면에서 북마크를 다시 눌러 주세요." };
  }
  const list = Array.isArray(payload) ? payload : (payload as { items?: unknown } | null)?.items;
  if (!Array.isArray(list)) return { kind: "error", message: "받은 데이터 모양이 달라요. 북마크 코드를 새로 만들어 주세요." };
  const items = dedupe(list.map(cleanItem).filter((item): item is TrialImportItem => item !== null)).slice(0, IMPORT_MAX);
  return items.length ? { kind: "data", items } : { kind: "empty" };
}

/** 붙여넣은 글에서 http(s) 주소를 모두 꺼낸다(줄바꿈, 띄어쓰기, 쉼표 어디로 나눠도). */
export function parseLinkText(text: string): TrialImportItem[] {
  const urls = text.match(/https?:\/\/[^\s<>"'，,]+/gi) ?? [];
  return dedupe(urls.map((url) => ({ url: url.replace(/[).\]]+$/, "").slice(0, URL_MAX) })).filter((item) => isHttpUrl(item.url))).slice(
    0,
    IMPORT_MAX,
  );
}
