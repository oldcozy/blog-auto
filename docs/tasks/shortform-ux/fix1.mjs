// #198에서 고친 것을 눌러 본다: 잘림 알림, 적던 글 보관(새로 고침·저장·다른 계정), 초점, 고른 탭 자리, 승인 한 줄, 목소리 빼기.
// 한 줄에 하나씩 "됨/안 됨"을 찍는다. 고치기 전 화면에서도 돌릴 수 있다(안 됨이 나온다).
import { ctl, open } from "./lib.mjs";
const a = await open();
const { phone, phoneContext, shot, click, go, get, act, tab, api } = a;
const say = (what, ok, more = "") => console.log(`${ok ? "됨" : "안 됨"} | ${what}${more ? ` | ${more}` : ""}`);
const step = async (name, fn) => { try { await fn(); } catch (e) { say(name, false, String(e.message).split("\n")[0]); } };
const wait = (ms = 250) => phone.waitForTimeout(ms);
const make = async (seed, mood = "plain") => { const { id } = (await api("POST", "/api/shortforms", { seed, mood })).body; await ctl.settle(id); return id; };
await phoneContext.grantPermissions(["clipboard-read", "clipboard-write"]);
const paste = async (box, text) => { await phone.evaluate((value) => navigator.clipboard.writeText(value), text); await box.focus(); await phone.keyboard.press("Control+V"); };
const focused = () => phone.evaluate(() => { const e = document.activeElement; return `${e.tagName}#${e.id}`; });
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "", misread: false });

await step("2 주제 칸에 256자 붙여 넣기", async () => {
  await phone.goto("/shortform/new");
  await paste(phone.getByLabel("주제 한 줄"), "가나다라마바사아".repeat(32)); await wait();
  const seen = await phone.locator("[role=alert]").allInnerTexts();
  say("2 주제가 잘리면 알린다", seen.some((t) => t.includes("56자가 잘렸어요")), seen.join(" / ")); await shot("f01-topic-cut");
});
await step("11 새 주제가 새로 고침 뒤에", async () => {
  await phone.goto("/shortform/new"); await phone.getByLabel("주제 한 줄").fill("라면 봉지는 왜 은색일까"); await wait();
  await phone.reload(); await wait(600);
  say("11 새 숏폼 주제가 새로 고침 뒤에도 남는다", (await phone.getByLabel("주제 한 줄").inputValue()) === "라면 봉지는 왜 은색일까");
});
const doll = await make("치약 뚜껑", "absurd");
await step("1 인형 편 승인 한 줄", async () => {
  await go(doll); const line = await phone.locator("#approve-line").innerText({ timeout: 2000 }); say("1 처음 승인할 때 무엇을 만드는지", line.includes("만들기 시작해요"), line);
});
await step("10 프로그램 꺼짐", async () => {
  await ctl.set({ program: "off" }); await go(doll); await wait();
  const card = await phone.locator("section[aria-labelledby=approve-script-heading]").innerText(); say("10 승인 칸에서 프로그램이 꺼졌다고 알린다", card.includes("꺼져 있어요")); await shot("f02-approve-program-off");
  await click("대본 승인"); await wait(600); await phone.goto("/shortform"); await wait(600);
  const row = await phone.locator(".post-row").first().innerText(); say("10 목록에서도 알린다(AI 그림이라 하지 않는다)", row.includes("꺼져 있어") && !row.includes("AI 그림"), row.split("\n")[1]); await shot("f03-list-program-off");
  await ctl.set({ program: "on" });
});
await ctl.settle(doll);
await step("11 고치던 문장", async () => {
  await go(doll, "script"); await click("여기로 돌아가서 고치기"); await wait(600);
  await phone.getByRole("button", { name: "문장 고치기" }).nth(1).click(); await wait(100);
  say("37 문장 고치기를 열면 글 칸으로", (await focused()).startsWith("TEXTAREA"), await focused());
  await phone.locator("li textarea").first().fill("뚜껑이 먼저 사과했어요."); await wait(); await phone.reload(); await wait(700);
  await phone.getByRole("button", { name: "문장 고치기" }).nth(1).click(); await wait();
  say("11 고치던 문장이 새로 고침 뒤에도 남는다", (await phone.locator("li textarea").first().inputValue()) === "뚜껑이 먼저 사과했어요."); await shot("f04-draft-restored", { pc: false });
  await phone.locator("li").getByRole("button", { name: "저장", exact: true }).first().click(); await wait(700);
  say("37 저장해 닫으면 문장 고치기 버튼으로", /BUTTON#scene-2-open/.test(await focused()), await focused());
  say("11 저장하면 보관한 글을 지운다", (await phone.evaluate(() => Object.keys(localStorage).filter((k) => k.includes(":scene:")).length)) === 0);
  const line = await phone.locator("#approve-line").innerText(); say("1 고친 뒤에는 그 장면만", line.startsWith("장면 2의 인형 장면을 새로"), line); await shot("f05-approve-after-edit");
});
await step("11 다른 계정", async () => {
  await go(doll, "script"); await phone.getByLabel("꼭 넣을 이야기(선택)").fill("비밀 이야기"); await wait();
  const keys = await phone.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith("blog-auto:draft:")));
  const { password } = JSON.parse((await import("node:fs")).readFileSync(`${process.env.AUDIT_DIR}/login.json`, "utf8"));
  await phoneContext.request.post("/api/login", { data: { username: process.env.AUDIT_OTHER ?? "friend", password } });
  await ctl.owner(doll, process.env.AUDIT_OTHER ?? "friend"); await go(doll, "script"); await wait(600);
  say("11 다른 계정에게는 보이지 않는다", keys.length > 0 && (await phone.getByLabel("꼭 넣을 이야기(선택)").inputValue()) === "", keys.map((k) => k.replace(/:\d+:/, ":N:")).join(" "));
  await phoneContext.request.post("/api/login", { data: { username: "tester", password } }); await ctl.owner(doll, "tester"); await go(doll, "script"); await wait(600);
  say("11 원래 계정으로 돌아오면 남아 있다", (await phone.getByLabel("꼭 넣을 이야기(선택)").inputValue()) === "비밀 이야기");
});
await step("8·9·37 그림·목소리", async () => {
  const id = await make("연필은 왜 육각형일까");
  await act(id, "approve-script"); await ctl.settle(id); await go(id);
  await phone.getByRole("button", { name: "글자 카드", exact: true }).first().click(); await wait(150);
  say("37 글자 카드를 열면 첫 칸으로", (await focused()).startsWith("INPUT#card-main"), await focused());
  const box = await phone.locator("input[id^=card-main]").first().boundingBox(); say("9 글자 카드 칸이 화면 안에", box.x + box.width <= 390 && box.height >= 40, `오른쪽 끝 ${Math.round(box.x + box.width)}, 높이 ${Math.round(box.height)}`); await shot("f06-card-form", { pc: false });
  await phone.locator("li .confirm").getByRole("button", { name: "그만두기" }).first().click(); await wait(150);
  say("37 닫으면 글자 카드 버튼으로", /BUTTON#card-open/.test(await focused()), await focused());
  await go(id, "share"); await wait(200);
  const at = await phone.getByRole("tab", { name: "올리기" }).boundingBox(); say("17 고른 탭이 화면 안에", at.x >= 0 && at.x + at.width <= 390, `왼쪽 ${Math.round(at.x)} 오른쪽 ${Math.round(at.x + at.width)}`); await shot("f07-share-tab", { pc: false });
});
await a.close();
