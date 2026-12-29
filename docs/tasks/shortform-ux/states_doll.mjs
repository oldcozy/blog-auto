// 인형 편: 프로그램 꺼짐·메모리·앞에 다른 편, 실패, 고치기, 돌아가기·취소, AI 완성본 결과.
import { ctl, open } from "./lib.mjs";
const a = await open();
const { phone, shot, click, go, get, act, tab, api } = a;
const step = async (name, fn) => { try { await fn(); } catch (e) { console.log(`✗ ${name}: ${String(e.message).split("\n")[0]}`); await phone.screenshot({ path: `${process.env.AUDIT_DIR}/shots/ERR-${name}.png`, fullPage: true }).catch(() => {}); } };
const make = async (seed) => {
  const { id } = (await api("POST", "/api/shortforms", { seed, mood: "absurd" })).body;
  await ctl.settle(id); return id;
};
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "" });
const id = await make("라면 한 봉지");
await step("program-off", async () => {
  await ctl.set({ program: "off" });
  await go(id); await shot("d01-script-program-off", { pc: false });
  console.log(JSON.stringify(await act(id, "approve-script")).slice(0, 120));
  await ctl.step("worker"); await ctl.step("motion"); await ctl.step("motion");
  await go(id); await shot("d02-assets-program-off");
  await ctl.set({ program: "memory" }); await go(id); await shot("d03-assets-memory", { pc: false });
  await ctl.set({ program: "on" });
});
await ctl.settle(id);
await step("visual", async () => {
  await go(id);
  await click("이 장면 다시 짜기"); await phone.waitForTimeout(150); await shot("d04-remake-scene-open", { pc: false });
  await go(id); await click("인형 장면 전체 다시 짜기"); await phone.waitForTimeout(150); await shot("d05-remake-all-open", { pc: false });
  await go(id); await phone.getByRole("radio", { name: /3D 그림 느낌/ }).click(); await phone.waitForTimeout(500); await shot("d06-look-stale", { pc: false });
  await phone.getByRole("radio", { name: /움직이는 인형/ }).click(); await phone.waitForTimeout(400);
  await ctl.set({ doll_error: "장면을 그리다 멈췄어요" });
  await act(id, "scenes/2/remake", { wish: "" }).then((r) => console.log("remake", r.refused ?? r.status, r.why ?? ""));
  await ctl.settle(id); await ctl.set({ doll_error: "" });
  await go(id); await shot("d07-scene-failed");
  console.log("missing", JSON.stringify((await get(id)).visuals.filter((v) => !v.asset_id).map((v) => [v.n, v.error ?? v.note])));
});
const other = await make("선풍기");
await step("turn", async () => {
  await act(other, "approve-script");
  for (let i = 0; i < 4; i += 1) { await ctl.step("worker"); await ctl.step("motion"); }
  await phone.goto("/shortform"); await phone.waitForTimeout(400); await shot("d08-list-doll", { pc: false });
  await go(other); await shot("d09-other-working", { pc: false });
});
await ctl.settle(other);
const video = async (n) => { console.log("video", JSON.stringify(await act(n, "render", { voice_mode: "none" })).slice(0, 160)); };
const done = (await api("GET", "/api/shortforms")).body.find((s) => s.status === "approved");
await step("to-video", async () => {
  await go(other); await phone.getByRole("radio", { name: /목소리 없이/ }).click(); await click("영상 만들기"); await phone.waitForTimeout(500);
  await ctl.settle(other, "render_queued"); await ctl.set({ program: "off" }); await ctl.step("worker"); await ctl.step("motion");
  await go(other); await shot("d10-render-program-off");
  await ctl.set({ program: "on" }); console.log(JSON.stringify(await ctl.settle(other)));
});
await step("final-check", async () => {
  const sf = await get(other);
  await ctl.patch(other, { options: { final_review: { checked: true, opening: { still: true, stay: false, why: "" }, items: [{ n: 3, at: 8, why: "말로는 골목 끝에 둔다는데 화면에는 방 안이 보여요", kind: "opposite", by: "scene", fix: "" }, { n: 6, at: 17, why: "해가 안 보여요", kind: "other", by: "scene", fix: "" }] } } });
  await go(other); await shot("d11-final-check");
  await click("이 장면 다시 짜기"); await phone.waitForTimeout(150); await shot("d12-final-remake-open", { pc: false });
});
await step("back", async () => {
  await go(other); await phone.getByRole("button", { name: /^그림(·목소리 고치러 가기| 고치기)$/ }).first().click(); await phone.waitForTimeout(400); await shot("d13-back-visual-before", { pc: false });
  await click("여기로 돌아가서 고치기"); await phone.waitForTimeout(600); await shot("d14-back-visual-after");
  await act(other, "scenes/2/remake", { wish: "" }); await ctl.settle(other);
  await go(other); await shot("d15-back-changed", { pc: false });
  await tab("영상"); await phone.waitForTimeout(200); await shot("d16-back-old-video", { pc: false });
  await phone.getByRole("button", { name: "돌아가기 취소" }).first().click(); await phone.waitForTimeout(200); await shot("d17-undo-confirm", { pc: false });
  await phone.locator("[role=alertdialog] button").first().click(); await phone.waitForTimeout(700); await shot("d18-undo-done", { pc: false });
});
await step("back-script", async () => {
  await go(other); await phone.getByRole("button", { name: /^대본 고치(러 가)?기$/ }).first().click(); await phone.waitForTimeout(300); await shot("d19-back-script", { pc: false });
  await go(other); await tab(/주제/); await phone.waitForTimeout(200); await shot("d20-back-topic", { pc: false });
});
await step("high-fail", async () => {
  await go(other); await click("고화질로 만들기"); await phone.waitForTimeout(400);
  await ctl.set({ doll_error: "장면을 그리다 멈췄어요" }); await ctl.settle(other); await ctl.set({ doll_error: "" });
  await go(other); await shot("d21-high-failed", { pc: false });
});
await step("render-fail", async () => {
  const sf = await get(other); console.log("status", sf.status, sf.error);
  await ctl.patch(other, { options: { self_fix: null } });
});
await a.close();
