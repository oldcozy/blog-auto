// 목소리(뮤즈) 상태와 그림 실패.
import { ctl, open } from "./lib.mjs";
const a = await open();
const { phone, shot, click, go, get, act, tab, api } = a;
const step = async (name, fn) => { try { await fn(); } catch (e) { console.log(`✗ ${name}: ${String(e.message).split("\n")[0]}`); await phone.screenshot({ path: `${process.env.AUDIT_DIR}/shots/ERR-${name}.png`, fullPage: true }).catch(() => {}); } };
const make = async (seed) => { const { id } = (await api("POST", "/api/shortforms", { seed, mood: "plain" })).body; await ctl.settle(id); return id; };
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "", misread: false });
const { token } = (await api("POST", "/api/muse/token")).body;
// 앞 실험이 맡겨 둔 것은 거둔다
for (const row of (await api("GET", "/api/shortforms")).body) await act(row.id, "narration/cancel");
const id = await make("우산은 왜 까만색이 많을까");
const state = async () => { const n = (await get(id)).narration; return `${n?.state} ${n?.label} | ${n?.note ?? ""} | ${n?.entrust_note ?? ""}`; };
await step("approve-check", async () => {
  await go(id); await shot("m01-script-with-muse", { pc: false });
  await ctl.set({ image_error: "Codex가 그림 파일을 남기지 않았어요. [다시 그리기]로 다시 해 주세요." });
  await click("대본 승인"); await phone.waitForTimeout(600); await ctl.settle(id);
  await go(id); await shot("m02-images-failed");
  await ctl.set({ image_error: "Codex 로그인이 풀려 AI 그림을 만들 수 없어요. 관리자가 블로그 화면의 [Codex 다시 로그인]으로 다시 로그인한 뒤 [다시 그리기]를 눌러 주세요." });
  await ctl.set({ image_error: "" });
});
await step("entrust", async () => {
  await go(id); await phone.locator("details button", { hasText: "뮤즈에게 맡기기" }).first().click(); await phone.waitForTimeout(600);
  await shot("m03-waiting"); console.log(await state());
  await phone.getByRole("button", { name: "뮤즈 요청 취소" }).click(); await phone.waitForTimeout(150); await shot("m04-cancel-confirm", { pc: false });
  await ctl.muse(token, false); await go(id); await shot("m05-making", { pc: false }); console.log(await state());
  await ctl.set({ misread: true });
  console.log(JSON.stringify(await ctl.muse(token))); await go(id); await shot("m06-checking", { pc: false });
  await ctl.step("narration"); await go(id); await shot("m07-retrying", { pc: false }); console.log(await state());
  for (let i = 0; i < 2; i += 1) { console.log(JSON.stringify(await ctl.muse(token)).slice(0, 160)); await ctl.step("narration"); }
  await go(id); await shot("m08-needs-human"); console.log(await state());
});
await step("good", async () => {
  await ctl.set({ misread: false });
  const sent = await act(id, "narration", { voice: "", note: "" }); console.log("again", sent.refused ?? "ok", sent.why ?? "");
  console.log(JSON.stringify(await ctl.muse(token)).slice(0, 160)); await ctl.step("narration");
  await go(id); await shot("m09-accepted"); console.log(await state());
  const sf = await get(id); console.log("can_render", sf.can_render, "missing", JSON.stringify(sf.missing_scenes ?? sf.missing));
});
await step("fill", async () => {
  await go(id); const all = phone.getByRole("button", { name: /AI 그림 (전체|모두)/ }).first(); console.log("전체 버튼", await all.innerText()); await all.click(); await phone.waitForTimeout(300); await shot("m10-all-confirm", { pc: false });
  const ok = phone.locator("[role=alertdialog] button").first(); if (await ok.count()) await ok.click(); await phone.waitForTimeout(600); console.log(JSON.stringify(await ctl.settle(id)));
  await go(id); await shot("m11-ready");
  await phone.getByRole("button", { name: "다시 그리기", exact: true }).first().click(); await phone.waitForTimeout(200); await shot("m12-redraw-confirm", { pc: false });
  await go(id); await phone.getByRole("button", { name: "글자 카드", exact: true }).first().click(); await phone.waitForTimeout(200); await shot("m13-card-open", { pc: false });
  await go(id); await ctl.set({ render_error: "영상 합치기가 멈췄어요. 다시 시도해 주세요." }); await click("영상 만들기"); await phone.waitForTimeout(500); console.log(JSON.stringify(await ctl.settle(id)));
  await go(id); await shot("m14-render-failed", { pc: false }); await ctl.set({ render_error: "" });
  await click("영상 만들기"); await phone.waitForTimeout(500); console.log(JSON.stringify(await ctl.settle(id))); await go(id); await shot("m15-video-with-voice");
});
await step("text-change", async () => {
  await tab(/대본/); await phone.waitForTimeout(200); await click("여기로 돌아가서 고치기"); await phone.waitForTimeout(500); await shot("m16-back-script");
  await phone.getByRole("button", { name: "문장 고치기" }).nth(3).click(); await phone.locator("li textarea").first().fill("생각보다 오래됐고 아주 길어요."); await shot("m17-edit", { pc: false });
  await phone.locator("li").getByRole("button", { name: "저장", exact: true }).first().click(); await phone.waitForTimeout(600); await shot("m18-edited", { pc: false });
  await click("대본 승인"); await phone.waitForTimeout(600); console.log(JSON.stringify(await ctl.settle(id))); await go(id); await shot("m19-voice-outdated"); console.log(await state());
});
await step("muse-video", async () => {
  await phone.getByRole("radio", { name: /목소리 없이/ }).click(); await phone.waitForTimeout(150); await shot("m20-none-with-voice", { pc: false });
  await click("영상 만들기"); await phone.waitForTimeout(500); console.log(JSON.stringify(await ctl.settle(id)));
  await go(id); await shot("m21-video-silent", { pc: false });
  await click("뮤즈에게 목소리 입히기"); await phone.waitForTimeout(600); await shot("m22-voice-over-waiting", { pc: false });
  await phone.locator("input[type=checkbox]").first().uncheck(); await phone.waitForTimeout(200); await shot("m23-sound-changed", { pc: false });
});
await a.close();
