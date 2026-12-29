// #208 전후 그림: AUDIT_WEB(뒤)과 AUDIT_WEB_BEFORE(전)의 같은 편을 같은 자리에서 찍어 $AUDIT_DIR/shots/f3-<이름>-<before|after>-<곳>.png로.
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
const { chromium } = createRequire(import.meta.url)("playwright");
const DIR = process.env.AUDIT_DIR, OUT = path.join(DIR, "shots");
const WEBS = { before: process.env.AUDIT_WEB_BEFORE ?? "http://127.0.0.1:3001", after: process.env.AUDIT_WEB ?? "http://127.0.0.1:3000" };
const ids = JSON.parse(fs.readFileSync(path.join(DIR, "flow3.json"), "utf8"));
const { password } = JSON.parse(fs.readFileSync(path.join(DIR, "login.json"), "utf8"));
const only = process.argv.slice(2);
const VIEWS = { "390": { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 }, pc: { viewport: { width: 1280, height: 900 } }, dark: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2, colorScheme: "dark" } };
const names = Object.keys(ids).filter((n) => !only.length || only.some((o) => n.startsWith(o)));
const jobs = names.flatMap((name) => Object.keys(WEBS).flatMap((side) => Object.keys(VIEWS).filter((v) => v === "390" || /^doll-(script|visual|video|high)$|^plain-script$/.test(name)).map((view) => ({ name, side, view }))));
const browser = await chromium.launch();
const contexts = {};
for (const side of Object.keys(WEBS)) for (const view of Object.keys(VIEWS)) {
  const context = await browser.newContext({ ...VIEWS[view], baseURL: WEBS[side], locale: "ko-KR", timezoneId: "Asia/Seoul" });
  await context.request.post("/api/login", { data: { username: "tester", password } });
  contexts[`${side}-${view}`] = context;
}
const work = async () => {
  for (let job; (job = jobs.shift()); ) {
    const page = await contexts[`${job.side}-${job.view}`].newPage();
    await page.goto(`/shortform/${ids[job.name]}`);
    await page.getByRole("tablist").waitFor();
    await page.waitForLoadState("networkidle").catch(() => {});
    await page.waitForTimeout(300);
    const height = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight);
    for (const [spot, y] of [["top", 0], ["mid", height / 2], ["end", height]]) {
      await page.evaluate((to) => scrollTo(0, to), y);
      await page.waitForTimeout(120);
      await page.screenshot({ path: path.join(OUT, `f3-${job.name}-${job.view}-${job.side}-${spot}.png`) });
    }
    await page.close();
  }
};
await Promise.all([1, 2, 3, 4].map(work));
await browser.close();
