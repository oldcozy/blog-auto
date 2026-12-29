import type { Shortform } from "@/lib/api";

import { easyWords, stageOf, stepIndex } from "../shortformText";

/** 그림·목소리 탭의 고치는 버튼까지 가는 길(이슈 #198): 안내 글이 버튼 이름을 말하기 전에 붙인다. 영상을 만든 뒤에는 그 탭이 읽기 전용이라
 * [여기로 돌아가서 고치기](StepBack)를 먼저 눌러야 버튼이 생긴다. 아직 대본 단계면(완성한 편을 다시 쓰는 중에도) 대본 승인이 먼저다. here는 이미 그림·목소리 탭에 있을 때. */
export function wayToVisual(sf: Shortform, here = false): string {
  const step = stepIndex(stageOf(sf)) - stepIndex("visual");
  if (step < 0) return "대본을 승인하면 그림·목소리 탭에서 ";
  // 목소리·영상을 만들기 시작했으면 끝난 뒤는 영상 확인이라, 그때도 돌아가야 한다
  if (step === 0 && sf.status !== "voice_queued" && sf.status !== "voice_working") return `${sf.working ? "지금 하는 일이 끝나면 " : ""}${here ? "" : "그림·목소리 탭의 "}`;
  if (sf.working) return "지금 하는 일이 끝나면 그림·목소리 탭에서 [여기로 돌아가서 고치기]를 누른 뒤 ";
  return `${here ? "맨 위의 " : "그림·목소리 탭 맨 위의 "}[여기로 돌아가서 고치기]를 누른 뒤 `;
}

/** 서버가 남긴 까닭이 말하는 버튼이 지금 화면에 없으면 가는 길을 앞에 붙인다(그림을 못 그린 까닭의 [다시 그리기]). 누를 길이 아예 없는
 * 편(완성·그만둠·다른 사람 것, AI 그림이 꺼짐)에서는 버튼을 말하는 문장을 뺀다. */
export function reasonText(sf: Shortform, said: string, can: boolean, here = true): string {
  const text = easyWords(said);
  if (!text.includes("[")) return text;
  if (!can || sf.status === "approved" || sf.status === "cancelled") {
    return text
      .split(/(?<=[.!?])\s+/)
      .filter((sentence) => !sentence.includes("["))
      .join(" ");
  }
  const way = wayToVisual(sf, here).replace(/탭의 $/, "탭에서 ");
  return way ? `${way}고쳐 주세요. ${text}` : text;
}
