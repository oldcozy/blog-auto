// #216 여러 개 한꺼번에 올리기: 점검 서버(audit_server.py)와 화면 서버(뒤 AUDIT_WEB, 전 AUDIT_WEB_BEFORE)를 띄운 뒤 눌러 보고 찍는다.
//   AUDIT_DIR=<폴더> node bulk.mjs  → 결과는 화면에, 그림은 $AUDIT_DIR/shots/b-<이름>-<390|pc>.png (ffmpeg 필요)
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { ctl, DIR, OUT } from "./lib.mjs";
const { chromium } = createRequire(import.meta.url)("playwright");
const WEB = process.env.AUDIT_WEB ?? "http://127.0.0.1:3000", BEFORE = process.env.AUDIT_WEB_BEFORE ?? "http://127.0.0.1:3001";
const { password } = JSON.parse(fs.readFileSync(path.join(DIR, "login.json"), "utf8"));

// 색이 다른 조각들과 망가진 파일
const FILES = path.join(DIR, "files");
fs.mkdirSync(FILES, { recursive: true });
const COLORS = ["red", "orange", "gold", "green", "teal", "blue", "purple", "pink", "brown", "gray", "navy", "olive", "coral", "cyan", "lime", "maroon", "tan", "plum"];
const clips = COLORS.map((color, i) => {
  const file = path.join(FILES, `조각-${String(i + 1).padStart(2, "0")}-${color}.mp4`);
  if (!fs.existsSync(file)) execFileSync("ffmpeg", ["-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", `color=${color}:s=1080x1920:r=30`, "-t", "2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", file]);
  return file;
});
const broken = path.join(FILES, "망가진-파일.mp4");
fs.writeFileSync(broken, "이것은 영상이 아니에요");
const hash = (body) => createHash("sha256").update(body).digest("hex");
const nameOf = new Map(clips.map((file) => [hash(fs.readFileSync(file)), path.basename(file)]));

const browser = await chromium.launch({ env: { ...process.env, LC_ALL: "C.UTF-8" } }); // 한글 파일 이름을 고르려면
const context = async (baseURL, view) => {
  const made = await browser.newContext({ baseURL, locale: "ko-KR", timezoneId: "Asia/Seoul", ...view });
  made.setDefaultTimeout(8000);
  await made.request.post("/api/login", { data: { username: "tester", password } });
  return made;
};
const PHONE = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 }, PC = { viewport: { width: 1280, height: 900 }, deviceScaleFactor: 2 };
let bad = 0;
const check = (what, ok, more = "") => { if (!ok) bad += 1; console.log(ok ? "✓" : "✗", what, ok ? "" : more); };

async function walk(size, view, mood) {
  const doll = mood === "absurd", tag = `${size} ${doll ? "인형" : "사진"}`;
  const page = await (await context(WEB, view)).newPage(), old = await (await context(BEFORE, view)).newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("dialog", (d) => d.accept());
  const say = (what, ok, more) => check(`${tag} ${what}`, ok, more);
  const button = (name) => page.getByRole("button", { name, exact: true });
  const shot = async (name, target = page) => {
    await target.waitForTimeout(250);
    const over = await target.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    const primary = await target.locator("main .btn.primary:visible").count();
    if (target === page) say(`${name}: 옆 넘침 없음, 파란 버튼 하나 이하`, over <= 0 && primary <= 1, `넘침 ${over}, 파란 버튼 ${primary}`);
    await target.evaluate(() => scrollTo(0, 0));
    await target.waitForTimeout(100);
    await target.screenshot({ path: path.join(OUT, `b-${doll ? "doll-" : ""}${name}-${size}.png`), fullPage: true });
  };
  const request = async (method, url, data) => (await page.request.fetch(url, { method, ...(data ? { data } : {}) })).json();
  const get = () => request("GET", `/api/shortforms/${id}`);
  /** 장면마다 지금 붙은 파일의 이름(없으면 -) */
  const order = async () => {
    const out = [];
    for (const v of (await get()).visuals) out.push(v.has_file ? nameOf.get(hash(await (await page.request.get(`/api/shortforms/${id}/scenes/${v.n}/file?v=${v.file_v}`)).body())) ?? "다른 것" : "-");
    return out;
  };
  const names = () => page.locator("section[aria-labelledby=bulk-heading] li").evaluateAll((rows) => rows.map((row) => row.querySelector("[class*=fileName]")?.textContent ?? "-"));
  const choose = async (files, opener) => {
    const [chooser] = await Promise.all([page.waitForEvent("filechooser"), opener.click()]);
    await chooser.setFiles(files);
    await page.waitForTimeout(150);
  };
  const base = (list) => list.map((file) => path.basename(file));
  const main = (name) => page.locator("#step-main", { hasText: name });

  const { id } = await request("POST", "/api/shortforms", { seed: doll ? "강아지가 대신 출근했다" : "거울은 왜 좌우만 바뀔까", mood });
  await ctl.settle(id);
  const count = (await get()).scenes.length;

  // 승인할 때 고르기
  await old.goto(`/shortform/${id}`);
  await old.locator("#todo-heading").waitFor();
  await shot("approve-before", old);
  await page.goto(`/shortform/${id}`);
  await page.locator("#todo-heading").waitFor();
  say("기본은 AI가 만들기", (await page.getByRole("radio", { name: "AI가 만들기" }).getAttribute("aria-checked")) === "true");
  await page.getByRole("radio", { name: "내가 올리기" }).click();
  say("한 줄이 고른 것을 말함", (await page.locator("#step-starts").innerText()).includes("AI가 만들기 시작하지 않아요"));
  await shot("approve");
  await page.waitForTimeout(700);
  await main("대본 승인").click();
  await main("올릴 파일 고르기").waitFor();
  const approved = await get();
  say("만들기를 시작하지 않고 그림·목소리로", approved.status === "voice_wait" && approved.assets.length === 0, approved.status);
  if (doll) {
    await page.getByRole("button", { name: "장면 1 더보기" }).click();
    say("인형 편 장면에서도 하나씩 올릴 수 있음", await page.locator("#visual-row-1").getByRole("button", { name: "영상 조각 올리기" }).isVisible());
    await page.getByRole("button", { name: "장면 1 접기" }).click();
  }
  await shot("empty");

  // 여러 개 고르기 → 순서 바꾸기 → 빼기 → 남는 파일
  await page.waitForTimeout(700);
  const first = clips.slice(0, count - 2);
  await choose([first[1], first[0], ...first.slice(2)], main("올릴 파일 고르기"));
  say("고른 차례대로 1번부터", JSON.stringify((await names()).slice(0, 3)) === JSON.stringify(base([first[1], first[0], first[2]])), (await names()).join(","));
  await page.locator("#bulk-0-down").click();
  await page.waitForTimeout(100);
  say("[아래로]로 순서가 바뀌고 초점이 따라감", JSON.stringify((await names()).slice(0, count - 2)) === JSON.stringify(base(first)) && (await page.evaluate(() => document.activeElement.id)) === "bulk-1-down");
  await shot("order");
  await choose(clips.slice(count - 2, count + 1), button("파일 더 고르기"));
  const said = await page.locator("section[aria-labelledby=bulk-heading]").innerText();
  say("장면보다 많으면 남는 파일을 알림", said.includes("1개 있어요") && said.includes("들어갈 장면 없음"));
  await shot("too-many");
  await page.getByRole("button", { name: `${base(clips)[count]} 빼기` }).click();
  await page.getByRole("button", { name: `${base(clips)[count - 1]} 빼기` }).click();
  await page.getByRole("button", { name: `${base(clips)[count - 2]} 빼기` }).click();
  say("[빼기]로 빠짐", JSON.stringify(await names()) === JSON.stringify([...base(first), "-", "-"]));
  await page.getByRole("tab", { name: /대본/ }).click();
  await page.getByRole("tab", { name: /그림·목소리/ }).click();
  say("다른 탭을 보고 와도 고른 파일이 남음", (await names()).filter((n) => n !== "-").length === count - 2);

  // 하나는 연결이 끊기고 하나는 망가진 파일 → 나머지는 가고, 실패한 것만 다시
  await page.getByRole("button", { name: `장면 ${count}에 넣을 파일 고르기` }).scrollIntoViewIfNeeded();
  await choose([broken], page.getByRole("button", { name: `장면 ${count}에 넣을 파일 고르기` }));
  let cut = 0;
  await page.route(`**/scenes/3/upload`, async (route) => { if ((cut += 1) === 1) await route.abort(); else await route.continue(); });
  await page.route(`**/scenes/4/upload`, async (route) => { await new Promise((r) => setTimeout(r, 900)); await route.continue(); });
  await page.waitForTimeout(700);
  await main(`${count - 1}개 올리기`).click();
  await main("4번째 올리는 중").waitFor();
  say("몇 번째를 올리는지 보임", (await page.locator("section[aria-labelledby=todo-heading]").innerText()).includes(`${count - 1}개 가운데 4번째를 장면 4에 올리는 중`));
  await page.screenshot({ path: path.join(OUT, `b-${doll ? "doll-" : ""}sending-${size}.png`) });
  await main("못 올린 2개 다시 올리기").waitFor({ timeout: 20000 });
  const want = base(first);
  say("둘이 실패해도 나머지는 올라감", JSON.stringify(await order()) === JSON.stringify([...want.map((n, i) => (i === 2 ? "-" : n)), "-", "-"]), (await order()).join(","));
  say("실패한 것만 까닭과 함께 남음", (await page.locator("section[aria-labelledby=bulk-heading] .notice.warn").count()) === 2);
  await shot("failed");
  await page.getByRole("button", { name: "망가진-파일.mp4 빼기" }).click();
  say("올리기 시작한 뒤에는 빼도 남은 것이 당겨지지 않음", JSON.stringify(await names()) === JSON.stringify([want[2], "-", "-"]), (await names()).join(","));
  await page.waitForTimeout(700);
  await main("못 올린 1개 다시 올리기").click();
  await main(`빈 장면 2개는 AI가 만들기`).waitFor();
  say("다시 하면 제자리에 들어감", JSON.stringify(await order()) === JSON.stringify([...want, "-", "-"]), (await order()).join(","));
  await shot("half");

  // 올린 뒤 순서 고치기: 서로 바꾸기, 빈 장면으로 옮기기
  await button("순서 고치기").click();
  await page.locator("#order-1-down").click();
  await page.waitForFunction(() => document.activeElement?.id === "order-2-down");
  say("두 장면을 서로 바꿈", JSON.stringify((await order()).slice(0, 2)) === JSON.stringify([want[1], want[0]]));
  await page.locator(`#order-${count - 2}-down`).click();
  await page.waitForFunction((n) => document.activeElement?.id === `order-${n}-down`, count - 1);
  say("빈 장면으로 옮김", JSON.stringify((await order()).slice(-3)) === JSON.stringify(["-", want.at(-1), "-"]));
  await shot("swap");
  await button("닫기").click();

  // 나머지: 휴대폰의 인형 편은 모두 올리고, 그 밖에는 AI에게 맡긴다
  const all = doll && size === "390";
  if (all) {
    await choose(clips.slice(count, count + 2), button("올릴 파일 고르기"));
    await page.waitForTimeout(700);
    await main("영상 2개 올리기").click();
  } else {
    await page.waitForTimeout(700);
    await main(`빈 장면 2개는 AI가 만들기`).click();
    await page.waitForTimeout(400);
    await ctl.settle(id);
  }
  await page.getByRole("radio", { name: "목소리 없이" }).click();
  await main("영상 만들기").waitFor();
  const ready = await get();
  say("모든 장면이 참", ready.missing_pictures.length === 0 && ready.status === "voice_wait");
  say("올린 것은 AI가 건드리지 않음", (await order()).filter((n) => n.startsWith("조각")).length === (all ? count : count - 2));
  if (doll) say(all ? "모두 올린 인형 편: 저화질을 말하지 않음" : "인형 장면이 섞인 편: 저화질 초안부터라고 말함", (await page.locator("main").innerText()).includes("저화질") !== all);
  await shot("ready");
  const sent = await order();
  await page.waitForTimeout(700);
  await main("영상 만들기").click();
  await page.waitForTimeout(400);
  await ctl.settle(id);
  const made = await get();
  say("영상 확인까지", made.status === "final_review" && made.has_video, made.status);
  say("영상을 만든 뒤에도 순서 그대로", JSON.stringify(await order()) === JSON.stringify(sent));
  await page.locator("#step-main").waitFor();
  await shot("video");
  say("화면 오류 없음", errors.length === 0, errors.join(" | "));
}

/** 파일을 고른 사이 다른 창에서 화풍을 바꾸고 장면 2를 채웠다: 이어서 올리되 장면 2는 덮지 않는다. */
async function races() {
  const page = await (await context(WEB, PHONE)).newPage();
  const call = async (url, options) => (await page.request.fetch(url, options)).json();
  const { id } = await call("/api/shortforms", { method: "POST", data: { seed: "연필은 왜 노란색일까", mood: "plain" } });
  await ctl.settle(id);
  const at = async () => (await call(`/api/shortforms/${id}`)).updated_at;
  await call(`/api/shortforms/${id}/approve-script`, { method: "POST", data: { base_updated_at: await at(), pictures: "own" } });
  await page.goto(`/shortform/${id}`);
  await page.locator("#step-main").waitFor();
  await page.waitForTimeout(700);
  const [chooser] = await Promise.all([page.waitForEvent("filechooser"), page.locator("#step-main").click()]);
  await chooser.setFiles(clips.slice(0, 3));
  await call(`/api/shortforms/${id}/visual-style`, { method: "POST", data: { base_updated_at: await at(), text: "수채" } });
  await call(`/api/shortforms/${id}/scenes/2/upload`, { method: "POST", multipart: { file: { name: "other.mp4", mimeType: "video/mp4", buffer: fs.readFileSync(clips[9]) }, base_updated_at: await at() } });
  await page.waitForTimeout(700);
  await page.locator("#step-main", { hasText: "영상 3개 올리기" }).click();
  await page.getByText("3개 가운데 1개를 올리지 못했어요").waitFor();
  const sf = await call(`/api/shortforms/${id}`);
  const got = [];
  for (const v of sf.visuals.slice(0, 3)) got.push(nameOf.get(hash(await (await page.request.get(`/api/shortforms/${id}/scenes/${v.n}/file?v=${v.file_v}`)).body())));
  check("그사이 바뀐 편: 이어서 올리고 채워진 장면은 덮지 않음", JSON.stringify(got) === JSON.stringify([clips[0], clips[9], clips[2]].map((f) => path.basename(f))), got.join(","));
  check("그사이 바뀐 편: 못 넣은 파일은 까닭과 함께 남음", (await page.locator("section[aria-labelledby=bulk-heading]").innerText()).includes("다른 것이 들어가서 올리지 않았어요"));
}

/** 27번: 주제 후보 목록 두 곳, 전후. */
async function topics(size, view) {
  const page = await (await context(WEB, view)).newPage(), old = await (await context(BEFORE, view)).newPage();
  const made = await (await page.request.post("/api/shortforms", { data: { seed: "부엌", suggest: true, interests: ["과학"], mood: "plain" } })).json();
  await ctl.settle(made.id);
  const labels = [];
  for (const [where, url] of [["new", `/shortform/new?id=${made.id}`], ["step", `/shortform/${made.id}`]]) {
    for (const [side, target] of [["before", old], ["after", page]]) {
      await target.goto(url);
      await target.getByRole("list", { name: "주제 후보" }).getByRole("button").first().click();
      await target.waitForTimeout(250);
      const box = target.getByRole("list", { name: "주제 후보" }).locator("xpath=ancestor::*[contains(@class,'card')][1]");
      if (side === "after") labels.push(await box.locator(".actions .btn:visible").evaluateAll((all) => all.map((el) => `${el.innerText}/${el.className}`).filter((t) => /후보|주제/.test(t))));
      if (side === "after") check(`${size} 주제 후보(${where}): 옆 넘침 없음, 파란 버튼 하나`, (await target.evaluate(() => document.documentElement.scrollWidth - innerWidth)) <= 0 && (await target.locator("main .btn.primary:visible").count()) === 1);
      await box.screenshot({ path: path.join(OUT, `b-topic-${where}-${side}-${size}.png`) });
    }
  }
  check(`${size} 주제 후보: 두 곳의 버튼이 같음`, JSON.stringify(labels[0]) === JSON.stringify(labels[1]) && labels[0].length === 2, JSON.stringify(labels));
}

await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "" });
const done = await Promise.allSettled([walk("390", PHONE, "plain"), walk("pc", PC, "plain"), walk("390", PHONE, "absurd"), walk("pc", PC, "absurd"), races(), topics("390", PHONE), topics("pc", PC)]);
for (const one of done) if (one.status === "rejected") { bad += 1; console.log("✗ 멈춤", one.reason.message.slice(0, 700)); }
await browser.close();
console.log(bad ? `실패 ${bad}개` : "모두 됨");
process.exit(bad ? 1 : 0);
