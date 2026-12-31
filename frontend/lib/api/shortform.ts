// 숏폼(주제부터 AI와 만드는 60초 세로 영상, 이슈 #85). 계약은 docs/tasks/shortform-design.md, 서버 app/shortform/api.py.
import { json, request, scopeQuery, upload } from "./core";
import type { Scope } from "./core";
import type { MuseRequest } from "./muse";
import type { Owner } from "./posts";

export type ShortformStatus =
  | "topic_queued"
  | "topic_working"
  | "topic_wait"
  | "research_queued"
  | "researching"
  | "script_queued"
  | "scripting"
  | "check_queued"
  | "checking"
  | "script_review"
  | "assets_queued"
  | "assets_working"
  | "voice_wait"
  | "voice_queued"
  | "voice_working"
  | "render_queued"
  | "rendering"
  | "final_review"
  | "approved"
  | "cancelled";

/** 서버와 같은 상한(app/shortform/limits.py, ai/shortform.py, assets.py, cards.py). 넘으면 서버가 거절한다. */
export const SHORTFORM_LIMITS = {
  /** 장면 글자 수(강조 표시 == 빼고). limits.TEXT_MAX = ai/shortform.SCENE_TEXT_MAX */
  textMax: 48,
  seedMax: 200,
  titleMax: 100,
  styleMax: 500,
  cardMainMax: 26,
  cardSubMax: 60,
  interestsMax: 10,
  interestMax: 60,
  /** 꼭 넣을 이야기(서버 ai/story.WISH_MAX) */
  wishMax: 300,
  candidates: 5,
  /** 써 둔 대본의 줄 수(서버 shortform/paste.scenes_range) */
  pasteLines: { plain: [6, 16], absurd: [6, 18] },
  /** 넘으면 길다고 알리기만 한다(서버 limits.TOTAL_MAX) */
  secondsMax: 60,
} as const;

/** AI 후보의 처음 관심 분야(ai/shortform.DEFAULT_INTERESTS와 같다, 12-21 사용자 결정). */
export const DEFAULT_INTERESTS = [
  "생활 속 IT·기술의 \"왜\"",
  "음식·가게의 \"왜\"",
  "AI 도구를 직접 써 본 이야기",
  "돈·제도의 \"왜\"",
];

export type ShortformAngle = "" | "myth" | "fact" | "why" | "how";
export const ANGLE_LABELS: Record<Exclude<ShortformAngle, "">, string> = {
  myth: "오해 뒤집기",
  fact: "뜻밖의 사실",
  why: "~한 이유",
  how: "방법",
};

/** 이야기 분위기(#180, 서버 shortform/mood.py): 담백하게 = 찾아 확인한 사실, 병맛 = 지어낸 이야기(조사·사실 확인 없음) */
export type ShortformMood = "plain" | "absurd";

export const CLAIM_KIND_LABELS: Record<string, string> = {
  number: "숫자",
  year: "연도",
  name: "이름",
  definition: "정의",
  principle: "원리",
  other: "그 밖",
};

export type FactColor = "green" | "yellow" | "red" | "";

export type ShortformCandidate = { title: string; angle?: string; summary?: string; facts?: string[] };

export type ShortformSource = {
  id: string;
  url: string;
  title?: string;
  org?: string;
  kind?: string;
  /** 서버가 열어 봤는지(true 열림, false 안 열림, 없으면 안 열어 봄) */
  opened?: boolean | null;
  fail?: string;
  error?: string;
  final_url?: string;
};

export type ShortformClaim = {
  id: string;
  text: string;
  kind?: string;
  value?: string | number | null;
  unit?: string;
  basis?: string;
  evidence?: { source_id: string; quote?: string; value?: string | number | null; found?: boolean | null }[];
  source_ids?: string[];
  color?: FactColor;
  reasons?: string[];
  model?: { verdict?: "match" | "mismatch" | "unknown" | string; note?: string };
  /** 대본이 쓰지 않는 사실이면 false */
  used?: boolean;
  /** 뺀 장면에만 쓰여 장면에 안 붙은 사실(#167) */
  detached?: boolean;
  confirmed?: boolean;
  confirmed_url?: string;
};

export type ShortformScriptIssue = {
  id: string;
  scene?: number;
  kind?: string;
  text?: string;
  color?: FactColor;
  message?: string;
  scene_text?: string;
  confirmed?: boolean;
};

/** 대본의 이야기 뼈대(이슈 #142, 서버 app/ai/story.py). 예전 편은 없다 */
export type ShortformStory = {
  /** 첫마디 후보(다섯 개, 고정 첫마디를 정한 편은 빈 목록) */
  hooks?: string[];
  hook?: string;
  question?: string;
  answer?: string;
  thread?: string;
  /** 보는 사람에게 달라지는 것 */
  useful?: string;
  /** 대본에 쓰지 않기로 한 사실과 까닭 */
  drop?: { id: string; why: string }[];
  /** 제목이 던진 질문(#159). question·thread·useful은 그 전 대본에만 있다 */
  title_question?: string;
  /** 나열형 제목을 질문 하나로 좁힌 제안. 고르면(받아들이거나 그대로 두거나) 빈 값이 된다 */
  new_title?: string;
  new_title_why?: "" | "name"; // name: 제목에 실제 이름이 있어 직함으로 바꿔 권함(#183)
  expect?: string;
  /** 고비: 막힌 일 → 풀린 방법 → 그 때문에 새로 생긴 일 */
  turns?: { stuck: string; solved: string; then: string }[];
  /** 쓴 뒤 따로 한 검토: 남은 지적(warnings에도 들어 있다), 검토했는지, 그래서 다시 썼는지 */
  review?: { items: { kind: string; scenes: number[]; text: string }[]; checked: boolean; rewritten: boolean };
  /** 병맛(#180): 짧은 줄거리 셋과 고른 것(1부터), 나오는 이들, 따져 본 결과(이어짐·커짐·끝) */
  plots?: { line: string; weak?: string }[];
  picked?: number;
  picked_why?: string;
  characters?: { name: string; look?: string }[];
  verdict?: { key: string; label: string; ok: boolean; text: string; scenes: number[] }[];
  /** 따져 본 뒤 사람이 문장을 고쳤다 */
  edited?: boolean;
  /** 두 번 물어도 이야기 규칙을 어긴 곳과 검토에서 남은 지적(승인을 막지 않는다) */
  warnings?: string[];
};

export type ShortformResearch = {
  story?: ShortformStory;
  sources?: ShortformSource[];
  claims?: ShortformClaim[];
  script_issues?: ShortformScriptIssue[];
  notes?: string;
};

export type ShortformScene = {
  n: number;
  text: string;
  seconds?: number;
  claim_ids?: string[];
  names?: string[];
  /** 병맛(#180): 대사를 말하는 이, 화면 구석에 넣을 작은 장난 */
  speaker?: string;
  gag?: string;
  /** 이야기 자리: 시작·의문·고비·답·지금·맺음(#159). 그 전 대본은 비밀·원리·정리·쓸모도 있고, #142 전은 없음 */
  part?: string;
  /** 강조 글자(==낱말==) 색 이름(accents의 name). 예전 편도 서버가 채워 보낸다(이슈 #120) */
  accent?: string;
  /** 문장을 고쳐 승인하면 그림 지시를 새 문장에 맞출 장면(#170) */
  picture_stale?: boolean;
  /** 그림 지시를 못 맞췄거나 새로 못 그린 까닭(#170) */
  picture_note?: string;
  /** shot·setting: 장면별 샷 계획(이슈 #105, 예전 대본은 없음). change: 그 장면에서 달라지는 것 "A → B"(#159) */
  visual?: { kind?: string; action?: string; change?: string; style?: string; prompt?: string; shot?: string; setting?: string; reveal?: string };
};

/** 강조 색 한 가지(서버 app/shortform/accent.py PALETTE) */
export type ShortformAccent = { name: string; rgb: [number, number, number]; label: string; use: string };

export type ShortformAsset = {
  id: number;
  scene_no: number;
  kind: string;
  status: string;
  error: string;
  provider: string;
  model: string;
  prompt: string;
  has_file: boolean;
  seconds: number;
  cost_usd: number;
  ai_generated: boolean;
  width: number;
  height: number;
  quality_warnings: string[];
  created_at: string;
};

/** 장면마다 그림·영상 칸(서버 assets.scene_visuals). */
export type ShortformVisual = {
  n: number;
  /** 대본이 바라는 종류: upload_video | upload | card | gen_image */
  kind: string;
  prompt: string;
  /** [지시문 복사]: 장면 지시문 + 화풍 + 고정 문구(9:16·기준 그림 유지·글자 없음). 카드면 빈 값 */
  full_prompt: string;
  scene_seconds: number;
  asset_id: number | null;
  /** 파일 주소의 v(파일이 바뀌면 달라진다) */
  file_v: string;
  asset_kind: string;
  has_file: boolean;
  ready: boolean;
  clip_seconds: number;
  /** 올린 조각을 장면 길이에 맞춘 결과(#149). made=false면 영상을 만들기 전 어림. notes는 끝이 잘리거나 멈출 때만 */
  video_plan: {
    scene_seconds: number;
    take_seconds: number;
    freeze_seconds: number;
    trimmed_seconds: number;
    speed: number;
    made: boolean;
    /** 지금 영상은 이 조각을 맞추지 않고 만들었다(맞추기 전의 영상이거나 그 뒤 조각을 바꿈, #145) */
    unfitted?: boolean;
    /** 맞추지 못해 원래 속도로 넣었다 */
    failed?: boolean;
    notes: string[];
  } | null;
  quality_warnings: string[];
  card: { main: string; sub: string } | null;
  /** 속이 드러나는 장면(이슈 #140): 두 번째 그림에서 보일 것(없으면 빈 값)과 그 그림의 상태 */
  reveal: string;
  after: { asset_id: number; status: string; error: string; has_file: boolean; file_v: string } | null;
  /** 인형 장면을 그린 그림을 보고 고쳤으면(#186) 짧은 한 줄. looked_more는 펼치면 보일 지적들(비면 펼칠 것이 없다, #191) */
  looked?: string;
  looked_more?: string[];
};

/** 그림 느낌(이슈 #140, 편마다 하나). 서버 app/shortform/look.view */
export type ShortformLook = "photo" | "render3d" | "doll";
export type ShortformPictureLook = {
  /** 이 편에 쓰기로 한 느낌(고른 것 → 추천 → 사진 느낌) */
  look: ShortformLook;
  /** AI가 추천한 느낌과 까닭. 예전 편은 빈 값 */
  suggested: ShortformLook | "";
  why: string;
  /** 지금 붙어 있는 AI 그림의 느낌(없으면 빈 값, 직접 적은 화풍이면 custom, 섞였으면 mixed) */
  drawn: string;
  /** 고른 느낌과 지금 그림이 달라 다시 그려야 바뀜 */
  stale: boolean;
  /** 직접 적은 화풍이 있어 그것이 먼저 */
  custom: boolean;
};

export type ShortformVoiceOptions = {
  mode?: "upload" | "ai" | "none";
  name?: string;
  source?: string;
  matched?: number;
  approx?: boolean;
  note?: string;
  /** 녹음이 대본과 많이 다를 때 경고 문구 */
  warning?: string;
  /** 뮤즈에게 받은 목소리면 그 요청 */
  muse_request_id?: number;
};

type NarrationIssue = { scene: number | null; issue: string };

/** 목소리 먼저(12-23 #122, 한 편 보기에서 주인에게만). 서버 app/shortform/narration.view */
export type ShortformNarration = {
  state: "none" | "waiting" | "making" | "checking" | "retrying" | "accepted" | "needs_human" | "stale" | "cancelled";
  label: string;
  /** 진행 중(화면이 다시 읽는다) */
  busy: boolean;
  request_id: number | null;
  /** 뮤즈 요청 상태(waiting·taken …) */
  status: string;
  attempt: number;
  max_attempts: number;
  /** 다시 부탁한 까닭 또는 검사에서 걸린 곳 */
  issues: NarrationIssue[];
  note: string;
  voice: string;
  /** 다시 맡기지 않아도 되는 목소리(#136): 직접 올린 것 · 꽂혀 있는 뮤즈 목소리 · 뮤즈가 만드는 중 · 받아 둔 것. 비면 없음 */
  reuse: "" | "uploaded" | "in_use" | "coming" | "received";
  /** 받아 둔 목소리(통과한 것, 사람 확인이면 가장 나은 것, 없으면 예전 방식 목소리 판) */
  candidate: {
    request_id: number;
    result_id: number | null;
    attempt: number;
    seconds: number;
    in_use: boolean;
    can_use: boolean;
    /** [이 목소리 쓰기]가 직접 올린 목소리를 바꾸는가 */
    replaces_upload: boolean;
    blocked: string;
    /** 60초를 넘은 목소리 알림(막지는 않는다) */
    length_note: string;
    issues: NarrationIssue[];
  } | null;
  voice_outdated: boolean;
  /** voice가 이 편에 이미 맡긴 목소리인가. 아니면 처음 고르는 무료 목소리(#205) */
  voice_asked?: boolean;
  connected: boolean;
  /** 맡길 수 없는 까닭. 비면 맡길 수 있다 */
  can_entrust: string;
  /** "승인하면 목소리도 바로 맡기기"의 기본값(지난 선택. 쓸 목소리가 이미 있으면 꺼짐) */
  auto_default: boolean;
  /** 대본을 자연스럽게 읽으면 걸리는 시간(어림)과 숏폼 목표 길이 */
  estimate_seconds: number;
  target_seconds: number;
  /** 승인하면서 맡기다 실패한 까닭 */
  entrust_note: string;
};

/** 뮤즈 목소리(12-21 #95, 한 편 보기에서 주인에게만. 목록·다른 사람 것은 null). 클립과 같은 뮤즈 요청·결과다. */
export type ShortformMuseVoice = {
  /** 가장 최근 요청(취소 포함) */
  request: MuseRequest | null;
  /** 목소리 입힌 영상이 있는 가장 최근 요청 */
  result: MuseRequest | null;
  /** 최근 요청이 진행 중인데 영상이 바뀌어(다시 만듦·목소리 넣음) 뮤즈가 받을 수 없음 */
  stale: boolean;
  /** 받은 목소리 판이 지금 영상보다 먼저 만든 영상 기준(영상을 다시 만들었음) */
  result_stale?: boolean;
  /** 맡길 수 없는 까닭(영상 없음·목소리가 들어간 영상). 비면 맡길 수 있다 */
  blocked: string;
  /** 지난번 고른 목소리 */
  last: string;
};

/** 인형 장면을 그리는 데 걸린 시간(초, frame은 한 장 평균). 서버 app/shortform/doll._record */
export type ShortformDollTimes = { scenes: number; total: number; prepare: number; draw: number; frame: number; at: string };

/** 초안 → 확정 → 고화질(이슈 #179). 그림 느낌과 상관없는 틀이고, 이 차례를 쓰지 않는 편은 null. 서버 app/shortform/finish.view */
export type ShortformFinish = {
  /** 지금 만들고 있거나 보고 있는 영상의 단계. 영상 전이면 빈 값 */
  stage: "" | "draft" | "confirmed" | "high";
  label: string;
  /** [고화질로 만들기]를 누를 수 있다 */
  can_confirm: boolean;
  /** 최종 승인할 수 있다(고화질만) */
  can_approve: boolean;
};

/** 그림 움직임(이슈 #128, 한 편 보기에만). 서버 app/shortform/motion.view */
export type ShortformMotion = {
  /** [그림에 움직임 넣기]: 이 편에서 고른 값, 없으면 지난 선택(처음은 켬) */
  on: boolean;
  /** 노트북 움직임 프로그램이 켜져 있는가 */
  agent_online: boolean;
  /** memory: 켜져 있지만 노트북 메모리가 모자라 기다림 */
  agent_state: "on" | "memory" | "off";
  /** 지금 장면을 움직이게 만드는 중 */
  working: boolean;
  done: number;
  total: number;
  eta_seconds: number;
  /** 노트북이 지금 다른 편을 그리고 있어 차례를 기다림(이 편의 시간에 세지 않는다, #185) */
  waiting_turn: boolean;
  /** 확대 방식으로 만든 까닭(프로그램 꺼짐·시간 넘음 등). 없으면 빈 값 */
  note: string;
  scenes: { n: number; state: "working" | "done" | "failed" | "off"; label: string; note: string; more?: string }[];
  /** 움직이는 인형 편(#179)이면 기다리는 까닭과 화질마다 걸린 시간. 다른 느낌이면 null */
  doll?: { waiting: string; times: { draft?: ShortformDollTimes; high?: ShortformDollTimes } } | null;
};

/** 소리(#147). 서버 app/shortform/soundtrack.view */
export type ShortformSound = {
  on: boolean;
  bed: string;
  volume: string;
  /** 지금 영상에 든 소리. 영상이 없거나 이 기능 전 영상이면 null */
  made: { on: boolean; bed?: string; volume?: string; count?: number; used_bed?: string; bed_text?: string; source?: string; failed?: boolean } | null;
  /** 바꿀 수 없는 까닭(비면 바꿀 수 있다) */
  locked: string;
  beds: { key: string; text: string }[];
  volumes: { key: string; text: string }[];
};

/** 목소리 빠르기 맞춘 결과(#147, 늘 보통 #153). 올린 목소리·뮤즈 목소리일 때만. 서버 app/shortform/pace.view */
export type ShortformVoicePace = {
  made: { speed: string; tempo?: number; rate?: number; raw_rate?: number; raw_seconds: number; limited?: "fast" | "slow"; note?: string; failed?: boolean } | null;
};

/** 완성본 검수(#147). 심한 어긋남은 스스로 한 바퀴만 고친다(#160). 서버 app/shortform/final_review·self_fix */
export type ShortformFinalReview = {
  /** 영상은 먼저 보여 주고 검수는 뒤에서 하는 중(#145) */
  checking?: boolean;
  items: { n: number; at: number; why: string }[];
  /** 글과 화면을 실제로 보았는가(false면 이번에는 못 봤다) */
  checked: boolean;
  /** 첫 3초: 첫 1초에 거의 안 바뀜(still), 넘기지 않을 까닭이 있는가(stay). 못 봤으면 null */
  opening?: { still: boolean | null; stay: boolean | null; why: string } | null;
  /** 스스로 고치기: todo(고치는 중, 영상은 그대로) · making(영상 다시 만드는 중) · judge(예전 영상과 견주는 중) · done(끝) */
  fix?: {
    state: "todo" | "making" | "judge" | "done";
    /** new: 고친 영상 · old: 예전 영상 그대로 · none: 고칠 수 없었음 */
    result: "" | "new" | "old" | "none";
    note: string;
    why: string;
    scenes: { n: number; how: "" | "picture" | "motion" | "scene"; why: string }[];
  };
};

/** 완성본을 보거나 고치는 중인가(사람 차례여도 화면을 새로 읽어야 한다) */
export function finalReviewBusy(review: ShortformFinalReview | null | undefined): boolean {
  return Boolean(review && (review.checking || (review.fix && review.fix.state !== "done")));
}

export type ShortformExamples = {
  items: { key: string; title: string; scenes: number; built_in: boolean; recorded_at: string; can_remove: boolean }[];
  recorded: number;
  max: number;
};

export type Shortform = {
  id: number;
  status: ShortformStatus;
  status_label: string;
  /** 사람 차례면 "주제 고르기"·"대본 확인"·"목소리 고르기"·"영상 확인" */
  next_action: string;
  /** 워커 차례(대기·하는 중) */
  working: boolean;
  /** 줄에 서 있을 때 앞에 있는 편 수(하는 중 포함). 줄에 서 있지 않으면(하는 중·사람 차례·움직임 만드는 중) null. */
  queue_ahead: number | null;
  error: string;
  seed: string;
  candidates: ShortformCandidate[];
  topic: string;
  title: string;
  angle: string;
  target_seconds: number;
  research: ShortformResearch;
  scenes: ShortformScene[];
  accents: ShortformAccent[];
  options: { voice?: ShortformVoiceOptions; interests?: string[]; /** 꼭 넣을 이야기(#159) */ wish?: string; [key: string]: unknown };
  assets: ShortformAsset[];
  picture_look: ShortformPictureLook;
  visual_style: string;
  visuals: ShortformVisual[];
  missing_pictures: number[];
  /** 목소리를 받은 뒤 문장이 바뀐 장면 */
  voice_changed_scenes: number[];
  /** 승인 ②를 막는 까닭(대본 확인 단계에서만) */
  script_blockers: string[];
  approve_line_own?: string; // "내가 올리기"를 골랐을 때의 한 줄(서버 jobs.approve_line_own, #216)
  approve_line?: string; // 승인 ②를 누르면 무엇이 만들어지는지 한 줄(서버 jobs.approve_line). 예전 서버면 없다
  voice_seconds: number;
  has_voice: boolean;
  video_seconds: number;
  has_video: boolean;
  description: string;
  topic_approved_at: string | null;
  script_approved_at: string | null;
  final_approved_at: string | null;
  cost_estimate_krw: number;
  cost_usd: number;
  owner: Owner | null;
  can_edit: boolean;
  created_at: string;
  updated_at: string;
  muse_voice?: ShortformMuseVoice | null;
  narration?: ShortformNarration | null;
  motion?: ShortformMotion | null;
  finish?: ShortformFinish | null;
  sound?: ShortformSound | null;
  voice_pace?: ShortformVoicePace | null;
  final_review?: ShortformFinalReview | null;
  /** 고른 이야기 분위기(#180). 지금 대본의 것은 script_mood: 바꿔 쓰는 동안에는 둘이 다르다 */
  mood: ShortformMood;
  script_mood: ShortformMood;
  /** [이어서 만들기]로 만든 편이면 앞 편 */
  continues?: { id: number; title: string } | null;
  /** 병맛 대본을 승인한 뒤라 [이어서 만들기]를 할 수 있다 */
  can_continue?: boolean;
  /** [대본만 다시 쓰기] 중(#142). scenes·research는 아직 예전 대본이다 */
  rewriting?: boolean;
  /** 되돌릴 수 있는 이전 대본(첫 장면 글·장면 수·바뀐 때). 없으면 null */
  previous_script?: { first: string; scenes: number; at: string; cut?: number } | null;
  /** 대본 확인에서 [이 장면 빼기]를 할 수 없는 장면 번호 → 까닭(#167) */
  cut_refusals?: Record<string, string>;
  /** 빼면 사라지는 이전 대본이 있을 때 확인 문구에 붙일 한 줄 */
  cut_drop_note?: string;
  /** 다시 쓰는 까닭: script | research | topic, 붙여 넣은 대본을 채우는 중이면 fill(rewriting일 때만) */
  rewriting_change?: string;
  /** 직접 써서 붙여 넣은 대본이면(#211). filled: 말하는 이·그림 지시까지 채웠다, filling: 채우는 중, error: 못 채운 까닭 */
  pasted?: { filled: boolean; filling: boolean; error: string } | null;
  /** 올린 그림·조각이나 목소리가 들어 있어 남겨 둔 더 예전 대본들. 지우기는 사람만(#145) */
  older_scripts?: ShortformOlderScript[];
  /** 지금 대본이 정한 주제와 다른 주제의 것이면 그 주제 */
  script_topic?: { topic: string; title: string; angle: ShortformAngle } | null;
  /** 지금 보이는 영상이 예전 것이다: 돌아가 고치는 중이고 새 영상이 다 만들어지면 바뀐다 */
  old_video?: boolean;
  /** [돌아가기 취소]를 할 수 있으면. unchanged는 돌아간 뒤 바꾼 것이 없음 */
  undo?: { at: string; unchanged: boolean } | null;
  /** 바꾸면 다시 만들 것·그대로 둘 것(서버 shortform/depends.py 표) */
  changes?: Partial<Record<ShortformChange, { remake: string[]; keep: string[] }>>;
};

/** 서버 depends.CHANGES의 이름 */
export type ShortformChange = "none" | "text" | "script" | "research" | "topic" | "picture" | "look" | "voice" | "accent";

export type ShortformOlderScript = { key: string; first: string; scenes: number; at: string; topic: string; uploads: number; voice: boolean };

/** 목록 한 줄(서버 ShortformListItem, 이슈 #223): 목록 화면이 읽는 칸만. 나머지는 한 편 보기(Shortform)에만 있다. */
export type ShortformListItem = Pick<
  Shortform,
  "id" | "status" | "status_label" | "next_action" | "working" | "queue_ahead" | "error" | "seed" | "topic" | "title" | "mood" | "video_seconds" | "has_video" | "owner" | "can_edit" | "created_at"
> & {
  rewriting: boolean;
  pasted: { filling: boolean } | null;
  scene_count: number;
  /** 앞 두 장면의 글 */
  scene_texts: string[];
  /** 그림 파일이 있는 첫 장면. 영상 조각만 있거나 아직 없으면 null */
  thumb: { n: number; file_v: string } | null;
  /** 일하는 인형 편에만 */
  motion: (Pick<ShortformMotion, "working" | "waiting_turn" | "eta_seconds" | "agent_state"> & { doll: { waiting: string } | null }) | null;
  finish: Pick<ShortformFinish, "stage"> | null;
};

/** '지금 하는 일' 한 줄이 읽는 칸. 한 편(Shortform)과 목록 한 줄(ShortformListItem) 모두 여기에 맞는다. */
export type ShortformProgress = Pick<Shortform, "status" | "working" | "queue_ahead" | "mood" | "rewriting"> & {
  pasted?: { filling: boolean } | null;
  motion?: (Omit<NonNullable<ShortformListItem["motion"]>, "doll"> & { doll?: { waiting: string } | null }) | null;
  finish?: ShortformListItem["finish"];
};

export type ShortformUsage = {
  month_spent_krw: number;
  month_spent_mine_krw: number;
  budget_krw: number;
  left_krw: number;
  image_off: string;
  tts_off: string;
  /** 돈 드는 제공자를 쓸 수 있거나 이번 달 쓴 돈이 있을 때만 true. 예전 응답엔 없다 */
  paid_on?: boolean;
};

/** 올릴 곳마다 설명란(#7, GET /shortforms/{id}/description). 아직 없으면 404. */
export type ShortformDescription = { youtube: string; instagram: string; naver: string };

export type ShortformPaste = { text: string; title: string; mood: ShortformMood };

export type ShortformCreate = {
  seed: string;
  title?: string;
  angle?: ShortformAngle;
  /** true면 AI 주제 후보부터(seed는 방향, 비워도 됨) */
  suggest?: boolean;
  /** AI 후보를 낼 관심 분야(suggest일 때만 쓴다) */
  interests?: string[];
  /** 이야기 분위기(안 보내면 담백하게) */
  mood?: ShortformMood;
};

export const SHORTFORM_UPLOAD = {
  visualAccept: ".jpg,.jpeg,.png,.webp,.mp4,.mov,.webm,image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm",
  videoAccept: ".mp4,.mov,.webm,video/mp4,video/quicktime,video/webm",
  imageAccept: ".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp",
} as const;

const base = (sf: Pick<Shortform, "updated_at">) => ({ base_updated_at: sf.updated_at });

function uploadForm(file: File, baseUpdatedAt: string): FormData {
  const form = new FormData();
  form.append("file", file);
  form.append("base_updated_at", baseUpdatedAt);
  return form;
}

export const shortformApi = {
  list: (scope?: Scope) => request<ShortformListItem[]>(`/shortforms${scopeQuery(scope)}`),
  usage: () => request<ShortformUsage>("/shortforms/usage"),
  get: (id: number) => request<Shortform>(`/shortforms/${id}`),
  create: (data: ShortformCreate) => request<Shortform>("/shortforms", json("POST", data)),
  remove: (id: number) => request<void>(`/shortforms/${id}`, json("DELETE")),
  /** AI 주제 후보 다시 받기(주제 고르기 단계). 분위기나 방향(seed)을 바꿔 받을 수도 있다 */
  topics: (sf: Shortform, change: { mood?: ShortformMood; seed?: string } = {}) =>
    request<Shortform>(`/shortforms/${sf.id}/topics`, json("POST", { ...base(sf), ...change })),
  /** 승인 ①: 후보 번호(1부터) 또는 직접 쓴 주제. detach는 앞 편과 잇지 않고 새 이야기로(#183) */
  approveTopic: (sf: Shortform, choice: ({ candidate: number } | { topic: string; title: string; angle?: ShortformAngle }) & { mood?: ShortformMood; detach?: boolean }) =>
    request<Shortform>(`/shortforms/${sf.id}/approve-topic`, json("POST", { ...base(sf), ...choice })),
  /** [다시 조사하고 대본 쓰기](조사부터, 0원). 대본 확인부터 완성한 편까지. wish는 꼭 넣을 이야기(빈 글이면 지운다) */
  research: (sf: Shortform, wish: string) => request<Shortform>(`/shortforms/${sf.id}/research`, json("POST", { ...base(sf), wish })),
  /** [대본만 다시 쓰기](#142): 사실은 그대로 두고 대본만 다시(0원). hook을 비우면 첫마디 후보부터 새로 */
  /** 좁힌 제목 제안을 받아들이거나(accept) 지금 제목으로 둔다. 대본 확인에서만 */
  chooseTitle: (sf: Shortform, accept: boolean) =>
    request<Shortform>(`/shortforms/${sf.id}/new-title`, json("POST", { ...base(sf), accept })),
  rewrite: (sf: Shortform, hook: string, wish: string, mood?: ShortformMood) =>
    request<Shortform>(`/shortforms/${sf.id}/rewrite`, json("POST", { ...base(sf), hook, wish, mood })),
  /** 써 둔 대본으로 새 편(#211). 한 줄이 장면 하나, 문장은 그대로. title을 비우면 첫 줄 */
  createPasted: (data: ShortformPaste) => request<Shortform>("/shortforms/paste", json("POST", data)),
  /** 이미 있는 편의 대본을 써 둔 것으로(지금 대본은 이전 대본으로 남는다) */
  paste: (sf: Shortform, data: ShortformPaste) => request<Shortform>(`/shortforms/${sf.id}/paste`, json("POST", { ...base(sf), ...data })),
  /** 붙여 넣은 대본에 그림 지시·말하는 이를 다시 채우기(0원) */
  fillPasted: (sf: Shortform) => request<Shortform>(`/shortforms/${sf.id}/paste/fill`, json("POST", base(sf))),
  /** [이어서 만들기](#180): 앞 편의 등장인물과 마지막 상황을 이어받은 새 편. seed는 이번에 벌어질 일(비워도 됨) */
  continueStory: (id: number, seed: string) => request<Shortform>(`/shortforms/${id}/continue`, json("POST", { seed })),
  /** [다시 쓰기 그만두기]: 시작하기 전으로 그대로 돌아간다 */
  stopRewrite: (sf: Shortform) => request<Shortform>(`/shortforms/${sf.id}/rewrite/stop`, json("POST")),
  /** [이전 대본으로 되돌리기]: 지금 대본과 맞바꾼다(함께 치워 둔 그림·목소리도) */
  previousScript: (sf: Shortform, key = "") => request<Shortform>(`/shortforms/${sf.id}/previous-script`, json("POST", { ...base(sf), key })),
  /** 남겨 둔 더 예전 대본 하나와 거기 올린 파일을 지운다 */
  removeOlderScript: (sf: Shortform, key: string) =>
    request<Shortform>(`/shortforms/${sf.id}/older-scripts/${encodeURIComponent(key)}`, { method: "DELETE" }),
  /** 승인 ②. museNarration은 "승인하면 목소리도 바로 맡기기"(체크가 숨겨졌으면 보내지 않는다) */
  /** pictures가 own이면 아무것도 만들지 않고 그림·목소리 고르기로 간다(#216) */
  approveScript: (sf: Shortform, museNarration?: boolean, pictures: "ai" | "own" = "ai") =>
    request<Shortform>(`/shortforms/${sf.id}/approve-script`, json("POST", { ...base(sf), muse_narration: museNarration, pictures })),
  /** [문장 고치기]: 코드 대조만 다시(AI 호출 없음). 승인 ② 뒤면 대본 확인으로 돌아간다 */
  editSceneText: (sf: Shortform, n: number, text: string) =>
    request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/text`, json("POST", { ...base(sf), text })),
  /** 노랑 [직접 확인함] 켜기·끄기(url은 확인한 출처, 선택) */
  confirm: (sf: Shortform, itemId: string, checked: boolean, url = "") =>
    request<Shortform>(`/shortforms/${sf.id}/confirm`, json("POST", { ...base(sf), item_id: itemId, checked, url })),
  /** 빨강 [이 사실 빼기](0원) */
  removeClaim: (sf: Shortform, claimId: string) =>
    request<Shortform>(`/shortforms/${sf.id}/claims/${encodeURIComponent(claimId)}/remove`, json("POST", base(sf))),
  /** [다시 확인]: 코드 대조·색만 다시(0원) */
  cutScene: (sf: Shortform, n: number) => request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/cut`, json("POST", base(sf))),
  editTitle: (sf: Shortform, title: string) => request<Shortform>(`/shortforms/${sf.id}/title`, json("POST", { ...base(sf), title })),
  recheck: (sf: Shortform) => request<Shortform>(`/shortforms/${sf.id}/recheck`, json("POST", base(sf))),
  /** [영상 만들기]. motion은 "그림에 움직임 넣기"(이슈 #128) */
  /** again: 돌아가서 바꾼 것이 없어도 다시 만든다(안 주면 예전 영상 그대로 영상 확인으로) */
  render: (sf: Shortform, voiceMode: "upload" | "ai" | "none", motion?: boolean, again?: boolean, keepVoice?: boolean) =>
    request<Shortform>(`/shortforms/${sf.id}/render`, json("POST", { ...base(sf), voice_mode: voiceMode, motion, again, keep_voice: keepVoice })),
  /** 영상 확인에서 고른 장면의 [움직임 다시](redo)·[움직임 빼기](off). 영상을 한 번 다시 만든다 */
  changeMotion: (sf: Shortform, redo: number[], off: number[]) =>
    request<Shortform>(`/shortforms/${sf.id}/motion`, json("POST", { ...base(sf), redo, off })),
  /** [뮤즈에게 목소리 입히기](voice를 비우면 지난번 목소리). 숏폼 상태는 바뀌지 않는다 */
  museVoice: (sf: Shortform, voice: string, note = "") =>
    request<Shortform>(`/shortforms/${sf.id}/muse-voice`, json("POST", { ...base(sf), voice, note })),
  /** 목소리 먼저(#122): 맡기기·취소·받은 목소리 쓰기 */
  narration: {
    entrust: (sf: Shortform, voice: string, note = "") =>
      request<Shortform>(`/shortforms/${sf.id}/narration`, json("POST", { ...base(sf), voice, note })),
    cancel: (sf: Shortform) => request<Shortform>(`/shortforms/${sf.id}/narration/cancel`, json("POST")),
    use: (sf: Shortform) => request<Shortform>(`/shortforms/${sf.id}/narration/use`, json("POST", base(sf))),
    audioUrl: (got: { result_id: number | null; seconds: number }) => `/api/muse/results/${got.result_id}/file?v=${got.seconds}`,
  },
  /** [고화질로 만들기](#179): 저화질 초안을 확정하고 같은 내용을 고화질로 다시 만든다 */
  highQuality: (sf: Shortform) => request<Shortform>(`/shortforms/${sf.id}/high-quality`, json("POST", base(sf))),
  /** 승인 ③ */
  approveFinal: (sf: Shortform) => request<Shortform>(`/shortforms/${sf.id}/approve-final`, json("POST", base(sf))),
  /** [돌아가기 취소]: 영상 확인에서 떠나기 직전 그대로. 만드는 동안 시각이 계속 바뀌어 견주지 않는다 */
  cancelBack: (sf: Shortform) => request<Shortform>(`/shortforms/${sf.id}/back/cancel`, json("POST")),
  back: (sf: Shortform, to: "topic" | "script" | "voice") =>
    request<Shortform>(`/shortforms/${sf.id}/back`, json("POST", { ...base(sf), to })),
  cancel: (sf: Shortform) => request<Shortform>(`/shortforms/${sf.id}/cancel`, json("POST", base(sf))),
  scene: {
    upload: (sf: Shortform, n: number, file: File, onProgress?: (ratio: number) => void) =>
      upload<Shortform>(`/shortforms/${sf.id}/scenes/${n}/upload`, uploadForm(file, sf.updated_at), onProgress),
    /** [이 장면 다시 짜기](#179, 인형 편): wish는 바라는 것 한 줄(비워도 된다) */
    remake: (sf: Shortform, n: number, wish: string) =>
      request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/remake`, json("POST", { ...base(sf), wish })),
    /** [순서 고치기](#216): 두 장면에 올린 것을 서로 바꾼다. 한쪽이 비었으면 그리로 옮긴다 */
    swap: (sf: Shortform, n: number, other: number) => request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/swap`, json("POST", { ...base(sf), other })),
    remove: (sf: Shortform, n: number) => request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/remove`, json("POST", base(sf))),
    /** 장면 강조 색 바꾸기(AI 호출·돈 없음). 영상 확인에서 바꾸면 그림·목소리 고르기로 돌아가 영상을 다시 만들어야 한다 */
    accent: (sf: Shortform, n: number, accent: string) =>
      request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/accent`, json("POST", { ...base(sf), accent })),
    card: (sf: Shortform, n: number, main = "", sub = "") =>
      request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/card`, json("POST", { ...base(sf), main, sub })),
    /** 장면에 지금 붙은 그림·영상·카드. 바뀐 뒤 새로 받게 asset id를 붙인다 */
    fileUrl: (id: number, n: number, v: string, small = false) =>
      `/api/shortforms/${id}/scenes/${n}/file?v=${v}${small ? "&small=1" : ""}`,
    /** [속 그림 빼기](#140): 속이 드러난 두 번째 그림만 버린다. 앞 그림은 그대로 */
    removeAfter: (sf: Shortform, n: number) =>
      request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/after/remove`, json("POST", base(sf))),
    /** [속 그림 다시](#140): 앞 그림은 두고 속 그림만 새로 만든다 */
    redrawAfter: (sf: Shortform, n: number) =>
      request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/after/redraw`, json("POST", base(sf))),
    afterUrl: (id: number, n: number, v: string, small = false) =>
      `/api/shortforms/${id}/scenes/${n}/after-file?v=${v}${small ? "&small=1" : ""}`,
  },
  /** 그림 느낌 바꾸기(#140). 이미 그린 그림은 저절로 다시 그리지 않는다 */
  pictureLook: (sf: Shortform, look: ShortformLook) =>
    request<Shortform>(`/shortforms/${sf.id}/picture-look`, json("POST", { ...base(sf), look })),
  visualStyle: (sf: Shortform, text: string) =>
    request<Shortform>(`/shortforms/${sf.id}/visual-style`, json("POST", { ...base(sf), text })),
  voice: {
    remove: (sf: Shortform) =>
      request<Shortform>(`/shortforms/${sf.id}/voice?base_updated_at=${encodeURIComponent(sf.updated_at)}`, json("DELETE")),
    fileUrl: (sf: Shortform) => `/api/shortforms/${sf.id}/voice/file?v=${encodeURIComponent(sf.updated_at)}`,
  },
  /** 소리(#147). 영상이 있으면 소리만 다시 섞는다 */
  sound: (sf: Shortform, choice: { on: boolean; bed: string; volume: string }) =>
    request<Shortform>(`/shortforms/${sf.id}/sound`, json("POST", { ...base(sf), ...choice })),
  /** 본보기(#147): 다음 편들이 흐름과 솜씨를 따를 편 */
  examples: {
    list: () => request<ShortformExamples>("/shortform-examples"),
    record: (id: number) => request<ShortformExamples>(`/shortforms/${id}/example`, json("POST")),
    remove: (key: string) => request<ShortformExamples>(`/shortform-examples/${encodeURIComponent(key)}`, json("DELETE")),
  },
  videoUrl: (sf: Shortform) => `/api/shortforms/${sf.id}/video?v=${encodeURIComponent(sf.updated_at)}`,
  downloadUrl: (id: number) => `/api/shortforms/${id}/video?download=1`,
  description: (id: number) => request<ShortformDescription>(`/shortforms/${id}/description`),
};
