// #205 전후를 견준다: node look2.mjs <count|others 글번호 모음번호 클립번호 후기번호>
// count: 장면 8개·14개 편의 그림·목소리 화면에서 누를 수 있는 것의 수. others: 공용 색(--muted)이 바뀐 다른 기능 화면.
import { ctl, open } from "./lib.mjs";
const [part, ...ids] = process.argv.slice(2);
const a = await open(`look2-${part}`);
const { phone, shot, go, act, get, api } = a;

if (part === "count") {
  await ctl.set({ worker: "idle", program: "on", image_error: "", render_error: "", doll_error: "", misread: false });
  for (const count of [8, 14]) {
    const { id } = (await api("POST", "/api/shortforms", { seed: `물은 왜 ${count}번 흔들릴까`, mood: "plain" })).body;
    await ctl.settle(id);
    const { scenes } = await get(id);
    await ctl.patch(id, { scenes: Array.from({ length: count }, (_, i) => ({ ...scenes[i % scenes.length], n: i + 1, visual: { ...scenes[i % scenes.length].visual, kind: "gen_image", prompt: `Scene ${i + 1}` } })) });
    console.log(count, JSON.stringify(await act(id, "approve-script")).slice(0, 120), JSON.stringify(await ctl.settle(id)));
    await go(id);
    const { phone: seen } = await shot(`l0${count === 8 ? 1 : 2}-scenes-${count}`);
    const small = seen.buttons.filter((b) => /small/.test(b.cls));
    console.log(`장면 ${count}개: 누를 것 ${seen.buttons.length}개, 화면 길이 ${seen.height}, 작은 버튼 높이 ${[...new Set(small.map((b) => b.h))].join("/")}`);
    if (count === 8 && (await phone.getByRole("button", { name: "장면 2 더보기" }).count())) {
      await phone.getByRole("button", { name: "장면 2 더보기" }).click();
      await shot("l03-more-open", { pc: false });
    }
  }
}
if (part === "others") {
  const [post, collection, clip, review] = ids;
  for (const [name, url] of [["post", `/posts/${post}`], ["cards", `/collections/${collection}`], ["clip", `/clips/${clip}`], ["trials", "/trials"], ["review", `/reviews/${review}`]]) {
    await phone.goto(url); await phone.waitForLoadState("networkidle").catch(() => {}); await phone.waitForTimeout(400);
    await shot(`o-${name}`, { pc: false });
    // 흐린 글자(--muted)의 대비
    console.log("  대비", JSON.stringify(await phone.evaluate(() => {
      const lum = (c) => { const v = c.map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; }); return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
      const parse = (s) => s.match(/[\d.]+/g).map(Number);
      const low = {}; let all = 0;
      for (const el of document.querySelectorAll("main *")) {
        if (!el.checkVisibility() || el.closest(":disabled") || ![...el.childNodes].some((n) => n.nodeType === 3 && n.data.trim())) continue;
        const color = parse(getComputedStyle(el).color); let bg = [255, 255, 255];
        for (let p = el; p; p = p.parentElement) { const b = parse(getComputedStyle(p).backgroundColor); if (b.length < 4 || b[3] > 0.99) { bg = b; break; } }
        const [x, y] = [lum(color), lum(bg)].sort((m, n) => n - m); const ratio = (x + 0.05) / (y + 0.05); all += 1;
        if (ratio < 4.5) low[`${getComputedStyle(el).color} on ${bg.slice(0, 3)}`] = `${ratio.toFixed(1)} "${el.textContent.trim().slice(0, 16)}"`;
      }
      return { 글: all, "4.5 아래": low };
    })));
  }
}
await a.close();
