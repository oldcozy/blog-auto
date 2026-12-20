/**
 * 홈 맨 위 인사(2026-11-17 사용자 요청: 열 때마다 무작위). {name}은 표시 이름으로 바뀐다(없으면 그 문장은 고르지 않음).
 * 시간대 문구(한국 시간)와 언제나 쓰는 문구를 섞어 고른다. 앱 이름 '써봄'(써 보고, 쓰고, 올리고)에 맞춘 말투.
 */

import { SHOW_TRIALS } from "@/lib/features";

type Slot = "dawn" | "morning" | "afternoon" | "evening" | "night";

const BY_TIME: Record<Slot, string[]> = {
  dawn: ["{name}님, 아직 깨어 계셨네요", "조용한 새벽, 한 줄만 써 볼까요", SHOW_TRIALS ? "새벽 감성으로 쓰는 후기도 좋아요" : "새벽 감성으로 쓰는 글도 좋아요"],
  morning: ["좋은 아침이에요, {name}님", "{name}님, 오늘도 써 봄", "아침 커피와 함께 초안 한 편 어때요", "오늘은 무엇을 써 볼까요"],
  afternoon: ["{name}님, 점심은 맛있었나요", "오후엔 가볍게 한 편 올려 봐요", SHOW_TRIALS ? "나른한 오후, 후기 한 줄 남겨요" : "나른한 오후, 글 한 줄 남겨요", "{name}님, 오후도 써 봄"],
  evening: ["{name}님, 오늘 하루 어땠나요", "저녁엔 오늘 써 본 것을 기록해요", "오늘 다녀온 곳, 잊기 전에 남겨요", "{name}님, 저녁도 써 봄"],
  night: ["{name}님, 하루 마무리는 기록으로", "자기 전에 초안 하나 확인해요", "오늘의 마지막 한 줄을 써 봐요", SHOW_TRIALS ? "밤에 쓰는 후기는 더 솔직해요" : "밤에 쓰는 글은 더 솔직해요"],
};

const ANYTIME = [
  "{name}님, 오늘의 써봄",
  "써 보고, 쓰고, 올려요",
  "{name}님, 다시 와 주셨네요",
  "오늘은 어떤 걸 써 볼까요",
  "작은 경험도 좋은 글이 돼요",
  "{name}님의 기록이 쌓이고 있어요",
  SHOW_TRIALS ? "새 체험단이 기다리고 있을지도 몰라요" : "새 이야기가 기다리고 있을지도 몰라요",
  "사진 몇 장이면 충분해요",
];

function slotOf(hour: number): Slot {
  if (hour < 5) return "dawn";
  if (hour < 11) return "morning";
  if (hour < 17) return "afternoon";
  if (hour < 21) return "evening";
  return "night";
}

/** 한국 시간 기준으로 인사 하나를 무작위로 고른다. */
export function pickGreeting(name: string | null, now = new Date(), random = Math.random): string {
  const hour = Number(new Intl.DateTimeFormat("en-US", { hour: "numeric", hourCycle: "h23", timeZone: "Asia/Seoul" }).format(now));
  const pool = [...BY_TIME[slotOf(hour)], ...ANYTIME].filter((line) => name || !line.includes("{name}"));
  const line = pool[Math.floor(random() * pool.length)] ?? "오늘의 써봄";
  return name ? line.replace("{name}", name) : line;
}
