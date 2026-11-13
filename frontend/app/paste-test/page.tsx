"use client";

import { useState } from "react";

import { copyRich } from "@/lib/clipboard";

/**
 * 네이버 에디터(PC, 휴대폰 앱)에 붙여넣었을 때 어떤 꾸미기 서식이 살아남는지 확인하는 시험용 화면.
 * 결과를 보고 AI 출력 형식(꾸미기 블록)을 정한다. 확인이 끝나면 지워도 된다.
 */

type Sample = { id: string; name: string; html: string; text: string };

const INFO_LINES = ["위치 : 경기 수원시 팔달구 예시로 123", "전화번호 : 031-000-0000", "영업시간 : 평일 16:00 ~ 23:00"];

const SAMPLES: Sample[] = [
  {
    id: "1",
    name: "정보 상자 A — blockquote + 왼쪽 세로줄",
    html: `<blockquote style="border-left:4px solid #555;margin:0;padding:4px 0 4px 16px"><p><b><span style="font-size:19px">[1] 예시식당</span></b></p>${INFO_LINES.map((l) => `<p>${l}</p>`).join("")}</blockquote>`,
    text: ["[1] 예시식당", ...INFO_LINES].join("\n"),
  },
  {
    id: "2",
    name: "정보 상자 B — div + 왼쪽 세로줄",
    html: `<div style="border-left:4px solid #555;padding:4px 0 4px 16px"><p><b><span style="font-size:19px">[2] 예시식당</span></b></p>${INFO_LINES.map((l) => `<p>${l}</p>`).join("")}</div>`,
    text: ["[2] 예시식당", ...INFO_LINES].join("\n"),
  },
  {
    id: "3",
    name: "정보 상자 C — 칸 하나짜리 표 + 왼쪽 세로줄",
    html: `<table style="border-collapse:collapse;width:100%"><tbody><tr><td style="border:none;border-left:4px solid #555;padding:4px 16px"><p><b><span style="font-size:19px">[3] 예시식당</span></b></p>${INFO_LINES.map((l) => `<p>${l}</p>`).join("")}</td></tr></tbody></table>`,
    text: ["[3] 예시식당", ...INFO_LINES].join("\n"),
  },
  {
    id: "4",
    name: "정보 상자 D — 표(항목/내용 2열)",
    html: `<table style="border-collapse:collapse;width:100%"><tbody>${[["[4] 이름", "예시식당"], ["위치", "경기 수원시 팔달구 예시로 123"], ["전화", "031-000-0000"]].map(([k, v]) => `<tr><td style="border:1px solid #ccc;padding:6px;background:#f5f5f5"><b>${k}</b></td><td style="border:1px solid #ccc;padding:6px">${v}</td></tr>`).join("")}</tbody></table>`,
    text: "[4] 이름 예시식당\n위치 경기 수원시 팔달구 예시로 123\n전화 031-000-0000",
  },
  {
    id: "5",
    name: "가운데 정렬 + 짧은 줄",
    html: `<p style="text-align:center">[5] 대게엔 술이 빠질 수 없죠!<br>거리가 멀어서 매장에서 먹는 건 포기하고<br>포장 주문을 했습니다ㅎㅎ<br>(포장 주문은 처음)</p>`,
    text: "[5] 대게엔 술이 빠질 수 없죠!\n거리가 멀어서 매장에서 먹는 건 포기하고\n포장 주문을 했습니다ㅎㅎ\n(포장 주문은 처음)",
  },
  {
    id: "6",
    name: "가운데 정렬 — 줄마다 문단",
    html: ["[6] 첫 입에 감탄했어요", "살이 꽉 차 있더라고요", "다음에 또 올게요"].map((l) => `<p style="text-align:center">${l}</p>`).join(""),
    text: "[6] 첫 입에 감탄했어요\n살이 꽉 차 있더라고요\n다음에 또 올게요",
  },
  {
    id: "7",
    name: "구분선",
    html: `<p>[7] 구분선 위</p><hr><p>[7] 구분선 아래</p>`,
    text: "[7] 구분선 위\n---\n[7] 구분선 아래",
  },
  {
    id: "8",
    name: "글자 색, 형광펜, 크기",
    html: `<p>[8] <span style="color:#e03131">빨간 글씨</span> · <span style="background-color:#fff3a0">형광펜</span> · <span style="font-size:24px">큰 글씨</span> · <span style="font-size:13px">작은 글씨</span></p>`,
    text: "[8] 빨간 글씨 · 형광펜 · 큰 글씨 · 작은 글씨",
  },
  {
    id: "9",
    name: "굵게, 기울임, 밑줄, 취소선",
    html: `<p>[9] <b>굵게</b> · <i>기울임</i> · <u>밑줄</u> · <s>취소선</s></p>`,
    text: "[9] 굵게 · 기울임 · 밑줄 · 취소선",
  },
  {
    id: "10",
    name: "이모지와 ㅎㅎ",
    html: `<p>[10] 오늘은 대게 먹는 날 🦀😋✨ 너무 맛있었어요ㅎㅎ 👍</p>`,
    text: "[10] 오늘은 대게 먹는 날 🦀😋✨ 너무 맛있었어요ㅎㅎ 👍",
  },
  {
    id: "11",
    name: "목록(점, 번호)",
    html: `<p>[11] 추천 메뉴</p><ul><li>킹크랩 찜</li><li>대게 라면</li></ul><ol><li>첫째</li><li>둘째</li></ol>`,
    text: "[11] 추천 메뉴\n- 킹크랩 찜\n- 대게 라면\n1. 첫째\n2. 둘째",
  },
  {
    id: "12",
    name: "따옴표 강조 문장(가운데, 큰 글씨)",
    html: `<p style="text-align:center"><span style="font-size:22px;color:#555">“ [12] 살이 꽉 찬 대게, 또 오고 싶은 곳 ”</span></p>`,
    text: "“ [12] 살이 꽉 찬 대게, 또 오고 싶은 곳 ”",
  },
];

const ALL_HTML = SAMPLES.map((s) => s.html).join("<p><br></p>");
const ALL_TEXT = SAMPLES.map((s) => s.text).join("\n\n");

export default function PasteTestPage() {
  const [message, setMessage] = useState("");

  async function copy(label: string, html: string, text: string) {
    try {
      const rich = await copyRich(html, text);
      setMessage(rich ? `${label}: 서식과 함께 복사했습니다.` : `${label}: 글자만 복사했습니다(이 브라우저는 서식 복사 불가).`);
    } catch {
      setMessage(`${label}: 복사하지 못했습니다.`);
    }
  }

  return (
    <main>
      <div className="page-head">
        <h1>붙여넣기 시험</h1>
      </div>
      <p className="muted">
        복사한 뒤 네이버 블로그 글쓰기(PC 또는 휴대폰 앱)에 붙여넣고 <b>저장하지 말고</b> 결과를 확인해 주세요. 각 블록 앞의 [번호]로 어느 블록인지 구분합니다.
      </p>
      <div style={{ position: "sticky", top: 56, zIndex: 1, background: "var(--canvas)", padding: "8px 0" }}>
        <button className="btn primary" onClick={() => copy("전체", ALL_HTML, ALL_TEXT)}>
          전체 복사 (1~12)
        </button>
        {message && <p className="notice" style={{ marginTop: 8 }}>{message}</p>}
      </div>
      {SAMPLES.map((s) => (
        <section key={s.id} className="card" style={{ marginTop: 12 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
            <b>{s.name}</b>
            <button className="btn" onClick={() => copy(`[${s.id}]`, s.html, s.text)}>
              복사
            </button>
          </div>
          <div
            style={{ marginTop: 8, padding: 12, background: "#fff", color: "#000", borderRadius: 6 }}
            dangerouslySetInnerHTML={{ __html: s.html }}
          />
        </section>
      ))}
    </main>
  );
}
