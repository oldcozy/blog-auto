// 목록·새로 만들기·주제·대본 단계의 드문 상태.
import { ctl, open } from "./lib.mjs";
const a = await open();
const { phone, shot, click, go, get, act, tab, api } = a;
const make = async (seed, mood = "plain") => (await api("POST", "/api/shortforms", { seed, mood })).body.id;
const step = async (name, fn) => { try { await fn(); } catch (e) { console.log(`✗ ${name}: ${String(e.message).split("\n")[0]}`); await phone.screenshot({ path: `${process.env.AUDIT_DIR}/shots/ERR-${name}.png`, fullPage: true }).catch(() => {}); } };
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "" });
let id;
await step("topics", async () => {
  await phone.goto("/shortform/new");
  await phone.locator("summary").first().click();
  await phone.waitForTimeout(200); await shot("s01-new-candidates-open", { pc: false });
  await phone.getByRole("button", { name: /후보 5개/ }).last().click();
  await phone.waitForTimeout(900); await shot("s02-topic-queued", { pc: false });
  const row = (await api("GET", "/api/shortforms")).body.find((s) => s.status === "topic_queued");
  console.log("topic row", row?.id, phone.url());
  await ctl.settle(row.id);
  await phone.waitForTimeout(4500); await shot("s03-new-candidates-ready", { pc: false });
  await go(row.id); await shot("s04-topic-wait");
  await phone.locator("ul[aria-label='주제 후보'] button").first().click(); await shot("s05-topic-picked", { pc: false });
});
id = await make("라면 한 봉지");
const second = await make("우산은 왜 까만색이 많을까");
await step("queue", async () => {
  await go(second); await shot("s06-queue-ahead", { pc: false });
  await phone.goto("/shortform"); await phone.waitForTimeout(500); await shot("s07-list-many");
  await ctl.set({ worker: "off" });
  await go(id); await shot("s08-worker-off", { pc: false });
  await ctl.set({ worker: "idle" });
});
await ctl.settle(id);
const base = await get(id);
await step("blocked", async () => {
  const claims = base.research.claims.map((c, i) => ({ ...c, color: i ? "red" : "yellow", confirmed: false, reasons: ["출처 두 곳의 숫자가 서로 달라요"] }));
  await ctl.patch(id, { research: { claims } });
  await go(id); await shot("s10-blocked");
  console.log("blockers", (await get(id)).script_blockers);
  await ctl.patch(id, { research: { claims: base.research.claims } });
});
await step("edit", async () => {
  await go(id);
  await phone.getByRole("button", { name: "문장 고치기" }).nth(2).click(); await phone.waitForTimeout(200); await shot("s11-edit-open", { pc: false });
  await phone.getByLabel("꼭 넣을 이야기(선택)").fill("봉지 안쪽 은박 이야기를 꼭 넣어 줘");
  await phone.reload(); await phone.getByRole("tablist").waitFor(); await phone.waitForTimeout(300);
  console.log("새로 고침 뒤 꼭 넣을 이야기:", JSON.stringify(await phone.getByLabel("꼭 넣을 이야기(선택)").inputValue()));
  await phone.getByRole("button", { name: "이 장면 빼기" }).first().click(); await phone.waitForTimeout(200); await shot("s12-cut-confirm", { pc: false });
  await phone.locator("[role=alertdialog] button").first().click(); await phone.waitForTimeout(700); await shot("s13-cut-done", { pc: false });
});
await step("rewrite", async () => {
  await click("대본만 다시 쓰기"); await phone.waitForTimeout(200); await shot("s14-rewrite-confirm", { pc: false });
  await phone.locator("[role=alertdialog] button").first().click(); await phone.waitForTimeout(700); await shot("s15-rewriting");
  await ctl.settle(id); await go(id); await shot("s16-rewritten", { pc: false });
  await click("병맛으로 바꿔 쓰기"); await phone.waitForTimeout(200); await shot("s17-switch-confirm", { pc: false });
  await tab("주제"); await phone.waitForTimeout(200); await shot("s18-topic-tab-in-script", { pc: false });
});
await step("conflict", async () => {
  await go(id);
  await act(id, "title", { title: "다른 창에서 고친 제목" });
  await click("대본 승인"); await phone.waitForTimeout(600); await shot("s19-conflict", { pc: false });
});
await step("failed", async () => {
  await ctl.patch(id, { status: "topic_wait", scenes: [], error: "조사를 못 했어요. 시간이 너무 오래 걸렸어요. 다시 시도해 주세요." });
  await go(id); await shot("s20-research-failed");
});
await step("others", async () => {
  await ctl.settle(second); await ctl.owner(second, "friend");
  await go(second); await shot("s21-others", { pc: false });
  await ctl.owner(second, "tester");
  await go(second); await click("숏폼 그만두기"); await phone.waitForTimeout(150); await shot("s22-cancel-confirm", { pc: false });
  await phone.locator("[role=alertdialog] button").first().click(); await phone.waitForTimeout(700); await shot("s23-cancelled");
  await tab(/대본/); await phone.waitForTimeout(200); await shot("s24-cancelled-script", { pc: false });
});
await step("finished-rewrite", async () => {
  const done = (await api("GET", "/api/shortforms")).body.find((s) => s.status === "approved" && s.mood !== "absurd");
  if (!done) return console.log("완성한 편 없음");
  await go(done.id, "script"); await tab(/대본/); await click("다시 조사하고 대본 쓰기"); await phone.waitForTimeout(200); await shot("s25-finished-rewrite-confirm", { pc: false });
  await phone.locator("[role=alertdialog] button").first().click(); await phone.waitForTimeout(700); await shot("s26-finished-rewriting");
  await ctl.settle(done.id); await go(done.id); await shot("s27-finished-rewritten", { pc: false });
});
await a.close();
