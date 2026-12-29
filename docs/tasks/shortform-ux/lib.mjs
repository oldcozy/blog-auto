// 숏폼 화면 점검 도구(이슈 #196 1부): 화면을 휴대폰(390px)·PC(1280px)로 찍고, 버튼·안내를 잰다.
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
const { chromium } = createRequire(import.meta.url)("playwright");

export const DIR = process.env.AUDIT_DIR;
export const OUT = path.join(DIR, "shots");
const API = process.env.AUDIT_API ?? "http://127.0.0.1:8000";
const WEB = process.env.AUDIT_WEB ?? "http://127.0.0.1:3000";
fs.mkdirSync(OUT, { recursive: true });

const post = async (url, body, headers = {}) => {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(body ?? {}) });
  const text = await res.text();
  let data = text;
  try { data = JSON.parse(text); } catch { /* 글 그대로 */ }
  return { status: res.status, data };
};
const must = async (promise) => {
  const { status, data } = await promise;
  if (status >= 400) throw new Error(`${status} ${JSON.stringify(data).slice(0, 300)}`);
  return data;
};
export const ctl = {
  set: (v) => must(post(`${API}/audit/set`, v)),
  step: (who) => must(post(`${API}/audit/step?who=${who}`)),
  settle: (id, until = "") => must(post(`${API}/audit/settle/${id}?until=${until}`)),
  patch: (id, v) => must(post(`${API}/audit/patch/${id}`, v)),
  owner: (id, name) => must(post(`${API}/audit/owner/${id}?username=${name}`)),
  muse: (token, upload = true) => must(post(`${API}/audit/muse`, { token, upload })),
};

/** 화면 안에서 재는 것: 버튼(이름·크기·눌리나), 안내가 말한 [버튼] 가운데 화면에 없는 것, 가로 넘침. */
const measure = () => {
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden" && el.checkVisibility(); };
  const name = (el) => (el.innerText || el.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
  const main = document.querySelector("main") ?? document.body;
  const controls = [...main.querySelectorAll("button, a.btn, summary, input[type=checkbox]")].filter(shown);
  const buttons = controls.map((el) => {
    const r = el.getBoundingClientRect();
    return { name: name(el) || el.getAttribute("aria-label") || el.type, tag: el.tagName.toLowerCase(), cls: el.className, off: Boolean(el.disabled), w: Math.round(r.width), h: Math.round(r.height), y: Math.round(r.top + scrollY) };
  });
  const text = main.innerText;
  const named = [...new Set([...text.matchAll(/\[([가-힣A-Z][^\]\n]{0,30})\]/g)].map((m) => m[1]))];
  const has = new Map(buttons.map((b) => [b.name, b]));
  const missing = named.filter((n) => !has.has(n)).map((n) => ({ n, near: buttons.filter((b) => b.name.includes(n) || n.includes(b.name)).map((b) => b.name) }));
  const off = named.filter((n) => has.get(n)?.off);
  return { buttons, named, missing, off, primary: buttons.filter((b) => / primary/.test(b.cls)).map((b) => `${b.name}${b.off ? "(꺼짐)" : ""}@${b.y}`), height: document.documentElement.scrollHeight,
    overflow: document.documentElement.scrollWidth - innerWidth, notices: [...main.querySelectorAll(".notice")].filter(shown).map((n) => n.innerText.replace(/\s+/g, " ")) };
};

export async function open(tag = path.basename(process.argv[1], ".mjs"), { scale = 1 } = {}) {
  const { password } = JSON.parse(fs.readFileSync(path.join(DIR, "login.json"), "utf8"));
  const browser = await chromium.launch();
  const make = async (width, height, more = {}) => {
    const context = await browser.newContext({ viewport: { width, height }, baseURL: WEB, locale: "ko-KR", timezoneId: "Asia/Seoul", ...more });
    context.setDefaultTimeout(8000);
    const res = await context.request.post("/api/login", { data: { username: "tester", password } });
    if (!res.ok()) throw new Error(`login ${res.status()} ${await res.text()}`);
    return context;
  };
  const phoneContext = await make(390, 844, { deviceScaleFactor: scale, isMobile: true, hasTouch: true });
  const pcContext = await make(1280, 900);
  const phone = await phoneContext.newPage();
  const pc = await pcContext.newPage();
  const log = [];
  const file = path.join(OUT, `${tag}.json`);
  /** 지금 휴대폰 화면을 찍고, 같은 주소를 PC로도 연다(pc: false면 휴대폰만 — 눌러서 연 상자는 PC로 옮겨지지 않는다). */
  async function shot(name, { pc: both = true, note = "" } = {}) {
    await phone.waitForTimeout(250);
    const row = { name, note, url: phone.url().replace(WEB, ""), phone: await phone.evaluate(measure) };
    await phone.screenshot({ path: path.join(OUT, `${name}-390.png`), fullPage: true });
    if (both) {
      await pc.goto("about:blank");
      await pc.goto(phone.url());
      await pc.waitForLoadState("networkidle").catch(() => {});
      await pc.waitForTimeout(250);
      row.pc = await pc.evaluate(measure);
      await pc.screenshot({ path: path.join(OUT, `${name}-pc.png`), fullPage: true });
    }
    log.push(row);
    fs.writeFileSync(file, JSON.stringify(log, null, 1));
    const p = row.phone;
    console.log(`■ ${name}  높이 ${p.height} 넘침 ${p.overflow} | 주 버튼 ${p.primary.join(", ") || "-"}`);
    if (p.missing.length) console.log(`   없는 [버튼]: ${p.missing.map((m) => `${m.n}${m.near.length ? `(비슷: ${[...new Set(m.near)].join("/")})` : ""}`).join(" · ")}`);
    if (p.off.length) console.log(`   꺼진 [버튼]: ${p.off.join(" · ")}`);
    return row;
  }
  const go = async (id, step = "") => {
    await phone.goto("about:blank");
    await phone.goto(`/shortform/${id}${step ? `#${step}` : ""}`);
    await phone.getByRole("tablist").waitFor();
  };
  const tab = (label) => phone.getByRole("tab", { name: label }).click();
  const click = (label, options = {}) => phone.getByRole("button", { name: label, exact: true, ...options }).first().click();
  /** 장면의 버튼: [더보기] 안에 접혀 있으면 먼저 편다(#205 전 화면에는 접힌 것이 없다). */
  const press = async (label) => {
    if (!(await phone.getByRole("button", { name: label, exact: true }).count())) await phone.getByRole("button", { name: /^장면 \d+ 더보기$/ }).first().click();
    await click(label);
  };
  const api = async (method, url, data) => {
    const res = await phoneContext.request.fetch(url, { method, ...(data === undefined ? {} : { data }) });
    let body = null;
    try { body = await res.json(); } catch { /* 빈 답 */ }
    return { status: res.status(), body };
  };
  const get = async (id) => (await api("GET", `/api/shortforms/${id}`)).body;
  /** 화면과 같은 요청. 답이 거절이면 까닭을 돌려준다. */
  const act = async (id, action, data = {}) => {
    const sf = await get(id);
    const { status, body } = await api("POST", `/api/shortforms/${id}/${action}`, { base_updated_at: sf.updated_at, ...data });
    return status >= 400 ? { refused: status, why: typeof body?.detail === "string" ? body.detail : JSON.stringify(body) } : body;
  };
  const id = () => Number(phone.url().match(/shortform\/(\d+)/)?.[1]);
  return { browser, phone, pc, shot, go, tab, click, press, api, get, act, id, phoneContext, close: () => browser.close() };
}
