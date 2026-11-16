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
 *
 * 무신사 목록 구조(2026-11-16 사용자가 준 카드 HTML로 확인):
 * - 카드는 링크(<a>)가 아니라 `div.gtm-impression-content[data-content-type="preuser"]`이고, 체험단 번호는 `data-content-id`,
 *   이름은 `data-content-name`, 사진은 안쪽 img. 상세 주소는 https://www.musinsa.com/preuser/events/<번호>.
 * - 목록이 가상 스크롤(virtuoso-grid)이라 화면에 보이는 카드만 HTML에 있다. 그래서 한 번에 읽지 않고
 *   **수집 창**을 띄워, 사용자가 직접 스크롤하는 동안 나타나는 카드를 계속 모은다. 자동 스크롤·클릭·네트워크 요청은 하지 않는다.
 * - 수집 창이 떠 있을 때 북마크를 한 번 더 누르거나 [앱으로 보내기]를 누르면 보낸다.
 * - 예전 방식(href에 /preuser/events/<번호>가 있는 링크)도 함께 읽는다.
 */
const BOOKMARKLET_SOURCE = `(function(){
var O=__ORIGIN__,M=${IMPORT_MAX},re=/\\/preuser\\/events\\/(\\d+)/,K="__blogAutoTrialCollector";
if(window[K]){window[K].send();return}
var map={},order=[];
function clean(s){return (s||"").replace(/\\s+/g," ").trim()}
function lines(el){var t=(el&&(el.innerText||el.textContent))||"";return t.split(/[\\r\\n]+/).map(clean).filter(function(s){return s&&!/^(D-?\\d+|D-DAY|\\d+([.,]\\d+)*\\s*(%|명|개)?|[\\d,]+명\\s*(신청|모집)|NEW|HOT|BEST|UP)$/i.test(s)})}
function pic(el){var g=el.tagName==="IMG"?el:el.querySelector("img");if(!g)return "";var s=g.currentSrc||g.src||g.getAttribute("data-src")||"";if(s.indexOf("//")===0)s="https:"+s;return /^https?:/i.test(s)?s:""}
function add(id,title,el){if(!id||map[id]||order.length>=M)return;var L=lines(el),t=clean(title)||L.join(" "),b="";for(var i=0;i<L.length;i++){if(L[i]!==t&&t.indexOf(L[i])!==0&&L[i].length<=30){b=L[i];break}}if(!b&&L.length&&L[0].length<=30&&L[0]!==t)b=L[0];
map[id]={url:"https://www.musinsa.com/preuser/events/"+id,title:t.slice(0,${TITLE_MAX}),brand:b,image:pic(el)};order.push(id);upd()}
function scan(){var c=document.querySelectorAll("[data-content-type=preuser][data-content-id]");for(var i=0;i<c.length;i++){var id=(c[i].getAttribute("data-content-id")||"").replace(/\\D/g,"");add(id,c[i].getAttribute("data-content-name"),c[i])}
var a=document.querySelectorAll("a[href]");for(var j=0;j<a.length;j++){var m=re.exec(a[j].getAttribute("href")||"");if(m)add(m[1],"",a[j])}}
var box=document.createElement("div");box.setAttribute("style","position:fixed;right:16px;bottom:16px;z-index:2147483647;background:#111;color:#fff;padding:12px 14px;border-radius:12px;font:14px/1.4 sans-serif;box-shadow:0 4px 16px rgba(0,0,0,.3);max-width:260px");
var msg=document.createElement("div"),go=document.createElement("button"),x=document.createElement("button");
go.textContent="앱으로 보내기";x.textContent="닫기";
[go,x].forEach(function(b){b.setAttribute("style","margin:8px 6px 0 0;padding:6px 10px;border:0;border-radius:8px;font:inherit;cursor:pointer;"+(b===go?"background:#03c75a;color:#fff":"background:#444;color:#fff"))});
box.appendChild(msg);box.appendChild(go);box.appendChild(x);document.body.appendChild(box);
function upd(){msg.textContent="체험단 "+order.length+"개 모음. 목록을 끝까지 천천히 내린 뒤 보내 주세요."}
var ob=new MutationObserver(function(){scan()});ob.observe(document.body,{childList:true,subtree:true});
function stop(){ob.disconnect();window.removeEventListener("scroll",scan);if(box.parentNode)box.parentNode.removeChild(box);delete window[K]}
function enc(s){var b=new TextEncoder().encode(s),r="";for(var i=0;i<b.length;i+=8192)r+=String.fromCharCode.apply(null,Array.prototype.slice.call(b,i,i+8192));return btoa(r).replace(/\\+/g,"-").replace(/\\//g,"_").replace(/=+$/,"")}
function send(){scan();var items=order.map(function(id){var it=map[id],o={url:it.url};if(it.title)o.title=it.title;if(it.brand)o.brand=it.brand;if(it.image)o.image_url=it.image;return o});
var url=O+"/trials/import"+(items.length?"#d="+enc(JSON.stringify({v:1,items:items})):"#none");stop();var w=window.open(url,"_blank");if(!w)location.href=url}
go.onclick=send;x.onclick=stop;window.addEventListener("scroll",scan,{passive:true});window[K]={send:send};scan();upd()})()`;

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
