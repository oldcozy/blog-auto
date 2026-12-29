// 분위기 × 그림 느낌 조합 하나를 끝까지: node flow_combo.mjs <plain|absurd> <photo|cute3d|doll> <none|muse>
import { ctl, open } from "./lib.mjs";
const [mood, look, voice = "none"] = process.argv.slice(2);
const LOOK = { photo: /사진 느낌/, cute3d: /3D 그림 느낌/, doll: /움직이는 인형/ }[look];
const a = await open(`${mood}-${look}`);
const { phone, shot, click, go, get, tab } = a;
const p = `${mood}-${look}`;
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "" });
let token = "";
if (voice === "muse") token = (await a.api("POST", "/api/muse/token")).body.token;
await phone.goto("/shortform/new");
await phone.getByLabel("주제 한 줄").fill(mood === "absurd" ? "알람 시계" : "엘리베이터 닫힘 버튼은 정말 작동할까");
if (mood === "absurd") await phone.getByRole("radio", { name: "병맛" }).click();
await click("시작");
await phone.waitForURL(/shortform\/\d+/);
const id = a.id();
console.log(p, "id", id, JSON.stringify(await ctl.settle(id)));
await go(id); await shot(`${p}-1-script`);
await phone.getByRole("radio", { name: LOOK }).click();
await phone.waitForTimeout(500); await shot(`${p}-2-look`, { pc: false });
await click("대본 승인");
await phone.waitForTimeout(700); await shot(`${p}-3-assets`);
await ctl.step("worker"); await ctl.step("motion");
await go(id); await shot(`${p}-4-assets-working`, { pc: false });
console.log(JSON.stringify(await ctl.settle(id)));
await go(id); await shot(`${p}-5-visual`);
if (voice === "muse") {
  await phone.locator("details button", { hasText: "뮤즈에게 맡기기" }).first().click();
  await phone.waitForTimeout(600); await shot(`${p}-5b-muse-waiting`);
  console.log("feed", JSON.stringify(await ctl.muse(token, false)));
  await go(id); await shot(`${p}-5c-muse-making`, { pc: false });
  console.log("upload", JSON.stringify(await ctl.muse(token, true)));
  await go(id); await shot(`${p}-5d-muse-checking`, { pc: false });
  await ctl.step("narration");
  await go(id); await shot(`${p}-5e-muse-done`);
} else {
  await phone.getByRole("radio", { name: /목소리 없이/ }).click();
}
await phone.waitForTimeout(200);
await click("영상 만들기");
await phone.waitForTimeout(700);
await ctl.settle(id, "render_queued"); await ctl.step("worker"); await ctl.step("motion"); await ctl.step("program");
await go(id); await shot(`${p}-6-render`);
console.log(JSON.stringify(await ctl.settle(id)));
await go(id); await shot(`${p}-7-video`);
if ((await get(id)).finish?.can_confirm) {
  await click("고화질로 만들기");
  await phone.waitForTimeout(700); await shot(`${p}-8-high-making`);
  console.log(JSON.stringify(await ctl.settle(id)));
  await go(id); await shot(`${p}-9-high`);
}
await click("최종 승인");
await phone.waitForTimeout(900); await shot(`${p}-10-share`);
await a.close();
