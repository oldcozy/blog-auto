// ③ 전후 화면 그림(이슈 #196): 진짜 화면을 띄운 뒤 카드를 옮기고 접어 "바뀐 뒤"를 그린다. 앱 코드는 그대로다.
// node mock_setup.mjs 다음에: node mock.mjs [그림 이름 …]  → $AUDIT_DIR/mock/<이름>.png
import fs from "node:fs";
import path from "node:path";
import { DIR, open } from "./lib.mjs";

const OUT = path.join(DIR, "mock");
fs.mkdirSync(OUT, { recursive: true });
const ids = JSON.parse(fs.readFileSync(path.join(DIR, "mock.json"), "utf8"));
const only = process.argv.slice(2);
const a = await open("mock", { scale: 2 });
const { phone, go, act, api, get } = a;

/** 화면 안에서 쓰는 도우미: 카드 찾기, 새 카드, 접기. 모양은 모두 지금 있는 클래스(card, btn, badge, chip, notice, fold, dock)만 쓴다. */
const helpers = () => {
  const main = document.querySelector("main");
  const h = {
    main,
    card: (title) => [...main.querySelectorAll("section.card, details.card")].find((c) => (c.querySelector("h2")?.innerText ?? "").startsWith(title)),
    make: (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; },
    top: (el) => { document.querySelector(".tabs").after(el); return el; },
    btn: (label, kind = "", id = "") => `<button type="button" class="btn ${kind}"${id ? ` id="${id}"` : ""}>${label}</button>`,
    turn: (label) => { const badges = document.querySelectorAll(".status-strip .badge"); badges[0].textContent = `내 차례: ${label}`; badges[1].remove(); },
    fold: (card, label) => { const d = h.make(`<details class="card"><summary><strong>${label}</strong></summary></details>`); card.replaceWith(d); d.append(...card.childNodes); return d; },
    chips: document.querySelector("[role=radiogroup]")?.className ?? "",
  };
  window.h = h;
};
const ready = async () => {
  await phone.evaluate(async () => {
    await Promise.all([...document.querySelectorAll("video")].map((v) => new Promise((done) => {
      v.preload = "auto"; v.addEventListener("seeked", done, { once: true }); setTimeout(done, 1500); v.currentTime = 0.2;
    })));
  });
  // 큰 영상 칸은 불러오는 동그라미가 사라질 때까지
  if (await phone.locator("video[controls]").count()) await phone.waitForTimeout(3200);
  await phone.waitForTimeout(200);
};
const show = async (id, hash) => { await go(id, hash); await phone.waitForTimeout(300); await ready(); await phone.evaluate(helpers); };
const box = (sel) => phone.evaluate((s) => { const el = s.startsWith("=") ? [...document.querySelectorAll("button")].find((b) => b.checkVisibility() && b.innerText.trim() === s.slice(1)) : document.querySelector(s); if (!el) throw new Error(`없음: ${s}`); const r = el.getBoundingClientRect(); return { x: r.left, y: r.top + scrollY, w: r.width, h: r.height }; }, sel);
const height = () => phone.evaluate(() => document.documentElement.scrollHeight);
/** 화면의 y0~y1을 잘라 온다. marks: 주황 테두리로 짚을 것, fold: 첫 화면이 끝나는 줄을 그릴지. */
const cut = async (y0, y1, { marks = [], fold = false } = {}) => {
  y1 = Math.min(y1, await height());
  const at = [];
  for (const m of marks) { const b = await box(m); if (b.y >= y0 && b.y < y1) at.push({ ...b, y: b.y - y0 }); }
  const image = await phone.screenshot({ fullPage: true, clip: { x: 0, y: y0, width: 390, height: y1 - y0 } });
  return { image: image.toString("base64"), h: y1 - y0, marks: at, fold: fold ? 844 - y0 : 0 };
};
const cardBox = (title) => phone.evaluate((t) => { const r = h.card(t).getBoundingClientRect(); return [r.top + scrollY, r.bottom + scrollY]; }, title);
const text = (t) => ({ text: t });
const down = (px) => text(`↓ ${Math.round(px).toLocaleString()}px, 휴대폰 화면 ${(px / 844).toFixed(1)}개만큼 내려가면`);

async function sheet(name, title, line, columns) {
  const col = ({ head, parts }) => `<div class="col"><div class="head">${head}</div>${parts.map((p) => (p.text ? `<div class="say">${p.text}</div>`
    : `<div class="shot" style="height:${p.h}px"><img src="data:image/png;base64,${p.image}">${p.marks.map((m) => `<i style="left:${m.x - 5}px;top:${m.y - 5}px;width:${m.w + 10}px;height:${m.h + 10}px"></i>`).join("")}${p.fold ? `<b style="top:${p.fold}px"><span>여기까지가 휴대폰 첫 화면</span></b>` : ""}</div>`)).join("")}</div>`;
  const page = await a.browser.newPage({ viewport: { width: 860, height: 800 }, deviceScaleFactor: 2 });
  await page.setContent(`<style>*{box-sizing:border-box}body{margin:0;padding:24px 28px;width:860px;background:#d9dde4;font-family:"NanumGothic","Nanum Gothic",sans-serif;color:#1c1e21;word-break:keep-all}
    h1{font-size:23px;margin:0 0 6px}p{font-size:17px;line-height:1.5;margin:0 0 18px}.cols{display:flex;gap:24px;align-items:flex-start}.col{width:390px}
    .head{font-size:18px;font-weight:800;margin-bottom:10px}.shot{position:relative;overflow:hidden;width:390px;background:#fff}.shot img{width:390px;display:block}
    .say{padding:11px 4px;font-size:15px;font-weight:700;color:#8a3d00}
    i{position:absolute;border:3px solid #e8590c;border-radius:14px}b{position:absolute;left:0;right:0;border-top:2px dashed #e8590c}b span{position:absolute;right:0;top:0;background:#e8590c;color:#fff;font-size:12px;padding:2px 8px}</style>
    <h1>${title}</h1><p>${line}</p><div class="cols">${columns.map(col).join("")}</div>`);
  await page.waitForTimeout(150);
  await page.screenshot({ path: path.join(OUT, `${name}.png`), fullPage: true });
  await page.close();
  console.log(name, columns.map((c) => c.parts.map((p) => p.h ?? "말").join("+")).join(" | "));
}

// ---------- (가) 맨 위 "지금 할 일" ----------
/** 지금: 맨 위 조각 + 주 버튼이 있는 아래 조각. */
const nowParts = async (title, button, first = 900) => {
  const [y0, y1] = await cardBox(title);
  const b = await box(`=${button}`);
  const from = Math.max(y0, b.y - 420);
  return [await cut(0, first, { fold: true }), down(b.y - 844), await cut(from, y1, { marks: [`=${button}`] })];
};

const scriptAfter = ({ dock = false } = {}) => phone.evaluate((sticky) => {
  h.turn("대본 확인");
  const old = h.card("대본 승인");
  const check = old.querySelector(".check-row");
  const card = h.top(h.make(`<section class="card"><h2>지금 할 일: 대본 읽고 승인하기</h2>
    <p class="card-sub">아래 대본을 읽고, 고칠 문장이 있으면 먼저 고쳐 주세요. 승인하면 바로 <strong>인형 장면 14개</strong>를 만들기 시작해요. 돈은 들지 않아요.</p>
    <p class="card-sub">그림 느낌: 움직이는 인형 <button type="button" class="link-btn" style="padding:0 0 0 6px">바꾸기</button></p></section>`));
  if (check) { card.append(check); check.querySelector(".hint").textContent = "울림 있는 남자 · 크레딧이 들지 않아요. 약 42초예요."; }
  const row = h.make(`<div class="actions" style="margin-top:12px">${h.btn("대본 승인", "primary grow")}</div>`);
  if (sticky) h.main.append(h.make(`<div class="dock">${h.btn("대본 승인", "primary")}</div>`)); else card.append(row);
  old.remove();
  const rewrite = h.fold(h.card("대본 다시 쓰기"), "대본 다시 쓰기 · 담백하게 바꿔 쓰기");
  rewrite.querySelector("h2").remove();
  h.card("그림 느낌").after(rewrite);
}, dock);

const jobs = {
  "ga-1-script": async () => {
    await show(ids.script);
    const now = await nowParts("대본 승인", "대본 승인");
    await show(ids.script); await scriptAfter();
    const [, end] = await cardBox("그림 느낌");
    await sheet("ga-1-script", "(가) 1. 대본 확인", "대본이 맨 위로 오고, 무엇을 하면 되는지와 누르면 무엇이 시작되는지를 첫 화면에서 알 수 있어요.", [
      { head: "지금", parts: now },
      { head: "바뀐 뒤", parts: [await cut(0, 1160, { marks: ["=대본 승인"], fold: true }), text("↓ 대본 14장면 다음에"), await cut(end - 320, end + 80)] }]);
  },
  "ga-1-choice": async () => {
    const end = () => cardBox("대본").then(([, y]) => y - 780); // 마지막 장면이 보이는 자리
    const frame = async (y) => { await phone.evaluate((top) => scrollTo(0, top), y); await phone.waitForTimeout(150); return { image: (await phone.screenshot()).toString("base64"), h: 844, marks: [], fold: 0 }; };
    await show(ids.script); await scriptAfter();
    const one = [await frame(0), text("↓ 대본을 끝까지 읽은 뒤(버튼은 맨 위에 있어요)"), await frame(await end())];
    await show(ids.script); await scriptAfter({ dock: true });
    const two = [await frame(0), text("↓ 대본을 끝까지 읽은 뒤(버튼이 따라와요)"), await frame(await end())];
    await sheet("ga-1-choice", "(가) 고를 것: 주 버튼을 어디에 둘까요?", "안 1은 맨 위 칸 안에, 안 2는 화면 아래에 늘 붙어 있어요. 네 화면에 똑같이 적용해요. 안 2의 아래 띠는 다른 화면에서 이미 쓰는 모양이에요.", [
      { head: "안 1. 맨 위 칸 안에", parts: one }, { head: "안 2. 화면 아래에 늘(추천)", parts: two }]);
  },
  "ga-2-visual": async () => {
    await show(ids.visual);
    const now = await nowParts("영상 만들기", "영상 만들기");
    const change = (blocked) => phone.evaluate((stop) => {
      h.turn("그림·목소리 확인");
      h.card("영상 만들기").remove();
      h.top(h.make(stop ? `<section class="card"><h2>지금 할 일: 빈 장면 채우기</h2>
        <div class="status-strip" style="margin:0 0 8px"><span class="badge draft">장면 2가 비어 있어요</span><span class="badge approved">✓ 목소리 38.5초</span></div>
        <p class="card-sub">채우면 이 자리에 [영상 만들기]가 나와요.</p><div class="actions" style="margin-top:12px">${h.btn("장면 2로 가기", "primary grow")}</div></section>`
        : `<section class="card"><h2>지금 할 일: 그림을 보고 영상 만들기</h2>
        <div class="status-strip" style="margin:0 0 8px"><span class="badge approved">✓ 인형 장면 14개</span><span class="badge approved">✓ 목소리 38.5초</span></div>
        <p class="card-sub">누르면 저화질 초안을 먼저 만들어요. 초안을 보고 괜찮으면 고화질로 만들어요.</p>
        <div class="actions" style="margin-top:12px">${h.btn("영상 만들기", "primary grow")}</div></section>`));
    }, blocked);
    await show(ids.visual); await change(false);
    const after = [await cut(0, 1130, { marks: ["=영상 만들기"], fold: true })];
    await show(ids.visual); await change(true);
    const [y0, y1] = await cardBox("지금 할 일");
    after.push(text("빈 장면이 있으면 같은 칸이 이렇게 바뀌어요"), await cut(y0, y1));
    await sheet("ga-2-visual", "(가) 2. 그림·목소리", "다 됐는지, 무엇이 모자란지를 맨 위에서 보고 바로 [영상 만들기]를 누를 수 있어요.", [{ head: "지금", parts: now }, { head: "바뀐 뒤", parts: after }]);
  },
  "ga-3-draft": () => videoSheet("ga-3-draft", ids.draft, "(가) 3. 영상 확인(저화질 초안)", "영상을 보고 바로 아래에서 [고화질로 만들기]를 눌러요. 확인 목록과 소리, 장면 목록은 그 밑에 그대로 있어요.", "저화질 초안", "고화질로 만들기",
    DRAFT),
  "ga-4-high": () => videoSheet("ga-4-high", ids.high, "(가) 4. 영상 확인(고화질)", "이 영상이 완성본이라는 것과, 승인하면 어떻게 되는지를 영상 바로 옆에서 알 수 있어요.", "완성 영상", "최종 승인",
    { title: "지금 할 일: 완성본 보고 최종 승인하기", sub: "이 영상이 그대로 올라갈 완성본이에요.", hint: "승인하면 올리기로 넘어가요. 그 뒤에는 그림과 문장을 고칠 수 없어요." }),

  // ---------- (나) 돌아가서 고치기를 한 번에 ----------
  "na-back": async () => {
    await show(ids.draft);
    const [, end] = await cardBox("확인 목록");
    const b = await box("=그림·목소리 고치러 가기");
    const now = [text("① 영상 확인 맨 아래에서 누르고"), await cut(b.y - 60, end, { marks: ["=그림·목소리 고치러 가기"] })];
    await show(ids.draft, "visual");
    const [s0, s1] = await cardBox("지난 단계");
    now.push(text("② 바뀌는 것을 읽고 한 번 더 누르면"), await cut(s0 - 47, s1, { marks: ["=여기로 돌아가서 고치기"] }));
    const rows = await phone.evaluate(() => h.card("지난 단계").querySelector("dl").closest("div").parentElement.outerHTML);
    await show(ids.draft); await videoAfter(DRAFT, "저화질 초안", "고화질로 만들기");
    const c = await box("=그림·목소리 고치기");
    const after = [text("① 영상 바로 아래에서 누르면"), await cut(c.y - 120, c.y + 70, { marks: ["=그림·목소리 고치기"] })];
    const r = await act(ids.draft, "back", { to: "voice" });
    if (r.refused) throw new Error(r.why);
    try {
      await show(ids.draft);
      now.push(text("③ 이제 고칠 수 있어요"), await cut(224, 640));
      await phone.evaluate((table) => {
        h.turn("그림·목소리 고치기");
        [...h.main.querySelectorAll(".notice")].find((n) => n.innerText.includes("예전 영상")).remove();
        h.card("영상 만들기").remove();
        h.top(h.make(`<section class="card"><h2>지금 할 일: 고칠 곳 고치기</h2>
          <p class="card-sub">아직 바꾼 것이 없어요. 예전 영상은 새 영상이 나올 때까지 그대로 있어요.</p>
          <div class="actions" style="margin-top:12px">${h.btn("고치지 않고 예전 영상 쓰기", "grow")}</div>
          <details class="fold" style="margin-top:12px"><summary>무엇을 바꾸면 무엇이 다시 만들어지나요?</summary>${table}${h.btn("바꾼 것 없이 다시 만들기", "small")}</details></section>`));
      }, rows);
      after.push(text("② 바로 고칠 수 있어요"), await cut(60, 1080));
      await phone.evaluate(() => { const card = h.card("지금 할 일"); card.querySelector(".card-sub").textContent = "바꾼 것만 다시 만들어요. 예전 영상은 새 영상이 나올 때까지 그대로 있어요."; card.querySelector("h2").textContent = "지금 할 일: 고친 것 보고 영상 만들기"; card.querySelector(".btn").textContent = "영상 만들기"; card.querySelector(".btn").classList.add("primary"); card.querySelector(".fold").remove(); card.querySelector(".actions").append(h.make(h.btn("고친 것 되돌리기", "grow"))); });
      const [y0, y1] = await cardBox("지금 할 일");
      after.push(text("하나라도 바꾸면 같은 칸이 이렇게 바뀌어요"), await cut(y0, y1));
    } finally { const back = await act(ids.draft, "back/cancel"); if (back.refused) console.log("✗ 돌아가기 취소", back.why); }
    await sheet("na-back", "(나) 돌아가서 고치기", "두 번 누르던 것을 한 번으로 줄이고, 바뀌는 것 설명은 접어 둬서 필요할 때만 봐요.", [{ head: "지금", parts: now }, { head: "바뀐 뒤", parts: after }]);
  },

  // ---------- (다) 써 둔 대본 붙여 넣기 ----------
  "da-paste": async () => {
    const lines = (await get(ids.script)).scenes.map((s) => s.text.replaceAll("==", "").replaceAll(" / ", " ").replace(/\n/g, " "));
    const fresh = async () => { await phone.goto("/shortform/new"); await phone.getByLabel("주제 한 줄").waitFor(); await phone.getByRole("radio", { name: "병맛" }).click(); await phone.waitForTimeout(300); await phone.evaluate(helpers); };
    await fresh();
    await phone.getByLabel("주제 한 줄").focus();
    await phone.keyboard.insertText(lines.join("\n"));
    await phone.evaluate(() => { document.activeElement.scrollTop = 1e6; document.activeElement.blur(); });
    const kept = (await phone.getByLabel("주제 한 줄").inputValue()).length;
    console.log("붙여 넣은 글자", lines.join("\n").length, "남은 글자", kept);
    const now = [await cut(0, 760, { marks: ["#sf-topic"] }), text(`${lines.join("\n").length}자를 붙여 넣으면 ${kept}자에서 잘리고 아무 말이 없어요. 남은 글은 대본이 아니라 주제로 쓰여요.`)];
    await fresh();
    await phone.evaluate((script) => {
      const card = h.card("주제"), field = document.querySelector("#sf-topic"), chips = card.querySelector("[role=radiogroup]").className;
      document.querySelector(".page-lead").textContent = "주제만 적어도 되고, 써 둔 대본을 넣어도 돼요.";
      card.querySelector("h2").textContent = "무엇으로 시작할까요?";
      card.querySelector(".card-sub").remove();
      card.querySelector("h2").after(h.make(`<div class="${chips}" role="radiogroup"><button type="button" class="chip" role="radio" aria-checked="false">주제 한 줄</button><button type="button" class="chip" role="radio" aria-checked="true">써 둔 대본</button></div>`));
      const box = h.make(`<textarea rows="11"></textarea>`);
      box.value = script.join("\n"); field.replaceWith(box);
      box.before(h.make(`<p class="card-sub">한 줄이 장면 하나예요. 6~18줄, 한 줄에 48자까지 넣을 수 있어요.</p>`));
      box.after(h.make(`<div class="status-strip" style="margin:8px 0 0"><span class="badge approved">✓ 장면 ${script.length}개</span><span>약 56초</span></div>`));
      const hint = [...card.querySelectorAll(".hint")].at(-1);
      hint.textContent = "문장은 바꾸지 않아요. 바로 대본 확인으로 가고, 거기서 고치거나 승인해요.";
      card.querySelectorAll(".actions .btn").forEach((b, i) => (i ? b.remove() : (b.textContent = "이 대본으로 시작", b.className = "btn primary grow", b.disabled = false)));
      [...h.main.querySelectorAll("details.card")].forEach((d) => d.remove());
    }, lines);
    const [, bottom] = await cardBox("무엇으로");
    const after = [await cut(0, bottom + 8, { marks: ["=이 대본으로 시작"] })];
    await phone.evaluate(() => { const box = document.querySelector("textarea"); const l = box.value.split("\n"); l[4] = "소리가 작아서 골목 끝에 뒀더니 옆집 아저씨가 매일 아침마다 우리 집 앞으로 와서 문을 두드렸습니다."; box.value = l.join("\n");
      const strip = box.nextElementSibling; strip.innerHTML = `<span class="badge draft">5번째 줄이 ${l[4].length}자예요. 48자까지 넣을 수 있어요</span>`; });
    const strip = await box("textarea + .status-strip");
    after.push(text("줄이 길거나 많으면 바로 알려 줘요(자르지 않아요)"), await cut(strip.y - 60, strip.y + strip.h + 14));
    await show(ids.script); await scriptAfter();
    await phone.evaluate(() => { const card = h.card("대본"); card.querySelector(".card-sub").textContent = "붙여 넣은 문장 그대로예요. 장면 14개, 예상 길이 56초"; card.querySelectorAll("li").forEach((li) => { li.querySelectorAll("p.muted, p.hint, .muted.small").forEach((x) => /^그림:/.test(x.innerText) && x.remove()); li.querySelector("strong")?.parentElement.querySelectorAll("span[title]").forEach((x) => x.remove()); }); card.querySelector("h3")?.parentElement.remove(); card.querySelector(".fold")?.remove(); });
    const [y0] = await cardBox("대본");
    after.push(text("↓ 누르면 바로 대본 확인으로"), await cut(y0, y0 + 330));
    await sheet("da-paste", "(다) 써 둔 대본 붙여 넣기", "확정한 대본을 통째로 넣으면 한 줄이 한 장면이 되고, AI가 다시 쓰지 않아요.", [{ head: "지금", parts: now }, { head: "바뀐 뒤", parts: after }]);
  },

  // ---------- (라) 장면 영상 한꺼번에 올리기 ----------
  "ra-upload": async () => {
    await show(ids.script);
    const [p0, p1] = await cardBox("대본 승인");
    const now = [text("① 승인하면 곧바로 만들기가 시작돼요"), await cut(p0, p1)];
    await show(ids.visual);
    const [v0] = await cardBox("인형 장면");
    now.push(text("② 인형 편에는 올리는 버튼이 없어요"), await cut(v0, v0 + 640), text("사진·3D 편은 장면마다 파일을 하나씩 올려요"));
    await show(ids.script); await scriptAfter();
    await phone.evaluate(() => {
      const card = h.card("지금 할 일"), subs = card.querySelectorAll(".card-sub"), chips = h.card("그림 느낌").querySelector("[role=radiogroup]").className;
      subs[0].innerHTML = "아래 대본을 읽고, 고칠 문장이 있으면 먼저 고쳐 주세요.";
      subs[1].replaceWith(h.make(`<div><p style="margin:0;font-weight:800">장면 영상은 누가 넣을까요?</p><div class="${chips}" role="radiogroup"><button type="button" class="chip" role="radio" aria-checked="false">AI가 만들기</button><button type="button" class="chip" role="radio" aria-checked="true">내가 올리기</button></div>
        <p class="hint" style="margin:0 0 8px">승인해도 AI가 만들기 시작하지 않아요. 다음 화면에서 영상을 올려요.</p></div>`));
    });
    const [q0, q1] = await cardBox("지금 할 일");
    const after = [text("① 승인하기 전에 골라요"), await cut(q0, q1, { marks: ["=내가 올리기"] })];
    const sf = await get(ids.mine);
    await show(ids.mine);
    await phone.evaluate(([id, scenes]) => {
      h.turn("장면 영상 올리기");
      const li = h.card("인형 장면").querySelector("li"), media = li.querySelector("video").className, head = li.querySelector("strong").parentElement.className, line = li.querySelector("p").className;
      const order = [1, 2, 4, 3, 5, 6, 7, 8, 9, 10, 11, 12];
      const row = (s, i) => `<li class="${li.className}">${order[i] ? `<video class="${media}" src="/api/shortforms/${id}/scenes/${order[i]}/file" playsinline></video>` : `<span class="${media}" style="display:grid;place-items:center;border:1px dashed var(--border-strong);font-size:13px;color:var(--muted)">비어 있음</span>`}
        <div style="min-width:0"><div class="${head}"><strong>장면 ${s.n}</strong><span>${order[i] ? `내영상_${String(order[i]).padStart(2, "0")}.mp4` : ""}</span></div><p class="${line}" style="font-size:15px">${s.text.replaceAll("==", "")}</p>
        <div class="actions" style="margin-top:6px">${order[i] ? h.btn("위로", "small") + h.btn("아래로", "small") + h.btn("바꾸기", "small") : h.btn("영상 고르기", "small")}</div></div></li>`;
      const card = h.make(`<section class="card"><h2>지금 할 일: 순서 보고 올리기</h2>
        <p class="card-sub">영상 12개를 고른 차례대로 장면에 넣었어요. 순서가 다르면 [위로] [아래로]로 옮겨 주세요.</p>
        <div class="actions" style="margin-top:12px">${h.btn("영상 12개 올리기", "primary grow")}</div>
        <div class="actions" style="margin:8px 0 12px">${h.btn("영상 다시 고르기", "small")}</div><ol class="${h.card("인형 장면").querySelector("ol").className}">${scenes.map(row).join("")}</ol></section>`);
      [...h.main.querySelectorAll("section.card")].forEach((c) => c.remove());
      h.top(card);
    }, [ids.mine, sf.scenes]);
    await ready();
    const four = await phone.evaluate(() => document.querySelectorAll("section.card li")[4].getBoundingClientRect().top + scrollY);
    const thirteen = await phone.evaluate(() => document.querySelectorAll("section.card li")[12].getBoundingClientRect().top + scrollY);
    after.push(text("② 여러 개를 한 번에 고르고 순서를 고쳐요"), await cut(224, four - 4, { marks: ["=영상 12개 올리기"] }), text("파일이 모자란 장면은 비워 둬요"), await cut(thirteen, thirteen + 154));
    await show(ids.mine);
    await phone.evaluate(() => {
      h.turn("빈 장면 채우기");
      const list = h.card("인형 장면");
      list.querySelector("h2").textContent = "장면";
      list.querySelector(".card-sub").textContent = "올린 영상도 순서를 다시 고칠 수 있어요.";
      list.querySelector(".notice").remove();
      list.querySelector(".actions").innerHTML = h.btn("순서 고치기", "small") + h.btn("영상 더 올리기", "small");
      list.querySelectorAll("li .notice").forEach((n) => n.remove());
      h.top(h.make(`<section class="card"><h2>지금 할 일: 빈 장면 채우기</h2>
        <div class="status-strip" style="margin:0 0 8px"><span class="badge approved">✓ 올린 영상 12개</span><span class="badge draft">장면 13, 14가 비어 있어요</span></div>
        <div class="actions" style="margin-top:12px">${h.btn("빈 장면 2개는 AI가 만들기", "primary grow")}</div>
        <div class="actions" style="margin-top:8px">${h.btn("내가 더 올리기", "grow")}</div></section>`));
      h.card("목소리").remove();
    });
    await ready();
    const [t0] = await cardBox("지금 할 일");
    after.push(text("③ 올린 뒤에도 순서를 고치고, 빈 장면만 AI에게 맡겨요"), await cut(t0, t0 + 610, { marks: ["=순서 고치기"] }));
    await sheet("ra-upload", "(라) 장면 영상 한꺼번에 올리기", "내가 만든 영상을 한 번에 올리고, AI가 먼저 만들기를 시작하지 않아요. 인형 편에서도 똑같이 돼요.", [{ head: "지금", parts: now }, { head: "바뀐 뒤", parts: after }]);
  },
};

const DRAFT = { title: "지금 할 일: 초안 보고 고화질로 만들기", sub: "장면과 말이 맞는지 봐 주세요. 완성본은 아니에요.", hint: "똑같은 장면을 고화질로 다시 그려요. 목소리와 자막은 그대로예요." };
async function videoAfter({ title, sub, hint }, old, button) {
  await phone.evaluate(([t, s, u, was, label]) => {
    h.turn("영상 확인");
    const card = h.card(was), list = h.card("확인 목록");
    card.querySelector("h2").textContent = t;
    card.querySelectorAll(".card-sub").forEach((p) => p.remove());
    card.querySelector("h2").after(h.make(`<p class="card-sub">${s}</p>`));
    card.querySelector("video").style.maxHeight = "43vh";
    card.append(h.make(`<div class="actions" style="margin-top:12px">${h.btn(label, "primary grow")}</div>`), h.make(`<p class="hint">${u}</p>`),
      h.make(`<div class="actions" style="margin-top:4px">${h.btn("그림·목소리 고치기", "grow")}${h.btn("대본 고치기", "grow")}</div>`));
    const fold = h.make(`<details class="fold" style="margin-top:12px" open><summary>누르기 전에 볼 것</summary></details>`);
    fold.append(list.querySelector("ul")); card.append(fold); list.remove();
  }, [title, sub, hint, old, button]);
}
async function videoSheet(name, id, title, line, old, button, words) {
  await show(id);
  const now = await nowParts("확인 목록", button, 1030);
  await show(id); await videoAfter(words, old, button);
  await sheet(name, title, line, [{ head: "지금", parts: now }, { head: "바뀐 뒤", parts: [await cut(0, 1560, { marks: [`=${button}`], fold: true })] }]);
}

for (const [name, job] of Object.entries(jobs)) {
  if (only.length && !only.some((o) => name.startsWith(o))) continue;
  try { await job(); } catch (e) { console.log(`✗ ${name}: ${e.message.split("\n")[0]}`); process.exitCode = 1; }
}
await a.close();
