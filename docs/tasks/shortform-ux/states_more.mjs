// 나머지 상태: node states_more.mjs <voice|look|paste>
import { ctl, open } from "./lib.mjs";
const part = process.argv[2];
const a = await open(`states_more-${part}`);
const { phone, pc, shot, click, go, get, act, tab, api } = a;
const step = async (name, fn) => { try { await fn(); } catch (e) { console.log(`✗ ${name}: ${String(e.message).split("\n")[0]}`); await phone.screenshot({ path: `${process.env.AUDIT_DIR}/shots/ERR-${name}.png`, fullPage: true }).catch(() => {}); } };
const make = async (seed, mood = "plain") => { const { id } = (await api("POST", "/api/shortforms", { seed, mood })).body; await ctl.settle(id); return id; };
const wait = (ms = 500) => phone.waitForTimeout(ms);
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "", misread: false });
const rows = (await api("GET", "/api/shortforms")).body;

if (part === "voice") {
  const { token } = (await api("POST", "/api/muse/token")).body;
  const id = rows.find((r) => r.status === "voice_wait")?.id;
  await step("outdated-make", async () => {
    await go(id); await phone.getByRole("radio", { name: /뮤즈 목소리|뮤즈에게 맡기기/ }).click(); await click("영상 만들기"); await wait(700);
    await shot("v01-outdated-pressed", { pc: false });
    console.log("눌러 본 뒤", (await get(id)).status, JSON.stringify(await phone.locator(".notice").allInnerTexts()));
  });
  await step("remove-voice", async () => {
    if ((await get(id)).status !== "voice_wait") { await ctl.settle(id); await act(id, "back", { to: "voice" }); }
    await go(id); await click("목소리 빼기"); await wait(200); await shot("v02-remove-voice", { pc: false });
    const ok = phone.locator("[role=alertdialog] button").first(); if (await ok.count()) await ok.click(); await wait();
    await phone.getByRole("radio", { name: /목소리 없이/ }).click(); await click("영상 만들기"); await wait(600);
    console.log(JSON.stringify(await ctl.settle(id))); await go(id); await shot("v03-silent-video", { pc: false });
  });
  await step("voice-over", async () => {
    await click("뮤즈에게 목소리 입히기"); await wait(700); await shot("v04-voice-over-waiting");
    console.log(JSON.stringify(await ctl.muse(token, false))); await go(id); await shot("v05-voice-over-making", { pc: false });
    await phone.getByRole("button", { name: /^그림(·목소리 고치러 가기| 고치기)$/ }).first().click(); await wait(300); await shot("v06-back-while-voice-over", { pc: false });
  });
  await step("sound", async () => {
    await go(id); await phone.getByRole("radio", { name: "없음" }).click(); await wait(200); await shot("v07-sound-changed", { pc: false });
    const box = phone.locator("section[aria-labelledby=motion-heading] button").first(); await box.click(); await wait(200); await shot("v08-motion-picked", { pc: false });
  });
}
if (part === "look") {
  const id = await make("비누는 왜 미끄러울까");
  await step("gen-failed", async () => {
    const sf = await get(id);
    await ctl.patch(id, { scenes: sf.scenes.map((s) => ({ ...s, visual: { ...s.visual, kind: s.n % 2 ? "gen_image" : s.visual.kind, prompt: `Scene ${s.n}` } })) });
    await ctl.set({ image_error: "Codex 로그인이 풀려 AI 그림을 만들 수 없어요. 관리자가 블로그 화면의 [Codex 다시 로그인]으로 다시 로그인한 뒤 [다시 그리기]를 눌러 주세요. 또는 그림을 직접 올리거나 글자 카드로 바꿔 주세요." });
    console.log(JSON.stringify(await act(id, "approve-script")).slice(0, 80)); console.log(JSON.stringify(await ctl.settle(id)));
    await ctl.set({ image_error: "" }); await go(id); await shot("k01-gen-failed");
    await phone.getByRole("radio", { name: /목소리 없이/ }).click(); await wait(200);
    console.log("영상 만들기 꺼짐?", await phone.getByRole("button", { name: "영상 만들기", exact: true }).isDisabled(), JSON.stringify(await act(id, "render", { voice_mode: "none" })).slice(0, 200));
  });
  await step("lists", async () => {
    await phone.goto("/shortform"); await wait(); await phone.locator('[aria-label$=" 메뉴"]').first().click(); await wait(200); await shot("k02-list-menu", { pc: false });
  });
  await step("contrast", async () => {
    const check = () => {
      const lum = (c) => { const v = c.map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; }); return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
      const parse = (s) => { const m = s.match(/[\d.]+/g).map(Number); return m.length < 4 ? [...m, 1] : m; };
      const found = {};
      for (const el of document.querySelectorAll("main *")) {
        if (!el.checkVisibility() || el.disabled || el.closest(":disabled") || ![...el.childNodes].some((n) => n.nodeType === 3 && n.data.trim())) continue;
        const color = parse(getComputedStyle(el).color); let bg = [255, 255, 255, 1];
        for (let p = el; p; p = p.parentElement) { const b = parse(getComputedStyle(p).backgroundColor); if (b[3] > 0.99) { bg = b; break; } }
        let alpha = 1; for (let p = el; p; p = p.parentElement) alpha *= Number(getComputedStyle(p).opacity);
        const fg = color.slice(0, 3).map((c, i) => c * alpha + bg[i] * (1 - alpha));
        const [x, y] = [lum(fg), lum(bg)].sort((p, q) => q - p); const ratio = (x + 0.05) / (y + 0.05);
        if (ratio < 4.5) { const key = `${ratio.toFixed(2)} ${getComputedStyle(el).fontSize} ${el.className || el.tagName}`; found[key] = [(found[key]?.[0] ?? 0) + 1, el.innerText.slice(0, 24)]; }
      }
      return found;
    };
    for (const row of [rows.find((r) => r.status === "approved")?.id, id]) { await go(row); console.log("대비 4.5 미만", row, JSON.stringify(await phone.evaluate(check))); }
  });
  await step("focus", async () => {
    await go(id); const seen = [];
    for (let i = 0; i < 40; i += 1) {
      await phone.keyboard.press("Tab");
      seen.push(await phone.evaluate(() => { const e = document.activeElement; const s = getComputedStyle(e); return `${(e.innerText || e.getAttribute("aria-label") || e.id || e.tagName).trim().slice(0, 14)}${s.outlineStyle === "none" && !s.boxShadow.includes("rgb") ? "(초점 안 보임)" : ""}`; }));
    }
    console.log("초점 차례", seen.join(" > "));
    await a.press("글자 카드"); await wait(150);
    console.log("칸을 연 뒤 초점", await phone.evaluate(() => document.activeElement.tagName + " " + document.activeElement.innerText.slice(0, 20)));
  });
  await step("deeplink", async () => {
    const done = rows.find((r) => r.status === "approved")?.id; await go(done);
    console.log("올리기 탭 자리", JSON.stringify(await phone.evaluate(() => { const t = document.querySelector("[role=tab][aria-selected=true]"); const b = t.getBoundingClientRect(); const l = t.parentElement; return { tab: t.innerText, left: Math.round(b.left), right: Math.round(b.right), width: innerWidth, scroll: l.scrollLeft, max: l.scrollWidth - l.clientWidth }; })));
  });
}
if (part === "paste") {
  const script = ["아침 7시, 라면 한 봉지를 뜯었습니다.", "그래서 물을 끓였습니다.", "물이 넘쳐서 강이 됐습니다.", "저는 배를 탔습니다."].join("\n").repeat(4);
  await step("paste", async () => {
    await phone.goto("/shortform/new"); await phone.getByRole("radio", { name: "병맛" }).click();
    await phone.getByLabel("주제 한 줄").fill(script); await wait(200); await shot("t01-paste-script");
    console.log("붙여 넣은 글자", script.length, "남은 글자", (await phone.getByLabel("주제 한 줄").inputValue()).length);
  });
  const row = rows.find((r) => r.status === "final_review" && r.mood === "absurd");
  const id = row?.id;
  await step("self-fix", async () => {
    const sf = await get(id); console.log("편", id, sf.status);
    await ctl.patch(id, { options: { final_review: { checked: true, opening: { still: false, stay: true, why: "해가 안대를 쓴 게 궁금해요" }, items: [{ n: 3, at: 8, why: "말로는 골목 끝에 둔다는데 화면에는 방 안이 보여요", kind: "opposite", by: "scene", fix: "" }] } } });
    await go(id); await shot("t02-final-check");
    const buttons = (await phone.evaluate(() => [...document.querySelectorAll("main .btn.primary")].map((b) => b.getBoundingClientRect().top / innerHeight)));
    console.log("주 버튼까지 화면 수", buttons);
  });
  await step("uploads", async () => {
    for (const r of rows.filter((x) => x.status === "voice_wait")) { await go(r.id); console.log("파일 칸", r.id, r.mood, await phone.locator("input[type=file]").count(), "여러 개", await phone.locator("input[type=file][multiple]").count()); }
    const fresh = await make("선인장", "absurd"); await go(fresh); console.log("대본 확인의 파일 칸", await phone.locator("input[type=file]").count(), "장면 더하기 버튼", await phone.getByRole("button", { name: /장면.*(더|추가)/ }).count());
    await click("대본 승인"); await wait(900); const now = await get(fresh);
    console.log("승인 직후", now.status, now.status_label, now.queue_ahead, "| 알림", JSON.stringify(await phone.locator(".notice").allInnerTexts()));
  });
}
await a.close();
