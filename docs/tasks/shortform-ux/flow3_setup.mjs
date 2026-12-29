// #208 점검에 쓸 편 만들기(가짜 데이터): 단계마다 멈춘 편을 만들고 번호를 $AUDIT_DIR/flow3.json에 적는다.
import fs from "node:fs";
import path from "node:path";
import { ctl, DIR, open } from "./lib.mjs";
const a = await open("flow3_setup");
const { api, act, get } = a;
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "", misread: false });
const { token } = (await api("POST", "/api/muse/token")).body;
const ids = {};
const said = async (what, answer) => { const r = await answer; if (r?.refused) console.log("✗", what, r.why); return r; };
/** 분위기·느낌으로 한 편을 stop까지: script → visual → video(인형은 저화질 초안) → high. voice는 뮤즈 목소리를 받는다. */
async function make(name, mood, look, stop, { voice = false } = {}) {
  const { id } = (await api("POST", "/api/shortforms", { seed: mood === "absurd" ? "라면 한 봉지" : "거울은 왜 좌우만 바뀔까", mood })).body;
  ids[name] = id;
  await ctl.settle(id);
  await said("look", act(id, "picture-look", { look }));
  if (stop === "script") return;
  const { scenes, research } = await get(id);
  await ctl.patch(id, { scenes: scenes.map((s) => ({ ...s, visual: { ...s.visual, kind: "gen_image", prompt: `Scene ${s.n}` } })), research: { claims: (research.claims ?? []).map((c) => ({ ...c, color: "green" })), script_issues: [] } });
  await said("approve", act(id, "approve-script"));
  await ctl.settle(id);
  if (voice) {
    await said("narration", act(id, "narration", { voice: "resonant-male", note: "" }));
    await ctl.muse(token, false); await ctl.muse(token, true);
    for (let i = 0; i < 5; i += 1) await ctl.step("narration");
  }
  if (stop === "visual") return;
  await said("render", act(id, "render", { voice_mode: voice ? "upload" : "none" }));
  await ctl.settle(id);
  if (stop === "video") return;
  await said("high", act(id, "high-quality"));
  await ctl.settle(id);
}
for (const [key, mood, look] of [["doll", "absurd", "doll"], ["photo", "absurd", "photo"], ["plain", "plain", "photo"]]) {
  await make(`${key}-script`, mood, look, "script");
  await make(`${key}-visual`, mood, look, "visual", { voice: true });
  await make(`${key}-video`, mood, look, "video", { voice: true });
}
await make("doll-high", "absurd", "doll", "high", { voice: true });
await make("doll-novoice", "absurd", "doll", "visual");
for (const [name, id] of Object.entries(ids)) { const sf = await get(id); console.log(name, id, sf.status, sf.finish?.stage ?? "-", "목소리", sf.has_voice, "빈", sf.missing_pictures.length, "막힘", sf.script_blockers.length); }
fs.writeFileSync(path.join(DIR, "flow3.json"), JSON.stringify(ids));
await a.close();
