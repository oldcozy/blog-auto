import type { FactColor, Shortform, ShortformClaim, ShortformListItem, ShortformNarration, ShortformProgress, ShortformStatus } from "@/lib/api";
import { SHORTFORM_MUSE_VOICES } from "@/lib/api/muse";

/** 한 편 화면의 단계 띠(설계 3-5): 주제 → 대본·사실 → 그림·영상 조각·목소리 → 영상 → 올리기. */
export const STEPS = [
  { id: "topic", label: "주제" },
  { id: "script", label: "대본·사실" },
  { id: "visual", label: "그림·목소리" },
  { id: "video", label: "영상" },
  { id: "share", label: "올리기" },
] as const;
export type Step = (typeof STEPS)[number]["id"];
export const isStep = (value: string): value is Step => STEPS.some((s) => s.id === value);

const STAGE: Record<ShortformStatus, Step> = {
  topic_queued: "topic",
  topic_working: "topic",
  topic_wait: "topic",
  research_queued: "script",
  researching: "script",
  script_queued: "script",
  scripting: "script",
  check_queued: "script",
  checking: "script",
  script_review: "script",
  assets_queued: "visual",
  assets_working: "visual",
  voice_wait: "visual",
  voice_queued: "visual",
  voice_working: "visual",
  render_queued: "video",
  rendering: "video",
  final_review: "video",
  approved: "share",
  cancelled: "topic",
};

/** 단계 이름: 병맛 편에는 사실이 없다(#180). */
export const stepLabel = (step: (typeof STEPS)[number], sf: Shortform) => (step.id === "script" && sf.mood === "absurd" ? "대본" : step.label);

/** 지금 상태가 속한 단계. 그만둔 편은 승인 시각으로 어디까지 갔는지 본다. */
export function stageOf(sf: Shortform): Step {
  if (sf.status !== "cancelled") return STAGE[sf.status];
  if (sf.has_video) return "video";
  if (sf.script_approved_at) return "visual";
  if (sf.topic_approved_at) return "script";
  return "topic";
}

export const stepIndex = (step: Step) => STEPS.findIndex((s) => s.id === step);

const QUEUED: ShortformStatus[] = ["topic_queued", "research_queued", "script_queued", "check_queued", "assets_queued", "voice_queued", "render_queued"];

/** 목록·머리의 상태 배지 색(globals.css .badge). */
export function statusBadge(sf: Pick<Shortform, "status" | "working">): string {
  if (sf.status === "approved") return "approved";
  if (sf.status === "cancelled") return "failed";
  if (sf.working) return QUEUED.includes(sf.status) ? "queued" : "generating";
  return "draft";
}

/** 움직이는 인형 편인가(#179). 목록에서는 일하는 편만 안다(서버 api._list_motion). */
export const isDoll = (sf: Pick<ShortformProgress, "motion">): boolean => Boolean(sf.motion?.doll);

/** 인형 편에 넣어 둔 그림·영상 조각의 장면인가. 빼야 인형 장면으로 짤 수 있다(#185, 서버 doll.remake_refusal). 인형 편이 아니면 언제나 거짓. */
export const ownPicture = (sf: Shortform, n: number): boolean =>
  isDoll(sf) && sf.visuals.some((v) => v.n === n && v.asset_id !== null && v.asset_kind !== "doll");

const TURN_LINE = "노트북이 다른 편을 그리고 있어 차례를 기다려요. 끝나면 저절로 이어서 해요.";

/** 노트북 프로그램이 꺼져 기다리는 까닭을 맨 위 진행 칸이 이미 말하는가(#205: 같은 말을 두 번 하지 않는다). */
export const waitingToldAbove = (sf: ShortformProgress): boolean =>
  sf.working && isDoll(sf) && Boolean(sf.motion?.doll?.waiting) && (sf.status.startsWith("assets_") || (sf.status === "render_queued" && Boolean(sf.motion?.working)));

/** 인형 편에서 노트북이 하는 일. 멈춰 기다리면 그 까닭이 먼저. */
function dollLine(sf: ShortformProgress): string {
  if (sf.motion?.doll?.waiting) return `${sf.motion.doll.waiting}.`;
  if (sf.motion?.waiting_turn) return TURN_LINE;
  const left = sf.motion?.eta_seconds ? ` ${Math.max(1, Math.round(sf.motion.eta_seconds / 60))}분쯤 남았어요.` : "";
  if (sf.status !== "render_queued") return `장면을 짜고, 그려 본 그림을 보며 고치고 있어요.${left} 다른 화면에 가도 계속 해요.`;
  const stage = sf.finish?.stage;
  // confirmed: 초안을 확정해 전체를 고화질로 · high: 고화질까지 본 뒤 고친 장면만(#185)
  const what = stage === "draft" ? "저화질 초안을 그리고 있어요." : stage === "high" ? "고친 장면을 고화질로 그리고 있어요." : "초안과 똑같은 장면을 고화질로 그리고 있어요.";
  return `${what}${left} 다른 화면에 가도 계속 만들어요.`;
}

/** 지금 워커가 하는 일을 쉬운 말로(진행 카드). */
export function workingLine(sf: ShortformProgress): string {
  // 노트북 프로그램이 꺼져 있으면 차례가 와도 시작하지 않는다: 그 까닭이 먼저(#198)
  if (waitingToldAbove(sf)) return dollLine(sf);
  // 줄에 서 있기만 하면 일하는 것처럼 말하지 않는다(#154)
  if (sf.queue_ahead != null) {
    return sf.queue_ahead > 0 ? `차례를 기다려요(앞에 ${sf.queue_ahead}편).` : "차례를 기다려요. 곧 시작해요.";
  }
  if (sf.rewriting && sf.status.startsWith("research")) return "출처가 붙은 사실을 새로 모으고 있어요(0원). 몇 분 걸려요.";
  if (sf.pasted?.filling) return "문장은 그대로 두고 말하는 이와 그림 지시를 채우고 있어요(0원). 몇 분 걸려요.";
  if (sf.rewriting) {
    if (sf.mood === "absurd") return "지어낸 이야기를 다시 쓰고 따져 보고 있어요(0원). 몇 분 걸려요.";
    return sf.status.startsWith("script") ? "찾은 사실로 대본을 다시 쓰고 있어요(0원). 몇 분 걸려요." : "새 대본을 사실과 하나씩 맞춰 보고 있어요(0원).";
  }
  switch (sf.status) {
    case "topic_queued":
    case "topic_working":
      if (sf.mood === "absurd") return "AI가 이야기 소재 5개를 고르고 있어요. 기다리는 동안 직접 쓴 주제로 바로 시작해도 돼요.";
      return "AI가 주제 후보 5개를 고르고 있어요. 기다리는 동안 직접 쓴 주제로 바로 시작해도 돼요.";
    case "research_queued":
    case "researching":
      return "출처가 붙은 사실을 모으고 있어요(0원). 몇 분 걸려요.";
    case "script_queued":
    case "scripting":
      if (sf.mood === "absurd") return "이야기를 짓고, 이어지는지 따져 보고, 아쉬우면 고쳐 쓰고 있어요(0원). 몇 분 걸려요.";
      return "모은 사실 안에서만 대본을 쓰고 있어요(0원).";
    case "check_queued":
    case "checking":
      return "사실을 하나씩 다시 확인하고 있어요(0원).";
    case "assets_queued":
    case "assets_working":
      if (isDoll(sf)) return dollLine(sf);
      return "AI 그림을 만들고 있어요.";
    case "voice_queued":
    case "voice_working":
      return "목소리를 대본에 맞추고 있어요.";
    case "render_queued":
      if (isDoll(sf) && sf.motion?.working) return dollLine(sf);
      if (sf.motion?.working && sf.motion.agent_state === "memory") {
        return "노트북 메모리가 모자라 기다리는 중이에요. 4분 안에 자리가 나지 않으면 확대 방식으로 만들어요.";
      }
      if (sf.motion?.working && sf.motion.waiting_turn) return TURN_LINE;
      if (sf.motion?.working) {
        const minutes = Math.max(1, Math.round(sf.motion.eta_seconds / 60));
        return `그림을 한 장면씩 움직이게 만들고 있어요. ${minutes}분쯤 남았어요. 다른 화면에 가도 계속 만들어요.`;
      }
    // 움직임이 끝나면 영상 합치기
    case "rendering":
      return "영상을 만들고 있어요. 1~3분쯤 걸려요. 다른 화면에 가도 계속 만들어요.";
    default:
      return "";
  }
}

/** 사람 차례면 배지 하나로 "내 차례: 대본 확인"(#205). 앱이 하는 중이거나 남의 것이면 지금 상태. */
export const stateLabel = (sf: Pick<ShortformListItem, "can_edit" | "next_action" | "working" | "status_label">): string => (sf.can_edit && sf.next_action && !sf.working ? `내 차례: ${sf.next_action}` : sf.status_label);

/** 서버가 남긴 글 속의 만드는 사람 말을 쉬운 말로(#205). [Codex 다시 로그인]은 블로그 화면의 버튼 이름이라 그대로 둔다. */
export const easyWords = (text: string): string =>
  text
    .replaceAll("입체감·카메라만", "카메라 움직임만")
    .replaceAll("Codex 그림", "AI 그림")
    .replaceAll("Codex가", "AI가")
    .replace(/\(코드 [^)]*\)/g, "");

/** 왜 이 목소리가 골라져 있는지 한마디(#205). 사람이 다른 것으로 바꿔 골랐으면 말하지 않는다. */
export function voiceWhy(info: ShortformNarration | null | undefined, voice: string): string {
  if (!info || voice !== info.voice || info.voice_asked === undefined) return "";
  if (info.voice_asked) return "이 편에 맡긴 목소리예요. ";
  return SHORTFORM_MUSE_VOICES.find((v) => v.key === voice)?.credit ? "" : "처음에는 무료 목소리예요. ";
}

/** 숫자 뒤의 을/를: 장면 2, 5를 · 장면 3을 */
export const objectParticle = (n: number): string => ([2, 4, 5, 9].includes(n % 10) ? "를" : "을");

/** 숫자 뒤의 로/으로: 장면 2로 · 장면 3으로 */
export const towardParticle = (n: number): string => ([0, 3, 6].includes(n % 10) ? "으로" : "로");

export const won = (krw: number) => `${Math.round(krw).toLocaleString("ko-KR")}원`;
export const secondsLabel = (s: number) => (s >= 60 ? `${Math.floor(s / 60)}분 ${Math.round(s % 60)}초` : `${Math.round(s * 10) / 10}초`);

export const shortformName = (sf: Pick<Shortform, "id" | "title" | "topic" | "seed">) => sf.title || sf.topic || sf.seed || `숏폼 ${sf.id}`;

/** 화면에 보일 장면 글: 강조 표시(==)를 빼고 끊는 표시(숫자 사이가 아닌 '/')를 띄어쓰기로(서버 clips/scenes.plain_text와 같다). */
export const plainText = (text: string) =>
  text
    .replaceAll("==", "")
    .replace(/(?<!\d)\/|\/(?!\d)/g, " ")
    .split("\n")
    .map((line) => line.split(/\s+/).filter(Boolean).join(" "))
    .join("\n");
/** 글자 수 상한에 세는 길이(서버 text_len과 같다). */
export const visibleLength = (text: string) => plainText(text).length;

export const COLOR_LABEL: Record<Exclude<FactColor, "">, string> = { green: "초록", yellow: "노랑", red: "빨강" };
/** 사실 색 → 배지 클래스(초록 published · 노랑 draft · 빨강 failed). approved는 이 테마에서 회색이라 "초록"에 쓰지 않는다(#205). */
export const colorBadge = (color?: FactColor) => (color === "green" ? "published" : color === "yellow" ? "draft" : color === "red" ? "failed" : "");

export function colorCounts(claims: ShortformClaim[]) {
  const used = claims.filter((c) => c.used !== false);
  return {
    green: used.filter((c) => c.color === "green").length,
    yellow: used.filter((c) => c.color === "yellow").length,
    red: used.filter((c) => c.color === "red").length,
    unchecked: used.filter((c) => !c.color).length,
    total: used.length,
  };
}

export const VERDICT_LABEL: Record<string, string> = { match: "일치", mismatch: "불일치", unknown: "확인 불가" };

/** 장면별 샷 종류(이슈 #105, backend/app/ai/shortform.py SHOT_PHRASES와 같은 이름) */
export const SHOT_LABEL: Record<string, string> = {
  aerial: "하늘에서",
  wide: "넓은 현장",
  macro: "접사",
  cutaway: "단면",
  process: "공정",
  archive: "옛날 사진",
  scale: "크기 비교",
  diagram: "도식",
  front: "정면",
};

/** 장면의 샷 종류 이름(모르는 값·예전 대본은 빈 값) */
export function shotLabel(shot: string | undefined): string {
  return (shot && SHOT_LABEL[shot]) || "";
}

export const VISUAL_KIND_LABEL: Record<string, string> = {
  upload_video: "영상 조각",
  upload: "그림",
  card: "글자 카드",
  gen_image: "AI 그림",
  doll: "인형 장면",
};
