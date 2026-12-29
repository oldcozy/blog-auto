// #208 눌러 보는 점검: node flow3.mjs [재기|누르기] (flow3_setup.mjs 뒤에). 한 줄에 하나씩 됨/안 됨.
import fs from "node:fs";
import path from "node:path";
import { ctl, DIR, open } from "./lib.mjs";
const part = process.argv[2] ?? "";
const TOP = process.env.PLACE === "top"; // StepAction의 PLACE를 "top"으로 바꿔 빌드한 화면을 볼 때
const ids = JSON.parse(fs.readFileSync(path.join(DIR, "flow3.json"), "utf8"));
const a = await open("flow3", { scale: 1 });
const { phone, go, act, get, api } = a;
let bad = 0;
const say = (what, ok, more = "") => { if (!ok) bad += 1; console.log(`${ok ? "됨" : "안 됨"} | ${what}${more ? ` | ${more}` : ""}`); };
const step = async (name, fn) => { try { await fn(); } catch (e) { say(name, false, String(e.message).split("\n").slice(0, 2).join(" ")); } };

/** 화면 안에서: 보이는 파란 버튼과 그 자리, 띠의 위쪽, 옆 넘침, 띠에 가린 끝 내용. */
const look = () => {
  const shown = (el) => el.checkVisibility() && el.getBoundingClientRect().height > 0;
  const blue = [...document.querySelectorAll("main .btn.primary")].filter(shown);
  const dock = document.querySelector("main .dock");
  const top = dock ? dock.getBoundingClientRect().top : innerHeight;
  const on = (el) => { const r = el.getBoundingClientRect(); const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return Boolean(at && (at === el || el.contains(at))); };
  const last = [...document.querySelectorAll("main .card")].filter(shown).at(-1);
  return { blue: blue.map((b) => b.innerText), hit: blue.filter(on).length, off: blue.map((b) => b.disabled), dock: Boolean(dock), dockText: dock?.innerText ?? "", overflow: document.documentElement.scrollWidth - innerWidth, clear: last ? Math.round(top - last.getBoundingClientRect().bottom) : null };
};
const scroll = async (page, where) => { await page.evaluate((w) => scrollTo(0, w * (document.documentElement.scrollHeight - innerHeight)), where); await page.waitForTimeout(80); };

async function measure(name) {
  const page = await a.phoneContext.newPage();
  await page.goto(`/shortform/${ids[name]}`);
  await page.getByRole("tablist").waitFor();
  await page.waitForLoadState("networkidle").catch(() => {});
  const seen = [];
  for (const where of [0, 0.5, 1]) { await scroll(page, where); seen.push(await page.evaluate(look)); }
  const one = seen.every((s) => s.blue.length === 1 && (TOP || s.hit === 1));
  say(`${name}: 맨 위·가운데·맨 아래에 주 버튼 하나`, one && (!TOP || !seen[0].dock), seen.map((s) => `${s.blue.join("+")}${s.hit ? "" : "(안 보임)"}`).join(" / "));
  say(`${name}: 옆 넘침 없음`, seen.every((s) => s.overflow <= 0));
  if (!TOP) say(`${name}: 맨 아래 내용이 띠에 가리지 않음`, seen[2].clear >= 0, `띠와의 사이 ${seen[2].clear}px`);
  // 영상: 재생 막대까지 위 막대와 띠 사이에 다 들어온다
  if (/video|high/.test(name) && !TOP) {
    for (const height of [844, 667]) {
      await page.setViewportSize({ width: 390, height });
      const fit = await page.evaluate(() => {
        const video = document.querySelector("main video"); const bar = document.querySelector(".appbar").getBoundingClientRect().bottom;
        scrollBy(0, video.getBoundingClientRect().top - bar - 4);
        const r = video.getBoundingClientRect(); const top = document.querySelector("main .dock").getBoundingClientRect().top;
        return { room: Math.round(top - r.bottom), over: Math.round(r.top - bar) };
      });
      say(`${name}: 영상과 재생 막대가 띠에 가리지 않음(${height}px)`, fit.room >= 0 && fit.over >= 0, `아래 남는 자리 ${fit.room}px`);
    }
    await page.setViewportSize({ width: 390, height: 844 });
  }
  // 탭 키: 처음부터 끝까지 가며 초점이 띠 뒤에 숨는지
  if (!TOP) {
    await scroll(page, 0);
    await page.evaluate(() => { document.activeElement?.blur(); });
    let reached = false; const hidden = [];
    for (let i = 0; i < 160; i += 1) {
      await page.keyboard.press("Tab");
      const at = await page.evaluate(() => {
        const el = document.activeElement; if (!el || el === document.body) return null;
        const dock = document.querySelector("main .dock"); const r = el.getBoundingClientRect();
        return { id: el.id, name: (el.innerText || el.getAttribute("aria-label") || el.id || el.tagName).slice(0, 20), inside: dock.contains(el), main: Boolean(el.closest("main")), under: !dock.contains(el) && r.bottom > dock.getBoundingClientRect().top + 1 && r.top < dock.getBoundingClientRect().bottom && el.tagName !== "VIDEO" };
      });
      if (!at) break;
      if (at.under) hidden.push(at.name);
      if (at.id === "step-main") { reached = true; break; }
    }
    say(`${name}: 탭 키로 띠까지 가고 초점이 띠 뒤에 숨지 않음`, reached && !hidden.length, hidden.slice(0, 4).join(", "));
  }
  await page.close();
}

if (part !== "누르기") {
  const names = Object.keys(ids).filter((n) => n !== "doll-novoice");
  await Promise.all([0, 1, 2].map(async () => { for (let n; (n = names.shift()); ) await step(n, () => measure(n)); }));
}

if (part !== "재기") {
  const state = () => phone.evaluate(look);
  const main = phone.locator("#step-main");
  const settle = () => phone.waitForTimeout(700); // 화면이 막 바뀐 뒤에는 누른 것을 받지 않는다
  const make = async (seed, mood) => { const { id } = (await api("POST", "/api/shortforms", { seed, mood })).body; await ctl.settle(id); return id; };
  let plain;

  await step("막힌 대본", async () => {
    plain = await make("거울은 왜 좌우만 바뀔까", "plain");
    const { research } = await get(plain);
    await ctl.patch(plain, { research: { claims: research.claims.map((c, i) => ({ ...c, color: i ? "red" : "yellow", confirmed: false })) } });
    await go(plain); await phone.waitForTimeout(300); await scroll(phone, 0.5);
    const s = await state();
    say("막힌 대본: 띠의 [대본 승인]이 꺼지고 까닭이 보임", s.off[0] === true && /빨강 사실이 1개 있어요/.test(s.dockText), s.dockText.replace(/\n/g, " / "));
    await phone.locator(".dock").getByRole("button", { name: "확인할 곳으로 가기" }).click(); await phone.waitForTimeout(200);
    const at = await phone.evaluate(() => { const el = document.activeElement, r = el.getBoundingClientRect(); return { todo: el.dataset.todo, seen: r.top > 57 && r.top < document.querySelector(".dock").getBoundingClientRect().top }; });
    say("막힌 대본: [확인할 곳으로 가기]가 그 칸으로", at.todo === "true" && at.seen);
    await ctl.patch(plain, { research: { claims: research.claims.map((c, i) => ({ ...c, color: i ? "green" : "yellow", confirmed: false })) } });
    await go(plain); await phone.waitForTimeout(300);
    await phone.locator("[data-todo]").first().getByRole("checkbox").click(); await phone.waitForTimeout(500);
    const after = await state();
    say("노랑 사실을 직접 확인하면 띠의 버튼이 켜짐", after.off[0] === false && after.dockText === "대본 승인", after.dockText);
  });
  await step("고치는 중 승인", async () => {
    await phone.locator("#scene-2-open").click(); await phone.locator("#scene-2-text").fill("고치던 글이에요"); await phone.waitForTimeout(100);
    await phone.locator("h1").click(); await settle(); await main.click(); await phone.waitForTimeout(200);
    const text = await phone.locator(".dock [role=alertdialog]").innerText();
    say("문장을 고치는 중에 승인을 누르면 먼저 물음", /장면 2의 문장을 고치는 중/.test(text) && (await get(plain)).status === "script_review");
    await phone.locator(".dock").getByRole("button", { name: "닫기" }).click(); await phone.waitForTimeout(150);
    say("[닫기] 뒤 초점이 주 버튼으로", (await phone.evaluate(() => document.activeElement.id)) === "step-main");
    say("고치던 글이 그대로 있음", (await phone.locator("#scene-2-text").inputValue()) === "고치던 글이에요");
  });
  await step("휴대폰 자판", async () => {
    const check = async (field, save) => {
      await phone.locator(field).click(); await phone.setViewportSize({ width: 390, height: 508 }); await phone.waitForTimeout(500);
      await phone.locator(field).evaluate((el) => el.scrollIntoView({ block: "center" })); await phone.waitForTimeout(100);
      const free = await phone.evaluate(([f, s]) => {
        const dock = document.querySelector(".dock").getBoundingClientRect(); const under = (r) => r.bottom > dock.top && r.top < dock.bottom;
        const button = [...document.querySelectorAll("main .btn")].find((b) => b.innerText === s && b.checkVisibility());
        return { field: !under(document.querySelector(f).getBoundingClientRect()), save: Boolean(button) && !under(button.getBoundingClientRect()), away: dock.top > innerHeight || dock.bottom < 0 };
      }, [field, save]);
      await phone.setViewportSize({ width: 390, height: 844 }); await phone.waitForTimeout(100);
      const back = await phone.evaluate(() => Math.round(innerHeight - document.querySelector(".dock").getBoundingClientRect().bottom));
      return { ...free, back };
    };
    let r = await check("#scene-2-text", "저장");
    say("자판(높이를 336px 줄여 흉내): 문장 칸과 [저장]이 가리지 않음", r.field && r.save && r.away);
    say("자판을 내리면 띠가 다시 화면 아래에", r.back === 0, `${r.back}px`);
    // [저장]이 띠가 돌아올 자리에 있어도 누른 것이 사라지지 않는다
    await phone.locator("#scene-2-text").click(); await phone.setViewportSize({ width: 390, height: 508 }); await phone.waitForTimeout(500);
    const save = phone.locator("#scene-row-2").getByRole("button", { name: "저장", exact: true });
    await save.evaluate((el) => scrollBy(0, el.getBoundingClientRect().bottom - innerHeight + 8)); await phone.waitForTimeout(100);
    const box = await save.boundingBox(); await phone.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2); await phone.waitForTimeout(900);
    say("띠가 돌아올 자리에 있는 [저장]도 눌림", (await get(plain)).scenes[1].text === "고치던 글이에요");
    await phone.setViewportSize({ width: 390, height: 844 });
    const fold = phone.locator("summary", { hasText: "대본 다시 쓰기" });
    say("다시 쓰기는 접혀 있음", !(await phone.locator("#wish").isVisible()));
    await fold.click(); await phone.locator("#wish").fill("투명한 병 이야기");
    r = await check("#wish", "대본만 다시 쓰기"); say("자판: 꼭 넣을 이야기 칸이 가리지 않음", r.field);
    await fold.click(); await phone.waitForTimeout(100);
    const kept = await fold.innerText(); await fold.click();
    say("접어도 적던 글이 남고 남아 있다고 보임", /적던 글이 남아 있어요/.test(kept) && (await phone.locator("#wish").inputValue()) === "투명한 병 이야기", kept.replace(/\n/g, " "));
  });
  await step("거절", async () => {
    await phone.route("**/approve-script", (route) => route.fulfill({ status: 500, json: { detail: "서버가 답하지 못했어요" } }));
    await go(plain); await settle(); await scroll(phone, 1); await main.click(); await phone.waitForTimeout(400);
    const seen = await phone.evaluate(() => { const r = document.getElementById("step-alert")?.getBoundingClientRect(); return Boolean(r && r.top > 0 && r.bottom < innerHeight); });
    say("맨 아래에서 눌렀는데 거절되면 까닭이 있는 곳으로 데려감", seen); await phone.unrouteAll();
  });

  await step("빈 장면·목소리", async () => {
    const id = ids["doll-novoice"]; await go(id); await settle();
    let s = await state();
    say("목소리를 안 정함: 버튼이 꺼지고 까닭과 길", s.off[0] && /목소리를 아직 안 정했어요/.test(s.dockText) && s.blue.length === 1, s.dockText.replace(/\n/g, " / "));
    await phone.locator(".dock").getByRole("button", { name: "목소리 칸으로 가기" }).click();
    await phone.getByRole("radio", { name: "목소리 없이" }).click(); await phone.waitForTimeout(100); s = await state();
    say("[목소리 없이]를 고르면 바로 켜짐", s.off[0] === false && s.dockText === "영상 만들기");
    await phone.getByRole("radio", { name: "뮤즈 목소리" }).click(); await phone.getByRole("button", { name: "뮤즈에게 맡기기", exact: true }).click(); await phone.waitForTimeout(600); s = await state();
    const card = await phone.locator("section[aria-labelledby=todo-heading]").innerText();
    say("뮤즈를 기다리는 중: 띠가 없고 할 일을 시키지 않음", !s.dock && s.blue.length === 0 && /지금은 기다리면 돼요/.test(card) && !/지금 할 일|맡기거나/.test(card), card.split("\n")[0]);
    await act(id, "narration/cancel");
    const sf = await get(id); await ctl.patch(id, {}); void sf;
    await go(ids["doll-visual"]); await settle(); await phone.getByRole("radio", { name: "목소리 없이" }).click(); await phone.waitForTimeout(100); s = await state();
    say("들어 있는 목소리: 꺼지고 까닭", s.off[0] && /먼저 빼 주세요/.test(s.dockText));
  });
  await step("그림 빠진 사진 편", async () => {
    const id = ids["photo-visual"]; await act(id, "scenes/3/remove"); await go(id); await settle(); await scroll(phone, 1);
    let s = await state(); say("그림이 빠짐: 장면 번호와 가는 길", s.off[0] && /장면 3에 그림이 없어요/.test(s.dockText), s.dockText.replace(/\n/g, " / "));
    await phone.locator(".dock").getByRole("button", { name: "장면 3으로 가기" }).click(); await phone.waitForTimeout(200);
    say("그 장면으로 감", (await phone.evaluate(() => document.activeElement.id)) === "visual-row-3");
    await act(id, "scenes/3/redraw"); await go(id); await phone.waitForTimeout(400); s = await state();
    say("앱이 그리는 중: 띠도 할 일 칸도 없음", !s.dock && s.blue.length === 0 && !(await phone.locator("#todo-heading").count()), (await get(id)).status);
    await ctl.settle(id);
  });
  await step("확인 창", async () => {
    const id = ids["photo-visual"]; const { scenes } = await get(id);
    await act(id, "back", { to: "script" }); await act(id, "scenes/2/text", { text: `${scenes[1].text} 정말` }); await act(id, "approve-script"); await ctl.settle(id);
    await go(id); await settle(); const sf = await get(id);
    await phone.setViewportSize({ width: 390, height: 520 }); await main.click(); await phone.waitForTimeout(200);
    const box = await phone.locator(".dock [role=alertdialog]").evaluate((el) => { const r = el.getBoundingClientRect(); return { fits: r.top >= 57 && r.bottom <= innerHeight, full: el.scrollHeight <= el.clientHeight + 1 || getComputedStyle(el).overflowY === "auto", wide: el.scrollWidth <= el.clientWidth, text: el.innerText }; });
    say("띠의 확인 창이 잘리지 않음(높이 520px)", box.fits && box.full && box.wide && /문장이 바뀌었어요/.test(box.text), `바뀐 장면 ${sf.voice_changed_scenes}`);
    say("확인 창에서 누르기 전에는 시작하지 않음", (await get(id)).status === "voice_wait"); await phone.setViewportSize({ width: 390, height: 844 });
  });

  await step("돌아가서 고치기", async () => {
    for (const [name, button, status, tab] of [["doll-video", "그림 고치기", "voice_wait", "그림·목소리"], ["doll-high", "대본 고치기", "script_review", "대본"], ["plain-video", "그림 고치기", "voice_wait", "그림·목소리"]]) {
      const id = ids[name]; const before = await get(id); await go(id); await phone.waitForTimeout(300);
      await phone.getByRole("tab", { name: "그림·목소리" }).click(); await phone.waitForTimeout(150);
      let s = await state(); const now = await get(id);
      say(`${name}: 탭만 누르면 보기만(띠 없음, 바뀐 것 없음)`, !s.dock && s.blue.length === 0 && now.updated_at === before.updated_at && now.status === "final_review");
      say(`${name}: 바뀌는 것 표는 접혀 있음`, !(await phone.locator("dl").first().isVisible()));
      await phone.getByRole("tab", { name: "영상" }).click(); await phone.getByRole("button", { name: button, exact: true }).first().click(); await phone.waitForTimeout(600);
      const moved = await get(id); s = await state();
      const editing = await phone.getByRole("button", { name: /다시 짜기|다시 그리기|문장 고치기/ }).first().isEnabled();
      say(`${name}: [${button}] 한 번에 돌아가 고칠 수 있음`, moved.status === status && editing && (await phone.getByRole("tab", { selected: true }).innerText()).startsWith(tab) && s.blue.length === 1, `주 버튼 ${s.blue}`);
      const undo = phone.getByRole("button", { name: "돌아가기 취소", exact: true }); const at = await undo.boundingBox();
      say(`${name}: [돌아가기 취소]가 첫 화면에 보임`, at.y > 0 && at.y < 776, `y ${Math.round(at.y)}`);
      await undo.click(); await phone.waitForTimeout(500); const home = await get(id);
      say(`${name}: 취소하면 영상까지 그대로`, home.status === "final_review" && home.video_seconds === before.video_seconds && home.has_voice === before.has_voice && home.finish?.stage === before.finish?.stage && JSON.stringify(home.scenes) === JSON.stringify(before.scenes));
    }
  });
  await step("그래도 다시 만들기", async () => {
    const id = ids["doll-video"]; await go(id); await phone.getByRole("button", { name: "그림 고치기", exact: true }).first().click(); await phone.waitForTimeout(700);
    const again = phone.getByRole("button", { name: "그래도 다시 만들기", exact: true });
    const hidden = !(await again.isVisible()); await phone.locator("summary", { hasText: "바꾼 것이 없어도" }).click(); await again.click(); await phone.waitForTimeout(150);
    say("[그래도 다시 만들기]는 접힌 칸 안에 있고 먼저 물음", hidden && (await phone.getByRole("alertdialog", { name: "그래도 다시 만들기" }).isVisible()) && (await get(id)).status === "voice_wait");
    await phone.waitForTimeout(300); await main.click(); await phone.waitForTimeout(500); say("띠의 [예전 영상 그대로 쓰기]로 돌아옴", (await get(id)).status === "final_review");
  });
  await step("모두 직접 올린 인형 편", async () => {
    const id = ids["doll-novoice"]; const png = await phone.screenshot();
    for (const { n } of (await get(id)).scenes) {
      const r = await a.phoneContext.request.post(`/api/shortforms/${id}/scenes/${n}/upload`, { multipart: { base_updated_at: (await get(id)).updated_at, file: { name: "a.png", mimeType: "image/png", buffer: png } } });
      if (!r.ok()) throw new Error(`${n}: ${await r.text()}`);
    }
    await go(id); await settle(); const card = await phone.locator("section[aria-labelledby=todo-heading]").innerText();
    say("장면을 모두 직접 올린 편: 저화질 초안을 말하지 않음", (await get(id)).finish === null && !/저화질/.test(card), card.split("\n").slice(0, 3).join(" / "));
  });
  await step("띠가 없는 편", async () => {
    const other = await make("라면 한 봉지", "absurd"); await ctl.owner(other, "friend"); await go(other); await phone.waitForTimeout(300); let s = await state();
    say("다른 사람의 편: 띠 없음", !s.dock && s.blue.length === 0);
    const ended = await make("라면 한 봉지", "absurd"); await act(ended, "cancel"); await go(ended, "script"); await phone.waitForTimeout(300); s = await state();
    say("그만둔 편: 띠 없음", !s.dock && s.blue.length === 0);
  });
  await step("두 번 누르기", async () => {
    // 바꾼 것 없이 대본을 다시 승인하면 곧바로 같은 자리에 [최종 승인]이 나오는 편: 빠르게 두 번 눌러도 최종 승인까지 가지 않는다
    const id = ids["plain-video"]; await act(id, "back", { to: "script" }); await go(id); await settle(); await main.click();
    const next = phone.locator(".dock").getByRole("button", { name: "최종 승인", exact: true }); await next.click(); await phone.waitForTimeout(500);
    const first = !(await phone.locator(".dock [role=alertdialog]").count()) && (await get(id)).status; await phone.waitForTimeout(300); await next.click(); await settle();
    await phone.getByRole("button", { name: "최종 승인하기" }).click(); await phone.waitForTimeout(600);
    say("막 바뀐 자리를 바로 또 눌러도 다음 일이 시작되지 않고, 조금 뒤에는 눌림", first === "final_review" && (await get(id)).status === "approved", `${first} → ${(await get(id)).status}`);
  });
  await step("최종 승인", async () => {
    const id = ids["doll-high"]; await go(id); await settle();
    const ask = phone.locator(".dock [role=alertdialog]"); const yes = ask.getByRole("button", { name: "최종 승인하기", exact: true });
    await main.click(); const box = await yes.boundingBox(); await phone.mouse.click(box.x + box.width / 2, box.y + box.height / 2); await phone.waitForTimeout(500);
    say("[최종 승인]은 먼저 묻고, 상자가 열린 직후의 누름은 받지 않음", (await ask.isVisible()) && (await get(id)).status === "final_review", (await ask.locator("p").innerText()));
    await ask.getByRole("button", { name: "닫기" }).click(); await phone.waitForTimeout(200);
    say("[닫기]를 누르면 승인되지 않음", !(await ask.count()) && (await get(id)).status === "final_review");
    const at = await main.boundingBox(); await settle(); await phone.mouse.dblclick(at.x + at.width / 2, at.y + at.height / 2); await phone.waitForTimeout(500);
    const twice = (await get(id)).status; say("띠를 빠르게 두 번 눌러도 승인되지 않음", twice === "final_review", twice);
    if ((await get(id)).status === "final_review") { if (!(await ask.count())) { await settle(); await main.click(); } await settle(); await yes.click(); }
    await phone.waitForTimeout(600); const s = await state();
    say("[최종 승인]하면 올리기로, 띠 없음", (await get(id)).status === "approved" && !s.dock);
    await phone.getByRole("tab", { name: "대본" }).click(); await phone.waitForTimeout(150);
    say("완성한 편의 대본 탭: 띠 없음, 다시 쓰기는 접힌 칸 안에", !(await state()).dock && (await phone.locator("summary", { hasText: "대본 다시 쓰기" }).count()) === 1);
  });
}
console.log(bad ? `안 됨 ${bad}개` : "모두 됨");
await a.close();
