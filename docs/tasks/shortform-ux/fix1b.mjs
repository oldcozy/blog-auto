// #198 검토에서 나온 네 가지: 출처 주소가 다른 사실에 붙지 않기, 다른 칸을 열 때 초점, 다른 곳에서 바뀐 값에 적던 글, 후보로 시작했을 때 남는 주제.
// 한 줄에 하나씩 "됨/안 됨"을 찍는다.
import { ctl, open } from "./lib.mjs";
const a = await open();
const { phone, phoneContext, shot, click, go, get, act, api } = a;
const say = (what, ok, more = "") => console.log(`${ok ? "됨" : "안 됨"} | ${what}${more ? ` | ${more}` : ""}`);
const step = async (name, fn) => { try { await fn(); } catch (e) { say(name, false, String(e.message).split("\n")[0]); } };
const wait = (ms = 250) => phone.waitForTimeout(ms);
const focused = () => phone.evaluate(() => { const e = document.activeElement; return `${e.tagName}#${e.id}`; });
const kept = (part) => phone.evaluate((p) => Object.keys(localStorage).filter((k) => k.startsWith("blog-auto:draft:") && k.includes(p)).length, part);
await phoneContext.grantPermissions(["clipboard-read", "clipboard-write"]);
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "", misread: false });
const { id } = (await api("POST", "/api/shortforms", { seed: "비누는 왜 미끄러울까", mood: "plain" })).body;
await ctl.settle(id);
const first = await get(id);
const URLBOX = "확인한 출처 주소";
const claim = (text) => ({ id: "c1", kind: "other", text, color: "yellow", used: true, evidence: [], source_ids: [], reasons: ["출처 하나"] });
const issue = (text) => ({ id: "p1", key: `1|model|${text}`, scene: 1, kind: "model", text, color: "yellow", message: text, scene_text: first.scenes[0].text, confirmed: false });
const facts = (one, two) => ctl.patch(id, { research: { claims: [claim(one)], script_issues: [issue(two)] } });

await step("1 출처 주소", async () => {
  await facts("비누는 지방으로 만든다", "말이 너무 세다"); await go(id, "script"); await wait(500);
  const boxes = phone.getByLabel(URLBOX);
  const n = await boxes.count();
  for (let i = 0; i < n; i++) await boxes.nth(i).fill(`https://example.com/${i}`);
  await wait(); await phone.reload(); await wait(700);
  say("1 새로 고쳐도 적던 주소가 남는다(사실·확인할 곳)", n === 2 && (await boxes.nth(0).inputValue()) !== "" && (await boxes.nth(1).inputValue()) !== "", `칸 ${n}`);
  await facts("비누는 1882년에 나왔다", "출처와 다르다"); await phone.reload(); await wait(700);
  const now = [await boxes.nth(0).inputValue(), await boxes.nth(1).inputValue()];
  say("1 같은 번호의 다른 사실에는 붙지 않는다", now.every((v) => v === ""), JSON.stringify(now)); await shot("g01-new-facts", { pc: false });
  await facts("비누는 지방으로 만든다", "말이 너무 세다"); await phone.reload(); await wait(700);
  const before = await kept(":url:");
  for (let i = 0; i < 2; i++) { await phone.getByLabel(/^직접 확인함/).nth(i).click(); await wait(700); }
  const after = await get(id);
  say("1 체크를 저장하면 그 주소가 들어가고 보관 글을 지운다", before >= 2 && (await kept(":url:")) === 0 && after.research.claims[0].confirmed_url.startsWith("https://example.com/") && after.research.script_issues[0].confirmed, `보관 ${before} → ${await kept(":url:")}`);
});
await step("2 초점", async () => {
  await go(id, "script"); await wait(500);
  await phone.locator("#scene-5-open").click(); await wait(150); await phone.locator("#scene-5-text").fill("다섯째 장면을 고치는 중이에요."); await wait(100);
  await phone.locator("#scene-2-open").click(); await wait(200);
  say("2 아래를 고치다 위를 열면 위 글 칸에", (await focused()) === "TEXTAREA#scene-2-text", await focused());
  say("2 아래 장면에 적던 글이 있다고 알린다", (await phone.locator("#scene-row-5").innerText()).includes("적던 글이 남아 있어요")); await shot("g02-switch-scene", { pc: false });
  await phone.locator("#scene-5-open").click(); await wait(200);
  say("2 위에서 아래로도", (await focused()) === "TEXTAREA#scene-5-text", await focused());
  await phone.locator("#scene-row-5").getByRole("button", { name: /^(그만두기|닫기)$/ }).click(); await wait(200);
  say("2 그냥 닫으면 연 버튼으로", (await focused()) === "BUTTON#scene-5-open", await focused());
});
await step("3 다른 기기에서 바뀐 제목", async () => {
  await go(id, "script"); await wait(400); await click("제목 고치기"); await phone.getByLabel("제목", { exact: true }).fill("내가 적던 제목"); await wait();
  const done = await act(id, "title", { title: "다른 기기에서 고친 제목" }); if (done.refused) throw new Error(done.why);
  await phone.getByRole("button", { name: "저장", exact: true }).first().click(); await wait(600);
  say("3 거절된 뒤에도 적던 글이 칸에 있다", (await phone.locator("#shortform-title").inputValue()) === "내가 적던 제목");
  await phone.reload(); await wait(700);
  say("3 닫힌 칸에서도 알린다", (await phone.locator("main").innerText()).includes("넣지 않은 글이 있어요"));
  await click("제목 고치기"); await wait();
  const form = phone.locator("form").filter({ has: phone.locator("#shortform-title") });
  say("3 칸에는 새 값, 적던 글은 따로", (await phone.locator("#shortform-title").inputValue()) === "다른 기기에서 고친 제목" && (await form.innerText()).includes("내가 적던 제목")); await shot("g03-dropped-title", { pc: false });
  await click("적던 글 복사"); await wait();
  say("3 적던 글 복사", (await phone.evaluate(() => navigator.clipboard.readText())) === "내가 적던 제목");
  await click("적던 글 지우기"); await wait(); say("3 지우면 사라진다", (await kept("title")) === 0);
  await phone.getByLabel("제목", { exact: true }).fill("새로  저장한 제목"); await phone.getByRole("button", { name: "저장", exact: true }).first().click(); await wait(700);
  say("3 내가 저장한 것은 바뀐 글로 알리지 않는다", (await kept("title")) === 0 && !(await phone.locator("main").innerText()).includes("넣지 않은 글"));
});
await step("3 다른 기기에서 바뀐 장면", async () => {
  await go(id, "script"); await wait(400); await phone.locator("#scene-3-open").click(); await phone.locator("#scene-3-text").fill("내가 적던 셋째 문장이에요."); await wait();
  const done = await act(id, "scenes/3/text", { text: "다른 기기에서 고친 문장이에요." }); if (done.refused) throw new Error(done.why);
  await phone.reload(); await wait(700);
  const text = await phone.locator("main").innerText();
  say("3 바뀐 장면에 적던 글도 보여 준다", text.includes("“내가 적던 셋째 문장이에요.”") && text.includes("다른 기기에서 고친 문장이에요.")); await shot("g04-stray-scene");
  await click("적던 글 지우기"); await wait(); say("3 장면 글도 지울 수 있다", (await kept(":scene:")) === 0);
  await phone.locator("#scene-3-open").click(); await phone.locator("#scene-3-text").fill("내가 / 새로 저장한 문장이에요."); await phone.locator("#scene-row-3").getByRole("button", { name: "저장", exact: true }).click(); await wait(800);
  say("3 내가 저장한 문장은 알리지 않는다", (await kept(":scene:")) === 0 && !(await phone.locator("main").innerText()).includes("적던 글 지우기"));
});
await step("4 후보로 시작", async () => {
  const made = (await api("POST", "/api/shortforms", { seed: "", suggest: true, interests: ["생활"], mood: "plain" })).body; await ctl.settle(made.id, "topic_wait");
  await go(made.id); await wait(500);
  await phone.locator("section[aria-labelledby=topic-heading] textarea").fill("직접 적던 주제"); await wait();
  const before = await kept(`:${made.id}:topic`);
  await phone.locator("ul[aria-label='주제 후보'] button").first().click(); await click("이 후보로 시작"); await wait(800);
  say("4 후보로 시작하면 적던 주제를 지운다", before === 1 && (await kept(`:${made.id}:topic`)) === 0 && (await get(made.id)).status !== "topic_wait", `보관 ${before} → ${await kept(`:${made.id}:topic`)}`);
});
await a.close();
