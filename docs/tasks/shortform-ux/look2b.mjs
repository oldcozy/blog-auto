// #205에서 고친 것을 눌러 본다: node look2b.mjs (states_doll·states_more look 뒤에). 한 줄에 하나씩 됨/안 됨.
import { ctl, open } from "./lib.mjs";
const a = await open("look2b", { scale: 2 });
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
// ---------- PR #206 검토에서 나온 것
const kept = async (what, open, box, typed, saved) => { // 닫아도 남고, [적던 글 지우기]로 저장된 글로 돌아간다
  await open(); await box().fill(typed); await phone.getByRole("button", { name: "닫기", exact: true }).first().click(); await wait(150);
  const told = await phone.getByText("적던 글이 남아 있어요").first().isVisible(); await open(); const back = await box().inputValue();
  await phone.getByRole("button", { name: "적던 글 지우기" }).first().click(); await wait(150);
  const at = await box().evaluate((el) => el === document.activeElement);
  say(`${what}: 닫아도 적던 글이 남는다`, told && back === typed, back);
  say(`${what}: [적던 글 지우기]로 처음 글`, (await box().inputValue()) === saved && at && (await phone.getByRole("button", { name: "적던 글 지우기" }).count()) === 0, `초점 ${at}`);
  await phone.getByRole("button", { name: "닫기", exact: true }).first().click(); await wait(100);
};
await step("닫기: 제목·문장·글자 카드", async () => {
  const id = await make("달력은 왜 일요일부터일까"); await go(id); const sf = await get(id);
  await kept("제목", () => phone.getByRole("button", { name: "제목 고치기" }).click(), () => phone.locator("#shortform-title"), "달력의 첫 칸", sf.title);
  await kept("문장", () => phone.locator("#scene-2-open").click(), () => phone.locator("#scene-2-text"), "다르게 적은 문장이에요.", sf.scenes[1].text);
  await act(id, "approve-script"); await go(id); await wait();
  say("2 차례를 기다리는 동안 채우라고 하지 않는다", (await get(id)).working && (await count("그림이 없어요")) === 0 && (await count("모두 채우면")) === 0, (await get(id)).status); await shot("n04-just-approved", { pc: false });
  await ctl.settle(id); await go(id); await phone.getByRole("button", { name: "장면 2 더보기" }).click();
  const card = (await get(id)).visuals[1].card?.main ?? "";
  await kept("글자 카드", () => phone.locator("#card-open-2").click(), () => phone.locator("#card-main-2"), "1234년", card);
  const small = await phone.evaluate(() => [...new Set([...document.querySelectorAll("main .btn.small")].filter((el) => el.checkVisibility()).map((el) => `${el.getBoundingClientRect().height}/${parseFloat(getComputedStyle(el, "::after").height)}`))]);
  say("5 작은 버튼 보이는 높이/누르는 자리", small.every((one) => one.startsWith("40/") && Number(one.split("/")[1]) >= 44), small.join(" "));
});
await step("인형 편", async () => {
  const id = await make("지우개", "absurd"); await ctl.set({ doll_error: "dog: 그릇과 겹쳐요" }); await act(id, "approve-script"); await ctl.settle(id); await ctl.set({ doll_error: "" }); await go(id); await wait();
  await kept("다시 짜기", () => phone.locator("#visual-row-2").getByRole("button", { name: "이 장면 다시 짜기" }).click(), () => phone.locator("#visual-row-2 input[type=text]"), "강아지를 크게", "");
  await act(id, "scenes/2/remake", { wish: "" }); await go(id); await wait(); const seen = await phone.locator("section[aria-labelledby=visuals-heading] .notice").allInnerTexts();
  say("3 짜는 중인 장면에는 지난 할 일이 없다", !(await phone.locator("#visual-row-2").innerText()).includes("바꾼 뒤"));
  say("3 다른 장면을 짜는 중에도 못 그린 까닭", (await get(id)).working && seen.some((t) => t.includes("그리지 못했어요") && t.includes("지금 하는 일이 끝나면") && !/장면 1, 2,/.test(t)), seen.join(" / ")); await shot("n05-failed-while-making", { pc: false });
  await ctl.settle(id); await act(id, "cancel"); await go(id, "visual"); await wait(); const after = await phone.locator("section[aria-labelledby=visuals-heading] .notice").allInnerTexts();
  say("2 그만둔 편에는 할 일을 말하지 않는다", (await get(id)).status === "cancelled" && after.length > 0 && !after.join().includes("다시") && (await count("모두 채우면")) === 0, after.join(" / "));
});
await step("4·6 안내", async () => {
  const id = await make("커피는 왜 쓸까"); const { scenes } = await get(id);
  await ctl.patch(id, { scenes: scenes.map((s) => ({ ...s, visual: { ...s.visual, kind: "gen_image", prompt: `Scene ${s.n}` } })) }); await phone.route("**/usage*", async (route) => { const res = await route.fetch(); await route.fulfill({ response: res, json: { ...(await res.json()), image_off: "AI 그림을 쓸 수 없어요" } }); });
  await go(id, "visual"); await wait(500); const text = await phone.locator("main").innerText();
  say("4 AI 그림을 못 쓰면 복사 버튼이 있는 곳을 말한다", text.includes("장면마다 글을 복사해") && !text.includes("더보기에서 글을") && (await phone.getByRole("button", { name: "영상 AI에 넣을 글 복사" }).first().isVisible())); await phone.unrouteAll();
  await ctl.set({ image_error: "그림을 만들지 못했어요. [다시 그리기]로 다시 해 주세요." }); await act(id, "approve-script"); await ctl.settle(id); await ctl.set({ image_error: "" }); await go(id); await wait();
  say("6 빈 장면 안내는 한 번", (await count("모두 채우면")) === 1, String(await count("모두 채우면"))); await shot("n06-empty-once", { pc: false });
});
await a.close();
