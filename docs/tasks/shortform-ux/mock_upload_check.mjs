// (라)의 서버 변경이 어디까지 필요한지: 인형 편에서 장면을 짜지 않고 직접 올린 것만으로 초안까지 가는지 실제 서버에 물어본다.
import fs from "node:fs";
import path from "node:path";
import { ctl, DIR, open } from "./lib.mjs";
const a = await open();
const { api, act, get, phoneContext } = a;
const id = (await api("POST", "/api/shortforms", { seed: "라면 한 봉지", mood: "absurd" })).body.id;
await ctl.settle(id);
await act(id, "picture-look", { look: "doll" });
let r = await act(id, "approve-script"); console.log("승인 뒤", r.status ?? r);
r = await act(id, "back", { to: "voice" }); console.log("만들기 전에 그림·목소리로", r.status ?? r, "빈 장면", r.missing_pictures?.length);
const clip = fs.readdirSync(DIR).find((f) => /^v-.*mp4$/.test(f));
const up = async (n, to = id) => {
  const sf = await get(to);
  const res = await phoneContext.request.post(`/api/shortforms/${to}/scenes/${n}/upload`, { multipart: { base_updated_at: sf.updated_at, file: { name: `clip-${n}.mp4`, mimeType: "video/mp4", buffer: fs.readFileSync(path.join(DIR, clip)) } } });
  return [res.status(), res.ok() ? "" : (await res.text()).slice(0, 200)];
};
const count = (await get(id)).scenes.length;
for (let n = 1; n <= count - 2; n += 1) { const [s, why] = await up(n); if (s !== 200 || n === 1) console.log("올리기", n, s, why); }
let sf = await get(id); console.log("남은 빈 장면", sf.missing_pictures);
r = await act(id, "render", { voice_mode: "none" }); console.log("빈 채로 영상 만들기", r.why ?? r.status);
r = await act(id, "images"); console.log("빈 장면만 짜기", r.why ?? r.status); console.log(await ctl.settle(id));
sf = await get(id); console.log("장면 종류", sf.visuals.map((v) => v.asset_kind).join(","), "빈", sf.missing_pictures);
r = await act(id, "render", { voice_mode: "none" }); console.log("영상 만들기", r.why ?? r.status); console.log(await ctl.settle(id));
sf = await get(id); console.log(sf.status, sf.error, sf.finish?.stage);
// 장면을 하나도 짜지 않고 14개를 모두 올린 편
const all = (await api("POST", "/api/shortforms", { seed: "라면 한 봉지", mood: "absurd" })).body.id;
await ctl.settle(all); await act(all, "picture-look", { look: "doll" }); await act(all, "approve-script"); await act(all, "back", { to: "voice" });
for (let n = 1; n <= count; n += 1) { const [s, why] = await up(n, all); if (s !== 200) console.log("올리기", n, s, why); }
r = await act(all, "render", { voice_mode: "none" }); console.log("모두 올린 편: 영상 만들기", r.why ?? r.status); console.log(await ctl.settle(all));
sf = await get(all); console.log(sf.status, "|", sf.error, "|", sf.finish?.stage, sf.finish?.can_confirm, sf.has_video);
await a.close();
