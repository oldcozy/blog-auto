// 클립(세로 짧은 영상, 클립 담당). 계약은 docs/tasks/clips.md.
import { LONG_REQUEST_MS, json, request, scopeQuery, upload } from "./core";
import type { Scope } from "./core";
import type { MuseRequest } from "./muse";
import type { Owner, PostStatus } from "./posts";

export type ClipStatus =
  | "new"
  | "script_queued"
  | "scripting"
  | "ready"
  | "render_queued"
  | "rendering"
  | "done"
  | "failed";

export const CLIP_STATUS_LABEL: Record<ClipStatus, string> = {
  new: "대본 전",
  script_queued: "대본 대기",
  scripting: "대본 쓰는 중",
  ready: "영상 전",
  render_queued: "영상 대기",
  rendering: "영상 만드는 중",
  done: "완성",
  failed: "실패",
};

export const isClipWorking = (status: ClipStatus) =>
  status === "script_queued" || status === "scripting" || status === "render_queued" || status === "rendering";

/** 서버(app/clips/scenes.py)와 같은 상한. 넘으면 서버가 거절한다. */
export const CLIP_LIMITS = {
  scenesMax: 16,
  secondsMin: 1.5,
  secondsMax: 8,
  totalMax: 60,
  textMax: 34,
  /** 강조 표시(==)까지 넣을 수 있게 입력칸은 조금 더 받는다(글자 수는 서버가 표시 빼고 센다). */
  textInputMax: 50,
  headlineMax: 20,
  /** 쇼츠 자막형 위 제목: 작은 줄, 큰 줄(두 줄 합쳐서). */
  topSmallMax: 24,
  topBigMax: 26,
  captionMax: 1000,
  hashtagsMax: 10,
  tagline: "자세한 후기는 블로그에서",
} as const;

/** 영상 스타일(docs/tasks/clips.md '스타일'). 예전 클립은 basic. */
export type ClipStyle = "story" | "basic" | "shorts" | "info";

export const CLIP_STYLES: { key: ClipStyle; label: string; summary: string }[] = [
  { key: "story", label: "해설형", summary: "먹음직스러운 장면으로 시작해 말에 맞춰 자막이 나오고, 첫 장면으로 끝나요" },
  { key: "shorts", label: "쇼츠 자막형", summary: "꽉 찬 화면에 작은 자막이 이어 말하듯, 위에 제목을 고정할 수 있어요" },
  { key: "info", label: "정보형", summary: "위에 큰 제목이 내내 고정, 가운데 사진, 마지막에 가게 정보 카드" },
  { key: "basic", label: "기본", summary: "사진이 천천히 움직이고 아래에 자막 상자(처음 만든 영상과 같아요)" },
];

export const clipStyleLabel = (style: ClipStyle) => CLIP_STYLES.find((s) => s.key === style)?.label ?? "기본";

/** 장면 하나. photo는 글의 사진 번호([사진N], 1부터), media는 직접 올린 영상·사진(id, 영상은 start초부터). 둘 중 하나. */
export type ClipScene = { photo?: number; media?: number; start?: number; text: string; seconds: number };

/** 소리(docs/tasks/clips.md '직접 찍은 영상'). */
export type ClipSound = "music" | "mix" | "live";

export const CLIP_SOUNDS: { key: ClipSound; label: string; summary: string }[] = [
  { key: "music", label: "음악만", summary: "고른 음악만(음악을 안 고르면 소리 없음)" },
  { key: "mix", label: "현장 소리 + 음악", summary: "영상 장면의 현장 소리에 음악을 작게 깔아요" },
  { key: "live", label: "현장 소리만", summary: "영상 장면의 현장 소리만(사진 장면은 조용해요)" },
];

export type ClipMediaStatus = "queued" | "converting" | "ready" | "failed";

/** 클립에 직접 올린 영상·세로 사진. */
export type ClipMedia = {
  id: number;
  kind: "video" | "photo";
  status: ClipMediaStatus;
  status_label: string;
  original_name: string;
  size_bytes: number;
  seconds: number;
  width: number;
  height: number;
  has_audio: boolean;
  note: string;
  error: string;
  /** 비면 아직 쓸 파일 없음(변환 중). */
  url: string;
  thumb_url: string;
  created_at: string;
};

/**
 * 편집 효과(docs/tasks/clips.md '편집 효과'). 7단계부터 화면에서 고르지 않고 서버 기본값('base')으로 그린다.
 * 응답에는 지금 쓰는 값이 다 들어 있고, 화면은 자막 스타일(caption)만 보낸다.
 */
export type ClipPreset = "base" | "off" | "light" | "normal" | "strong";
export type ClipColor = "none" | "warm" | "clean" | "film";
export type ClipEffectToggle = "beat" | "speed" | "transitions" | "motion" | "karaoke";
/** 자막 스타일(7단계, 서버 app/clips/captions.py). 해설형·쇼츠 자막형만 고르고, 다른 스타일은 빈 값. */
export type ClipCaption = "clean" | "outline" | "band" | "hand" | "box" | "round" | "serif";
export const CLIP_CAPTIONS: { key: ClipCaption; label: string }[] = [
  { key: "clean", label: "기본" },
  { key: "outline", label: "굵은 테두리" },
  { key: "band", label: "반투명 띠" },
  { key: "hand", label: "손글씨" },
  { key: "box", label: "박스" },
  { key: "round", label: "둥근 카페" },
  { key: "serif", label: "감성 명조" },
];
export type ClipEffects = {
  preset: ClipPreset;
  color: ClipColor;
  caption?: ClipCaption | "";
  /** 해설형 끝의 큰 가운데 '자세한 후기는 블로그에서' 카드(8단계 작은 안내를 12-12에 바꿈, 기본 켬). */
  blog_tag?: boolean;
} & Record<
  ClipEffectToggle,
  boolean
>;

export type ClipVoiceStatus = "" | "queued" | "working" | "ready" | "failed";

export const CLIP_VOICE = {
  accept: ".mp4,.m4a,.mp3,.wav,audio/*,video/mp4",
} as const;

export const isVoiceWorking = (status: ClipVoiceStatus) => status === "queued" || status === "working";

export const CLIP_MEDIA = {
  videoAccept: ".mp4,.mov,.m4v,video/mp4,video/quicktime",
  photoAccept: ".jpg,.jpeg,.png,.heic,.heif,.webp,image/*",
  noteMax: 300,
  maxSeconds: 60,
} as const;

/** 대본 기획 하나(docs/tasks/clips.md '기획'). */
export type ClipConcept = { title: string; idea: string; hook: string };

/** 대본 기획. 예전 클립·대본 없는 클립은 빈 객체. */
export type ClipPlan = {
  understanding?: string;
  concepts?: ClipConcept[];
  chosen?: number;
  why?: string;
  /** 지금까지 본 기획 이름(다른 기획 더 보기 때 피한다). */
  seen?: string[];
};

export type ClipPhoto = { position: number; id: number; url: string; note: string };

/** 올리기 탭의 올릴 곳(서버 share.PLACES). */
export type ClipSharePlace = "naver" | "youtube" | "instagram";

export type Clip = {
  id: number;
  status: ClipStatus;
  status_label: string;
  style: ClipStyle;
  style_label: string;
  /** 정보형 위 제목(다른 스타일은 쓰지 않음). */
  headline: string;
  plan: ClipPlan;
  post_id: number | null;
  /** 글이 지워졌으면 null(영상은 남는다). */
  post: { id: number; title: string; name: string; area: string; status: PostStatus; photos: ClipPhoto[] } | null;
  scenes: ClipScene[];
  total_seconds: number;
  caption: string;
  /** 올릴 때 설명란 글(요약 → 📍가게·위치 → 블로그 안내, 해시태그 빼고). 서버 app/clips/share.py */
  share_text: string;
  /** 올릴 곳마다 설명란 글(8단계: 글 주소가 있으면 네이버 클립은 주소 줄, 유튜브·인스타는 프로필 링크 안내). */
  share_texts: Partial<Record<ClipSharePlace, string>>;
  /** 글의 네이버 블로그 글 주소(같은 글의 클립이 함께 쓴다). 글이 지워졌으면 빈 값. */
  blog_url: string;
  hashtags: string[];
  music_id: number | null;
  music_title: string;
  sound: ClipSound;
  sound_label: string;
  media: ClipMedia[];
  media_max_files: number;
  media_max_mb: number;
  /** 비면 영상 없음. */
  video_url: string;
  video_seconds: number;
  video_bytes: number;
  /** 영상을 만든 뒤 장면 표·음악을 고침. */
  video_stale: boolean;
  rendered_at: string | null;
  /** 해설형: CapCut에서 목소리를 넣을 자막 없는 영상과 SRT(비면 없음). */
  capcut_url: string;
  srt_url: string;
  /** 해설형 대본 전체(목소리 녹음·CapCut 글자→음성용). */
  script_text: string;
  /** 올린 목소리: '' 없음, queued·working 맞추는 중, ready, failed. */
  voice_status: ClipVoiceStatus;
  voice_name: string;
  voice_seconds: number;
  voice_error: string;
  voice_url: string;
  /** 낱말 시간을 못 찾아 글자 수로 대략 나눔. */
  voice_approx: boolean;
  /** 지금 쓰는 편집 효과(저장값이 없으면 스타일 기본: 해설형 보통, 다른 스타일 없음). */
  effects: ClipEffects;
  error: string;
  created_at: string;
  updated_at: string;
  owner: Owner | null;
  can_edit: boolean;
  /** 만들 곳(뮤즈 3단계): 써봄이 영상을 만든다 / 장면표·디자인을 굳혀 뮤즈에게 맡긴다. */
  maker: ClipMaker;
  /** 이 클립으로 뮤즈에게 맡긴 가장 최근 요청(취소 포함). 없거나 남의 클립이면 null. */
  muse: MuseRequest | null;
  /** 이 클립으로 맡긴 요청 중 결과 영상이 있는 가장 최근 것(읽기 전용, 목록의 써봄/뮤즈 비교). 자기 클립만. */
  muse_result: MuseRequest | null;
  /** 켜진 뮤즈 열쇠가 있는가(없으면 [뮤즈에게 맡기기]를 막는다). 자기 클립만. */
  muse_connected: boolean;
  /** 클립을 지우면 같이 지워질 뮤즈 결과 영상 수(자기 클립만, 확인 문구용). 예전 서버는 없음. */
  muse_video_count?: number;
};

export type ClipMaker = "sseobom" | "muse";
export const CLIP_MAKERS: { key: ClipMaker; label: string; summary: string }[] = [
  { key: "sseobom", label: "써봄", summary: "써봄이 바로 영상을 만들어요. 1~2분이면 돼요." },
  { key: "muse", label: "뮤즈", summary: "장면표·자막 모양·글꼴을 그대로 뮤즈에게 맡겨요. 10분~1시간 걸려요." },
];
/** 뮤즈에게 맡길 수 있는 스타일(서버 muse_spec.STYLES: 자막 모양을 고르는 스타일). */
export const MUSE_STYLES: ClipStyle[] = ["story", "shorts"];
/** 뮤즈를 고르면 미리 골라 두는 자막 모양(서버 clips/api.py MUSE_CAPTION). */
export const MUSE_CAPTION: ClipCaption = "hand";

export type ClipCandidate = {
  id: number;
  title: string;
  name: string;
  area: string;
  status: PostStatus;
  photo_count: number;
  thumb_url: string;
  clip_count: number;
  updated_at: string;
};

export type ClipMusic = {
  id: number;
  title: string;
  original_name: string;
  size_bytes: number;
  url: string;
  created_at: string;
};

export type ClipMusicList = { items: ClipMusic[]; max_files: number; max_mb: number };

export type ClipUpdate = {
  base_updated_at?: string;
  scenes?: ClipScene[];
  caption?: string;
  hashtags?: string[];
  music_id?: number | null;
  style?: ClipStyle;
  headline?: string;
  sound?: ClipSound;
  /** 7단계부터 화면은 자막 스타일만 보낸다(효과 묶음은 서버 기본). */
  effects?: { caption?: ClipCaption; blog_tag?: boolean };
  /** 글의 네이버 블로그 글 주소(빈 값이면 지움). 틀리면 422. */
  blog_url?: string;
  maker?: ClipMaker;
};

export const clipApi = {
  list: (scope?: Scope) => request<Clip[]>(`/clips${scopeQuery(scope)}`),
  candidates: () => request<ClipCandidate[]>("/clips/candidates"),
  get: (id: number) => request<Clip>(`/clips/${id}`),
  create: (postId: number, makeScript: boolean, style: ClipStyle, maker: ClipMaker = "sseobom") =>
    request<Clip>("/clips", json("POST", { post_id: postId, make_script: makeScript, style, maker })),
  /** [뮤즈에게 맡기기]: 지금 장면표·디자인을 굳혀 뮤즈 요청을 만든다(만들 곳이 뮤즈인 클립만). */
  entrust: (id: number, baseUpdatedAt?: string, note = "") =>
    request<Clip>(`/clips/${id}/muse`, json("POST", { base_updated_at: baseUpdatedAt, note })),
  update: (id: number, data: ClipUpdate) => request<Clip>(`/clips/${id}`, json("PATCH", data)),
  /** concept: 이 기획으로 다시 쓰기, avoid: 이것들(+지금까지 본 기획)과 다른 기획 3개부터. 없으면 처음처럼. */
  script: (id: number, baseUpdatedAt?: string, choice?: { concept: ClipConcept } | { avoid: string[] }) =>
    request<Clip>(`/clips/${id}/script`, json("POST", { base_updated_at: baseUpdatedAt, ...choice })),
  render: (id: number, baseUpdatedAt?: string) =>
    request<Clip>(`/clips/${id}/render`, json("POST", { base_updated_at: baseUpdatedAt })),
  cancel: (id: number) => request<Clip>(`/clips/${id}/cancel`, json("POST")),
  remove: (id: number) => request<void>(`/clips/${id}`, json("DELETE")),
  /** 써봄 영상만 지우기(장면표·클립은 남는다). */
  removeVideo: (id: number) => request<Clip>(`/clips/${id}/video`, json("DELETE")),
  downloadUrl: (id: number, variant?: "capcut") =>
    `/api/clips/${id}/video?download=1${variant ? `&variant=${variant}` : ""}`,
  voice: {
    upload: (clipId: number, file: File, onProgress?: (ratio: number) => void) => {
      const form = new FormData();
      form.append("file", file);
      return upload<Clip>(`/clips/${clipId}/voice`, form, onProgress);
    },
    remove: (clipId: number) => request<Clip>(`/clips/${clipId}/voice`, json("DELETE")),
  },
  media: {
    upload: (clipId: number, file: File, note: string, onProgress?: (ratio: number) => void) => {
      const form = new FormData();
      form.append("file", file);
      form.append("note", note);
      return upload<ClipMedia>(`/clips/${clipId}/media`, form, onProgress);
    },
    note: (clipId: number, mediaId: number, note: string) =>
      request<ClipMedia>(`/clips/${clipId}/media/${mediaId}`, json("PATCH", { note })),
    remove: (clipId: number, mediaId: number) => request<void>(`/clips/${clipId}/media/${mediaId}`, json("DELETE")),
  },
  music: {
    list: () => request<ClipMusicList>("/clips/music"),
    upload: (file: File, title: string, onProgress?: (ratio: number) => void) => {
      const form = new FormData();
      form.append("file", file);
      form.append("title", title);
      return upload<ClipMusic>("/clips/music", form, onProgress);
    },
    remove: (id: number) => request<void>(`/clips/music/${id}`, json("DELETE"), LONG_REQUEST_MS),
  },
};

/** '#태그 태그2, 태그3' → ['태그', '태그2', '태그3'] (최대 10개). */
export function clipHashtags(text: string): string[] {
  const tags: string[] = [];
  for (const raw of text.split(/[\s,]+/)) {
    const tag = raw.replace(/^#+/, "").trim();
    if (tag && !tags.includes(tag)) tags.push(tag);
  }
  return tags.slice(0, CLIP_LIMITS.hashtagsMax);
}
