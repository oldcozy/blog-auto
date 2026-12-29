// 표에 적기 전에 다시 확인: 안내가 말한 버튼이 그 화면에 있는지, 칸이 상자를 넘는지. node verify.mjs (뮤즈 열쇠가 있는 서버에서)
import { ctl, open } from "./lib.mjs";
const a = await open(); const { phone, go, get, act, tab, api, shot } = a;
const text = async (re) => ((await phone.locator("main").innerText()).match(re) ?? ["(없음)"])[0];
const step = async (name, fn) => { try { await fn(); } catch (e) { console.log(`✗ ${name}: ${String(e.message).split("\n")[0]}`); } };
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "", misread: false });
const rows = (await api("GET", "/api/shortforms")).body;
await step("share", async () => {
  const done = rows.find((r) => r.status === "approved"); await go(done.id);
  console.log("목소리 있는 완성 편", (await get(done.id)).has_voice, "|", await text(/목소리 없이 만든 영상이면.*/));
});
await step("entrust-in-video", async () => {
  const { id } = (await api("POST", "/api/shortforms", { seed: "안경은 왜 김이 서릴까", mood: "plain" })).body; await ctl.settle(id);
  await act(id, "approve-script"); await ctl.settle(id); await act(id, "render", { voice_mode: "none" }); console.log(await ctl.settle(id));
  await go(id); if ((await get(id)).status === "voice_wait") { await phone.getByRole("radio", { name: /목소리 없이/ }).click(); await phone.getByRole("button", { name: "영상 만들기", exact: true }).click(); await phone.waitForTimeout(500); console.log(await ctl.settle(id)); }
  await go(id); await tab(/그림/); await phone.waitForTimeout(300);
  console.log("영상 확인에서 본 그림 탭:", await text(/.*돌아가 고치기.*/), "| 그 이름의 버튼", await phone.getByRole("button", { name: "그림·목소리로 돌아가 고치기" }).count(), "| [여기로 돌아가서 고치기]", await phone.getByRole("button", { name: "여기로 돌아가서 고치기" }).count());
  await shot("x01-visual-from-video", { pc: false });
  console.log("맡기기 거절:", JSON.stringify(await act(id, "narration", { voice: "", note: "" })));
  console.log("다시 짜기 거절:", JSON.stringify(await act(id, "scenes/2/remake", { wish: "" })));
});
await step("card-overflow", async () => {
  const w = rows.find((r) => r.status === "final_review" && r.mood !== "absurd") ?? rows[0];
  await act(w.id, "back", { to: "voice" }); await go(w.id);
  await phone.getByRole("button", { name: "글자 카드", exact: true }).first().click(); await phone.waitForTimeout(200);
  console.log("글자 카드 칸", JSON.stringify(await phone.evaluate(() => { const i = document.querySelector("[id^=card-main-]").getBoundingClientRect(); const b = document.querySelector("[id^=card-main-]").closest(".confirm").getBoundingClientRect(); return { 칸오른쪽: i.right, 상자오른쪽: b.right, 화면: innerWidth, 높이: i.height }; })));
});
await step("menu", async () => { await phone.goto("/shortform"); await phone.locator("summary.iconSummary").first().click(); await phone.waitForTimeout(200); await shot("x02-list-menu", { pc: false });
  console.log("메뉴", JSON.stringify(await phone.evaluate(() => { const s = document.querySelector("summary.iconSummary").getBoundingClientRect(); return [s.width, s.height]; }))); });
await a.close();
