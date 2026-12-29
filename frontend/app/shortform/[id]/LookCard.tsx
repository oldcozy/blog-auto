"use client";

import { shortformApi, type Shortform, type ShortformLook } from "@/lib/api";

import css from "../shortform.module.css";
import { stageOf, stepIndex } from "../shortformText";
import type { StepProps } from "./common";

const LOOKS: { key: ShortformLook; label: string; hint: string }[] = [
  { key: "photo", label: "사진 느낌", hint: "음식·천·피부처럼 질감이 중요한 이야기" },
  { key: "render3d", label: "3D 그림 느낌", hint: "기계·건물·도로·물건 속 원리" },
  { key: "doll", label: "움직이는 인형", hint: "동물이나 사람이 몸을 움직이는 이야기" },
];
const labelOf = (look: string) => LOOKS.find((l) => l.key === look)?.label ?? "";

/** 고른 느낌으로 바꾸는 길(#191). 전체를 다시 그리는 버튼은 지금 단계가 그림·목소리이고 하는 일이 없을 때만 있다. 그 전이면 대본 승인을, 영상 단계면
 * 그림 탭이 읽기 전용이라 [여기로 돌아가서 고치기](StepBack)를 먼저 말한다. */
function howToRedraw(sf: Shortform, look: ShortformLook): string {
  const button = look === "doll" ? "[인형 장면 전체 다시 짜기]" : "[AI 그림 전체 다시 그리기]";
  if (sf.status === "approved" || sf.status === "cancelled") return "";
  const past = stepIndex(stageOf(sf)) > stepIndex("visual");
  const when = !sf.script_approved_at
    ? "대본을 승인하면 그림·목소리 탭에서 "
    : `${sf.working ? "지금 하는 일이 끝나면 그림·목소리 탭에서 " : ""}${past ? `${sf.working ? "" : "맨 위의 "}[여기로 돌아가서 고치기]를 누른 뒤 ` : ""}`;
  return `${when}${button}를 눌러야 ${labelOf(look)}으로 바뀌어요.`;
}

/** 그림 느낌(이슈 #140): AI 추천과 까닭을 보여 주고 한 번 눌러 바꾼다. 안 건드리면 추천대로. 한 편 안에서는 섞지 않는다. */
export function LookCard({ sf, editable, busy, run }: { sf: Shortform; editable: boolean; busy: boolean; run: StepProps["run"] }) {
  const { look, suggested, why, drawn, stale, custom } = sf.picture_look;
  return (
    <section className="card" aria-labelledby="look-heading">
      <h2 id="look-heading">그림 느낌</h2>
      <p className="card-sub">
        {suggested ? (
          <>
            AI 추천은 <strong>{labelOf(suggested)}</strong>이에요.
          </>
        ) : (
          "추천이 없는 편이라 사진 느낌으로 그려요."
        )}{" "}
        한 편의 그림은 모두 같은 느낌으로 그려요.
      </p>
      {why && (
        <p className="small" style={{ margin: "0 0 8px" }}>
          추천한 이유: {why}
        </p>
      )}
      <div className={css.chips} role="radiogroup" aria-labelledby="look-heading">
        {LOOKS.map((item) => (
          <button
            key={item.key}
            type="button"
            className="chip"
            role="radio"
            aria-checked={look === item.key}
            disabled={!editable || busy}
            onClick={() => look !== item.key && run(() => shortformApi.pictureLook(sf, item.key))}
          >
            {item.label}
            {suggested === item.key ? " · 추천" : ""}
          </button>
        ))}
      </div>
      <p className="hint" style={{ margin: "6px 0 0" }}>
        {LOOKS.find((item) => item.key === look)?.hint}에 어울려요.
        {look === "doll" && " 장난감 인형이 장면마다 연기해요. 저화질로 먼저 보고, 괜찮으면 고화질로 다시 만들어요."}
      </p>
      {custom && look !== "doll" && (
        <p className="notice" role="note" style={{ marginTop: 8 }}>
          아래 [화풍]에 직접 적은 글이 있어 그것으로 그려요. 화풍을 비우면 여기서 고른 느낌으로 그려요.
        </p>
      )}
      {stale && (
        <p className="notice warn" role="status" style={{ marginTop: 8 }}>
          {drawn === "mixed" ? "지금 그림은 두 가지 느낌이 섞여 있어요." : `지금 그림은 ${labelOf(drawn) || "직접 적은 화풍"}으로 그린 것이에요.`} {howToRedraw(sf, look)}
        </p>
      )}
    </section>
  );
}
