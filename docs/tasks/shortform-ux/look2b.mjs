// #205에서 고친 것을 눌러 본다: node look2b.mjs (states_doll·states_more look 뒤에). 한 줄에 하나씩 됨/안 됨.
import { ctl, open } from "./lib.mjs";
const a = await open("look2b");
const { phone, shot, go, act, get, api } = a;
const say = (what, ok, more = "") => console.log(`${ok ? "됨" : "안 됨"} | ${what}${more ? ` | ${more}` : ""}`);
const step = async (name, fn) => { try { await fn(); } catch (e) { say(name, false, String(e.message).split("\n")[0]); } };
const wait = (ms = 300) => phone.waitForTimeout(ms);
const count = async (text) => (await phone.locator("main").innerText()).split(text).length - 1;
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "", misread: false });
const make = async (seed, mood = "plain") => { const { id } = (await api("POST", "/api/shortforms", { seed, mood })).body; await ctl.settle(id); return id; };

await step("빈 목록의 파란 버튼 하나", async () => {
  await phone.route("**/api/shortforms?*", (route) => route.fulfill({ json: [] })); await phone.route("**/api/shortforms", (route) => route.fulfill({ json: [] }));
  await phone.goto("/shortform"); await wait(600); const row = await shot("n01-empty-list", { pc: false }); await phone.unrouteAll();
  say("빈 목록의 파란 버튼 하나", row.phone.primary.length === 1, row.phone.primary.join(", "));
});
await step("26 번호를 누르면 그 장면으로", async () => {
  const id = await make("거울은 왜 좌우만 바뀔까"); await ctl.set({ image_error: "그림을 만들지 못했어요. [다시 그리기]로 다시 해 주세요." });
  const { scenes } = await get(id); await ctl.patch(id, { scenes: scenes.map((s) => ({ ...s, visual: { ...s.visual, kind: "gen_image", prompt: `Scene ${s.n}` } })) });
  await act(id, "approve-script"); await ctl.settle(id); await ctl.set({ image_error: "" }); await go(id); await wait();
  await phone.locator("section[aria-labelledby=render-heading]").getByRole("button", { name: "장면 6로 가기" }).click(); await wait(600);
  const at = await phone.evaluate(() => [document.activeElement.id, Math.round(document.activeElement.getBoundingClientRect().top)]);
  say("26 번호를 누르면 그 장면으로", at[0] === "visual-row-6" && at[1] >= 60 && at[1] < 700, at.join(" 위에서 "));
  await phone.getByRole("button", { name: "장면 6 더보기" }).click(); await wait(100);
  const row = phone.locator("#visual-row-6"); const names = await row.getByRole("button").allInnerTexts();
  say("12 더보기를 펴면 접힌 버튼이 다 있다", ["그림 올리기", "영상 조각 올리기", "글자 카드"].every((n) => names.includes(n)), names.join(", "));
});
await step("프로그램 꺼짐은 한 번", async () => {
  const id = await make("단추", "absurd"); await ctl.set({ program: "off" }); await act(id, "approve-script"); await ctl.step("worker"); await go(id); await wait();
  say("프로그램이 꺼졌다는 말은 한 번", (await count("프로그램이 꺼져")) === 1, String(await count("프로그램이 꺼져"))); await shot("n02-program-off", { pc: false });
  await ctl.set({ program: "on" }); await ctl.settle(id); await act(id, "render", { voice_mode: "none" }); await go(id, "video"); await wait();
  say("만드는 중에는 '아직 없어요' 칸이 없다", (await count("아직 없어요")) === 0); await shot("n03-making", { pc: false }); await ctl.settle(id);
});
await a.close();
