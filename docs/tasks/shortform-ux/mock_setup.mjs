// ③ 전후 그림에 쓸 편 만들기(병맛 × 움직이는 인형, 가짜 데이터). 단계마다 한 편씩 멈춰 두고 번호를 $AUDIT_DIR/mock.json에 적는다.
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { ctl, DIR, open } from "./lib.mjs";
const a = await open();
const { api, act, get } = a;
await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "", misread: false });
const { token } = (await api("POST", "/api/muse/token")).body;
const ids = {};
for (const stop of ["script", "visual", "draft", "high"]) {
  const made = await api("POST", "/api/shortforms", { seed: "라면 한 봉지", mood: "absurd" });
  const id = made.body.id;
  ids[stop] = id;
  await ctl.settle(id);
  const said = async (what, answer) => { const r = await answer; if (r?.refused) console.log("✗", stop, what, r.why); };
  await said("look", act(id, "picture-look", { look: "doll" }));
  if (stop === "script") continue;
  await said("approve", act(id, "approve-script"));
  console.log(stop, JSON.stringify(await ctl.settle(id)));
  await said("narration", act(id, "narration", { voice: "resonant-male", note: "" }));
  await ctl.muse(token, false); await ctl.muse(token, true);
  for (let i = 0; i < 5; i += 1) await ctl.step("narration");
  const sf = await get(id);
  console.log(stop, sf.status, sf.has_voice, sf.narration?.reuse);
  if (stop === "visual") continue;
  await said("render", act(id, "render", { voice_mode: "upload" }));
  console.log(stop, JSON.stringify(await ctl.settle(id)));
  if (stop === "draft") continue;
  await said("high", act(id, "high-quality"));
  console.log(stop, JSON.stringify(await ctl.settle(id)));
}
// 직접 올린 편: 승인한 뒤 만들기 전에 그림·목소리로 돌아와 12개를 올린다(13·14번은 비어 있음)
const clip = (n) => {
  const file = path.join(DIR, `mine-${n}.mp4`);
  if (!fs.existsSync(file)) execFileSync("ffmpeg", ["-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", `color=0x${["8a5a44", "44708a", "5f8a44", "8a447c"][n % 4]}:s=1080x1920:r=10`, "-t", "4.4", "-vf", `drawtext=fontfile=/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf:text=내 영상 ${n}:fontsize=150:fontcolor=white:x=(w-tw)/2:y=(h-th)/2`, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", file]);
  return file;
};
const mine = (await api("POST", "/api/shortforms", { seed: "라면 한 봉지", mood: "absurd" })).body.id;
ids.mine = mine;
await ctl.settle(mine); await act(mine, "picture-look", { look: "doll" }); await act(mine, "approve-script"); await act(mine, "back", { to: "voice" });
for (let n = 1; n <= 12; n += 1) {
  const res = await a.phoneContext.request.post(`/api/shortforms/${mine}/scenes/${n}/upload`, { multipart: { base_updated_at: (await get(mine)).updated_at, file: { name: `mine-${n}.mp4`, mimeType: "video/mp4", buffer: fs.readFileSync(clip(n)) } } });
  if (!res.ok()) console.log("✗ 올리기", n, res.status());
}
fs.writeFileSync(path.join(DIR, "mock.json"), JSON.stringify(ids));
console.log(ids);
await a.close();
