// #211 써 둔 대본 붙여 넣기: 점검 서버(audit_server.py)와 화면 서버(뒤 AUDIT_WEB, 전 AUDIT_WEB_BEFORE)를 띄운 뒤 눌러 보고 찍는다.
//   AUDIT_DIR=<폴더> node paste.mjs  → 결과는 화면에, 그림은 $AUDIT_DIR/shots/p-<이름>-<390|pc>.png
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { ctl, DIR, OUT } from "./lib.mjs";
const { chromium } = createRequire(import.meta.url)("playwright");
const WEB = process.env.AUDIT_WEB ?? "http://127.0.0.1:3000", BEFORE = process.env.AUDIT_WEB_BEFORE ?? "http://127.0.0.1:3001";
const { password } = JSON.parse(fs.readFileSync(path.join(DIR, "login.json"), "utf8"));
const SCRIPT = fs.readFileSync(new URL("../../../backend/tests/test_shortform_paste.py", import.meta.url), "utf8").match(/SCRIPT = """([\s\S]*?)\n"""/)[1];
const LINES = SCRIPT.split("\n");
const FACTS = ["1. 라면은 1958년에 처음 나왔습니다.", "", "2. 면을 기름에 튀기면 구멍이 생깁니다.", "3. 물이 그 구멍으로 들어갑니다.", "4. 그래서 3분이면 익습니다.", "5. 봉지는 은색입니다.", "6. 오늘 저녁에도 하나 끓여 볼까요?"].join("\n");

const browser = await chromium.launch();
const context = async (baseURL, view) => {
  const made = await browser.newContext({ baseURL, locale: "ko-KR", timezoneId: "Asia/Seoul", ...view });
  made.setDefaultTimeout(8000);
  await made.request.post("/api/login", { data: { username: "tester", password } });
  return made;
};
const PHONE = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 }, PC = { viewport: { width: 1280, height: 900 }, deviceScaleFactor: 2 };
let bad = 0;
const check = (what, ok, more = "") => { if (!ok) bad += 1; console.log(ok ? "✓" : "✗", what, more); };

/** 한 화면 크기에서 처음부터 끝까지. */
async function walk(size, view) {
  const page = await (await context(WEB, view)).newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const say = (what, ok, more) => check(`${size} ${what}`, ok, more);
  const shot = async (name, full = true) => {
    await page.waitForTimeout(250);
    const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    say(`${name}: 옆 넘침 없음`, over <= 0, over > 0 ? `${over}px` : "");
    const primary = await page.locator("main .btn.primary:visible, main button.primary:visible").count();
    if (name !== "over-open") say(`${name}: 파란 버튼 하나 이하`, primary <= 1, `${primary}개`);
    await page.evaluate(() => scrollTo(0, 0));
    await page.waitForTimeout(100);
    await page.screenshot({ path: path.join(OUT, `p-${name}-${size}.png`), fullPage: full });
  };
  const button = (name) => page.getByRole("button", { name, exact: true });
  const said = () => page.evaluate(async () => (await (await fetch(`/api/shortforms/${location.pathname.split("/").pop()}`)).json()).scenes.map((s) => s.text));
  const id = () => Number(page.url().split("/").pop());

  await page.goto("/shortform/new");
  await page.getByRole("radio", { name: "주제 한 줄" }).waitFor();
  await shot("new-topic");
  await page.getByRole("radio", { name: "써 둔 대본" }).click();
  say("빈 칸이면 시작할 수 없음", await button("이 대본으로 시작").isDisabled());
  await shot("new-empty", false);
  const long = LINES.map((line, i) => (i === 4 ? `${line} 다들 귀를 기울였는데 정말로 위쪽에서 나는 소리가 맞았습니다.` : line)).join("\n");
  await page.getByLabel("써 둔 대본", { exact: true }).last().fill(long);
  say("긴 줄: 몇 번째 줄이 몇 자인지", /5번째 줄이 \d+자예요/.test(await page.locator("main").innerText()));
  say("긴 줄: 글이 잘리지 않음", (await page.locator("#sf-script").inputValue()) === long);
  say("긴 줄: 시작할 수 없음", await button("이 대본으로 시작").isDisabled());
  await shot("new-long");
  await page.reload();
  await page.locator("#sf-script").waitFor();
  say("새로 고쳐도 글이 남음", (await page.locator("#sf-script").inputValue()) === long);
  await page.locator("#sf-script").fill(SCRIPT);
  await page.getByRole("radio", { name: "병맛" }).click();
  say("장면 수를 셈", (await page.locator("main").innerText()).includes("장면 15개"));
  await shot("new-ready");
  await page.waitForTimeout(700); // 막 나온 띠의 버튼은 0.6초 동안 받지 않는다(StepAction)
  await button("이 대본으로 시작").click();
  await page.waitForURL(/shortform\/\d+$/);
  const one = id();
  await button("그만 채우기").waitFor();
  say("누르자마자 대본이 보이고 글자까지 같음", JSON.stringify(await said()) === JSON.stringify(LINES));
  await shot("filling", false);
  await button("그만 채우기").click();
  await button("다시 하기").waitFor();
  await shot("stopped", false);
  await page.waitForTimeout(700);
  await button("다시 하기").click();
  await button("그만 채우기").waitFor();
  await ctl.settle(one);
  await button("대본 승인").waitFor();
  say("채운 뒤에도 글자까지 같음", JSON.stringify(await said()) === JSON.stringify(LINES));
  const text = await page.locator("main").innerText();
  say("직접 쓴 대본이라고 보임, 말하는 이 넷", text.includes("직접 쓴 대본") && (text.match(/말하는 이:/g) ?? []).length === 4);
  await shot("review");

  // 이미 있는 편: 더보기 → 붙여 넣기 → 되돌리기
  await page.locator("summary", { hasText: "더보기:" }).last().click();
  await button("써 둔 대본 붙여 넣기").click();
  await page.locator("#paste-script").fill(FACTS);
  await page.getByRole("radio", { name: "담백하게" }).click();
  say("이미 있는 편: 제목 칸에 지금 제목", (await page.locator("#paste-script-title").inputValue()) === LINES[0]);
  await shot("over-open");
  await page.locator("#paste-script-title").fill("라면 이야기");
  await button("이 대본으로 바꾸기").click();
  await button("그만 채우기").waitFor();
  await ctl.settle(one);
  await button("대본 승인").waitFor();
  say("담백하게: 확인하기 전에는 승인할 수 없음", await button("대본 승인").isDisabled());
  say("담백하게: 번호와 빈 줄만 빠짐", JSON.stringify(await said()) === JSON.stringify(FACTS.split("\n").filter(Boolean).map((l) => l.slice(3))));
  await shot("plain-review");
  for (let left = await page.getByRole("checkbox", { name: /직접 확인함/ }).count(), i = 0; i < left; i += 1) {
    await page.getByRole("checkbox", { name: /직접 확인함/ }).nth(i).click();
    await page.waitForTimeout(400);
  }
  say("담백하게: 모두 확인하면 승인할 수 있음", await button("대본 승인").isEnabled());
  await page.locator("summary", { hasText: "더보기:" }).last().click();
  await button("이전 대본으로 되돌리기").click();
  await page.getByRole("alertdialog").getByRole("button").first().click();
  await page.getByText("윗집이 또").first().waitFor();
  say("되돌리면 글과 제목이 돌아옴", JSON.stringify(await said()) === JSON.stringify(LINES) && (await page.locator("h1").innerText()) === LINES[0]);
  say("화면 오류 없음", errors.length === 0, errors.join(" | "));

  const old = await (await context(BEFORE, view)).newPage();
  await old.goto("/shortform/new");
  await old.getByRole("button", { name: "시작", exact: true }).waitFor();
  await old.waitForTimeout(300);
  await old.screenshot({ path: path.join(OUT, `p-new-before-${size}.png`), fullPage: true });
  // AI가 쓴 편의 "더보기: 대본 다시 쓰기" 전후
  const made = await page.request.post("/api/shortforms", { data: { seed: "라면 한 봉지", mood: "absurd" } });
  const other = (await made.json()).id;
  await ctl.settle(other);
  for (const [side, tab] of [["before", old], ["after", page]]) {
    await tab.goto(`/shortform/${other}`);
    const more = tab.locator("summary", { hasText: "더보기:" }).last();
    await more.click();
    await tab.waitForTimeout(300);
    await more.locator("xpath=..").screenshot({ path: path.join(OUT, `p-more-${side}-${size}.png`) });
  }
}
await ctl.set({ worker: "idle", program: "on" });
const done = await Promise.allSettled([walk("390", PHONE), walk("pc", PC)]);
for (const one of done) if (one.status === "rejected") { bad += 1; console.log("✗ 멈춤", one.reason.message.slice(0, 600)); }
await browser.close();
console.log(bad ? `실패 ${bad}개` : "모두 됨");
process.exit(bad ? 1 : 0);
