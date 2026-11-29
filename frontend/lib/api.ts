export type Photo = {
  id: number;
  position: number;
  caption: string;
  note: string; // 올릴 때 적은 사진별 한 줄 메모
  width: number;
  height: number;
  url: string; // 얼굴 가리기를 켜면 모자이크 사진 주소(바뀌면 ?v= 가 달라진다)
  blur_faces: boolean; // 얼굴 가리기(미세 모자이크) 켬
  faces_found: number | null; // 모자이크를 만들 때 찾은 얼굴 수. 아직 안 만들었으면 null
};

export type PostStatus = "queued" | "generating" | "draft" | "failed" | "approved" | "published";

/**
 * naver: 네이버 감성(가운데 짧은 줄, 이모지, 강조 문장) · plain: 담백하게 · review: 맛집 리뷰형
 * ref:<id> 참고 글 하나 · ref:<id>,<id>,... 참고 글 여러 개(2~5개) 중 글마다 하나 · ref:auto 예전 "참고 글 돌아가며"(새로 고를 수 없음)
 */
export type DecorStyle = "naver" | "plain" | "review" | `ref:${string}`;

/** 컨셉에서 고른 참고 글 id 목록. 참고 글 컨셉이 아니거나 ref:auto면 빈 목록. */
export function refIds(style: string): number[] {
  if (!style.startsWith("ref:") || style === "ref:auto") return [];
  return style
    .slice(4)
    .split(",")
    .map(Number)
    .filter((id) => Number.isInteger(id) && id > 0);
}

/** 참고 블로그 글의 구성 뼈대(문장은 저장하지 않음). 컨셉 "ref:<id>"로 고른다. */
export type Reference = {
  id: number;
  url: string;
  title: string;
  skeleton: string;
  created_at: string;
};

/** 글·카드뉴스 주인. 다른 사람 것을 볼 때 이름을 보여 준다. */
export type Owner = { id: number; display_name: string };

/** 목록 범위: 전체(다른 사람 것은 보기만) / 내 것. others(다른 사람 것만)는 서버가 아직 받지만 화면에서는 쓰지 않는다. */
export type Scope = "all" | "mine" | "others";

const scopeQuery = (scope?: Scope) => (scope && scope !== "mine" ? `?scope=${scope}` : "");

export type Post = {
  id: number;
  status: PostStatus;
  place: string;
  impression: string;
  highlights: string;
  direction: string;
  extra_request: string; // 기타 요청(선택). AI에게 함께 전하는 자유 요청
  decor_style: DecorStyle;
  // 가게 정보(선택). 본문의 [가게정보] 자리에 정보 상자로 들어간다
  store_name: string;
  store_address: string;
  store_phone: string;
  store_hours: string;
  store_transit: string;
  store_parking: string;
  // 별점(0 = 매기지 않음, 1~5)
  rating_taste: number;
  rating_value: number;
  rating_mood: number;
  rating_access: number;
  title: string;
  body: string;
  tags: string[];
  // 처리 중인 수정 요청(없으면 빈 문자열). target이 비어 있으면 글 전체
  revision_instruction: string;
  revision_target: string;
  can_undo: boolean; // 바로 앞 버전으로 되돌릴 수 있는지
  // 참고 블로그 컨셉(ref:)으로 실제 따라 쓴 참고 글 제목. 없으면 "" (예전 응답에는 빠져 있을 수 있다)
  reference_title?: string;
  error: string;
  created_at: string;
  updated_at: string;
  photos: Photo[];
  /** 계정 기능 이전 서버에는 없다. can_edit가 false면 다른 사람 글(보기와 복사만). */
  owner?: Owner | null;
  can_edit?: boolean;
};

/** 맞춤법·표현 검토 제안 하나(docs/tasks/proofread.md). original 자리에 suggestion을 넣자는 것. */
export type ProofSuggestion = {
  id: number;
  field: "title" | "body";
  kind: "맞춤법" | "띄어쓰기" | "표현" | "추천" | string;
  original: string;
  suggestion: string;
  reason: string;
  applied: boolean;
};

export type Proofread = {
  id: number;
  post_id: number;
  status: "queued" | "running" | "done" | "failed";
  title: string; // 검토한 때의 제목·본문
  body: string;
  suggestions: ProofSuggestion[];
  error: string;
  created_at: string;
  updated_at: string;
};

export type Decor = Pick<
  Post,
  | "decor_style"
  | "store_name"
  | "store_address"
  | "store_phone"
  | "store_hours"
  | "store_transit"
  | "store_parking"
  | "rating_taste"
  | "rating_value"
  | "rating_mood"
  | "rating_access"
>;

export const EMPTY_DECOR: Decor = {
  decor_style: "naver",
  store_name: "",
  store_address: "",
  store_phone: "",
  store_hours: "",
  store_transit: "",
  store_parking: "",
  rating_taste: 0,
  rating_value: 0,
  rating_mood: 0,
  rating_access: 0,
};

/** 글에서 꾸미기 관련 값만 뽑는다. */
export const pickDecor = (post: Post): Decor =>
  Object.fromEntries(Object.keys(EMPTY_DECOR).map((key) => [key, post[key as keyof Decor]])) as Decor;

export const RATING_FIELDS = [
  ["rating_taste", "맛"],
  ["rating_value", "가성비"],
  ["rating_mood", "분위기"],
  ["rating_access", "접근성"],
] as const;

export type Memo = Pick<Post, "place" | "impression" | "highlights" | "direction" | "extra_request"> & Decor;

export type StyleSample = {
  id: number;
  title: string;
  body: string;
  created_at: string;
};

export const STATUS_LABEL: Record<PostStatus, string> = {
  queued: "대기 중",
  generating: "작성 중",
  draft: "초안",
  failed: "실패",
  approved: "승인됨",
  published: "올림 완료",
};

/** 버전 기록 목록의 한 줄(최신순). reason 예: "직접 수정 전", "다시 쓰기 전", "수정 요청 전", "되돌리기 전". */
export type VersionSummary = {
  id: number;
  reason: string;
  created_at: string;
  title: string;
  preview: string;
};

export type Version = {
  id: number;
  reason: string;
  created_at: string;
  title: string;
  body: string;
  tags: string[];
};

/** group: 화면 묶음(new 새 스타일, basic 기본 띠, classic 예전 꾸밈). 예전 백엔드나 랜덤에는 없다. */
/** 꾸밈 옮기기: free 아무 데나 / band 가로 띠라 위아래로만 / corner 가까운 모서리 / anchor 정해진 자리(anchors) 중에서 */
export type CoverMove = "free" | "band" | "corner" | "anchor";
export type CoverStyle = {
  id: string;
  label: string;
  group?: "new" | "basic" | "classic";
  move?: CoverMove;
  anchors?: string[];
};
/** 꾸밈 가운데의 0~1 비율 좌표(미리보기에서 끌어 놓은 곳) */
export type CoverPosition = { x: number; y: number };
/** style, style_label은 예전 백엔드 응답에는 없다. */
export type CoverResult = {
  url: string;
  style?: string;
  style_label?: string;
  /** 실제로 그린 꾸밈 영역 [왼, 위, 오른, 아래] 0~1 비율(끌기 손잡이 자리). 예전 백엔드면 없음 */
  box?: [number, number, number, number] | null;
  move?: CoverMove;
  anchor?: string | null;
};

/** 서버가 돌려준 오류. status로 409(다른 곳에서 먼저 고침), 401(로그인 풀림) 등을 구분한다. */
export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

export const isConflict = (e: unknown) => e instanceof ApiError && e.status === 409;

let redirectingToLogin = false;
/** 로그인이 풀려 로그인 화면으로 넘어가는 중인지. 이때는 "나가시겠어요?" 확인을 띄우지 않는다. */
export const isRedirectingToLogin = () => redirectingToLogin;

/** 글을 쓰는 프로그램(워커) 상태. alive는 마지막 신호가 30초 이내인지. */
export type WorkerStatus = {
  alive: boolean;
  state: "idle" | "working" | "paused" | "unknown";
  message: string; // paused일 때 쉬운 이유(예: Codex 로그인이 풀림)
  post_id: number | null;
  last_seen_at: string | null;
};

export type AppStatus = {
  backend: string;
  db: string;
  ai_provider: string;
  worker?: WorkerStatus; // 예전 백엔드 응답에는 없다
};

export const isWorking = (status: PostStatus) => status === "queued" || status === "generating";

export function loginDestination(): string {
  return `/login?next=${encodeURIComponent(window.location.pathname + window.location.search + window.location.hash)}`;
}

export function returnDestination(value: string | null): string {
  try {
    const url = new URL(value ?? "/", window.location.origin);
    return url.origin === window.location.origin && !url.pathname.startsWith("/login")
      ? url.pathname + url.search + url.hash : "/";
  } catch {
    return "/";
  }
}

const FIELD_LABEL: Record<string, string> = {
  title: "제목",
  body: "본문",
  tags: "태그",
  place: "장소",
  impression: "한 줄 감상",
  highlights: "강조할 점",
  direction: "글 방향",
  extra_request: "기타 요청",
  store_name: "가게 이름",
  store_address: "주소",
  store_phone: "전화번호",
  store_hours: "영업시간",
  store_transit: "찾아가는 길",
  store_parking: "주차",
  instruction: "수정 요청",
  target: "고른 부분",
  url: "주소",
  password: "비밀번호",
  username: "아이디",
  display_name: "이름",
  current_password: "현재 비밀번호",
  new_password: "새 비밀번호",
  aside_profile: "Aside 프로필",
  post_ids: "고른 글",
  caption: "캡션",
  hashtags: "해시태그",
};

/** FastAPI 검증 오류 목록([{loc, msg, type}])을 쉬운 한국어 한 줄로 바꾼다. */
function validationMessage(items: unknown[]): string {
  const lines = items.map((item) => {
    const { loc, type } = (item ?? {}) as { loc?: unknown[]; type?: string };
    const key = Array.isArray(loc) ? loc.filter((part) => typeof part === "string").at(-1) : undefined;
    const field = typeof key === "string" && FIELD_LABEL[key] ? `${FIELD_LABEL[key]}: ` : "";
    if (type?.endsWith("too_long")) return `${field}입력한 내용이 너무 길어요.`;
    if (type?.endsWith("too_short")) return `${field}입력한 내용이 너무 짧아요.`;
    if (type === "missing") return `${field}빠진 입력이 있어요.`;
    return `${field}입력한 내용을 확인해 주세요.`;
  });
  return [...new Set(lines)].join(" ") || "입력한 내용을 확인해 주세요.";
}

const CONNECT_FAILED = "서버에 연결할 수 없습니다.";

/** 실패한 응답을 ApiError로 바꾼다. 401이면 로그인 화면으로 보낸다(fetch, XMLHttpRequest 공용). */
function failure(path: string, status: number, text: string): ApiError {
  if (status === 401 && path !== "/login" && typeof window !== "undefined") {
    redirectingToLogin = true;
    // 화면이 편집 내용을 임시 보관할 수 있게 알린다(글 화면, 새 글 화면이 듣는다)
    window.dispatchEvent(new Event("blog-auto:logged-out"));
    window.location.replace(loginDestination());
  }
  let detail = `요청 실패 (${status})`;
  if (status === 413) detail = "보내는 사진 용량이 너무 커요. 사진 수를 줄여서 다시 올려 주세요.";
  else if (status === 502 || status === 503 || status === 504) detail = "서버가 잠시 응답하지 않아요. 잠시 뒤 다시 해 주세요.";
  try {
    const data = JSON.parse(text);
    if (typeof data.detail === "string") detail = data.detail;
    else if (Array.isArray(data.detail)) detail = validationMessage(data.detail);
  } catch {
    // 본문이 JSON이 아니면 기본 메시지를 쓴다
  }
  return new ApiError(detail, status);
}

/**
 * 파일 올리기. fetch는 올리는 진행률을 알려 주지 않아서 XMLHttpRequest를 쓴다.
 * onProgress는 0~1(보낸 양 / 전체). 오류 처리는 request와 같다.
 */
function upload<T>(path: string, form: FormData, onProgress?: (ratio: number) => void): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api${path}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress?.(event.loaded / event.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(xhr.status === 204 || !xhr.responseText ? (undefined as T) : (JSON.parse(xhr.responseText) as T));
        } catch {
          reject(new ApiError("서버 응답을 읽지 못했어요.", xhr.status));
        }
      } else {
        reject(failure(path, xhr.status, xhr.responseText));
      }
    };
    xhr.onerror = () => reject(new ApiError(CONNECT_FAILED, 0));
    xhr.onabort = () => reject(new ApiError(CONNECT_FAILED, 0));
    xhr.send(form);
  });
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, init);
  } catch {
    throw new ApiError(CONNECT_FAILED, 0);
  }
  if (!res.ok) {
    let text = "";
    try {
      text = await res.text();
    } catch {
      // 본문을 못 읽으면 기본 메시지를 쓴다
    }
    throw failure(path, res.status, text);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: body === undefined ? undefined : { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const api = {
  /** 대표 이미지 만들기. style 기본 "random", previous_style은 직전에 나온 스타일(다른 스타일로 다시 만들 때). */
  createCover: (
    id: number,
    body: {
      photo_ids: number[];
      title: string;
      subtitle: string;
      style?: string;
      previous_style?: string;
      seed?: number;
      /** 사진 배치·자르기 무작위 값(없으면 seed) */
      photo_seed?: number;
      /** 랜덤 스타일 고르기·꾸밈 색·변형 무작위 값(없으면 seed) */
      decor_seed?: number;
      position?: CoverPosition | null;
      anchor?: string | null;
    },
  ) => request<CoverResult>(`/posts/${id}/cover`, json("POST", body)),
  /**
   * 글 사진과 기기에서 새로 고른 사진을 섞어 대표 이미지 만들기. slots는 칸 순서대로 "p<사진 id>" 또는 "e<extra 번호>".
   * 새 사진은 글 사진에 더해지지 않고 이번 만들기에만 쓰인다(다시 만들 때 같은 파일을 다시 보낸다).
   */
  createCoverWithPhotos: (
    id: number,
    body: {
      slots: string[];
      extra: { file: File; blur: boolean }[];
      title: string;
      subtitle: string;
      style?: string;
      previous_style?: string;
      seed?: number;
      /** 사진 배치·자르기 무작위 값(없으면 seed) */
      photo_seed?: number;
      /** 랜덤 스타일 고르기·꾸밈 색·변형 무작위 값(없으면 seed) */
      decor_seed?: number;
      position?: CoverPosition | null;
      anchor?: string | null;
    },
  ) => {
    const form = new FormData();
    form.append("slots", body.slots.join(","));
    for (const item of body.extra) {
      form.append("extra", item.file, item.file.name);
      form.append("extra_blur", item.blur ? "1" : "0");
    }
    form.append("title", body.title);
    form.append("subtitle", body.subtitle);
    if (body.style) form.append("style", body.style);
    if (body.previous_style) form.append("previous_style", body.previous_style);
    if (body.seed !== undefined) form.append("seed", String(body.seed));
    if (body.photo_seed !== undefined) form.append("photo_seed", String(body.photo_seed));
    if (body.decor_seed !== undefined) form.append("decor_seed", String(body.decor_seed));
    if (body.position) {
      form.append("position_x", String(body.position.x));
      form.append("position_y", String(body.position.y));
    }
    if (body.anchor) form.append("anchor", body.anchor);
    return upload<CoverResult>(`/posts/${id}/cover/with-photos`, form);
  },
  /** 대표 이미지 꾸밈 스타일 목록. 맨 앞은 {id:"random", label:"랜덤"}. 못 읽으면 빈 목록(예전 백엔드). */
  coverStyles: async (): Promise<CoverStyle[]> => {
    try {
      const styles = await request<CoverStyle[]>("/cover/styles");
      return Array.isArray(styles) ? styles : [];
    } catch {
      return [];
    }
  },
  session: () => request<Session>("/session", { cache: "no-store" }),
  login: (username: string, password: string) => request<void>("/login", json("POST", { username, password })),
  logout: () => request<void>("/logout", json("POST")),
  status: () => request<AppStatus>("/status", { cache: "no-store" }),
  /** 워커 상태. 못 읽으면 null(화면에는 아무것도 안 보인다). */
  workerStatus: async (): Promise<WorkerStatus | null> => {
    try {
      return (await request<AppStatus>("/status", { cache: "no-store" })).worker ?? null;
    } catch {
      return null;
    }
  },
  /** scope 기본은 내 글. others는 다른 사람 글(보기만). */
  listPosts: (scope?: Scope) => request<Post[]>(`/posts${scopeQuery(scope)}`),
  getPost: (id: number) => request<Post>(`/posts/${id}`),
  /** onProgress를 주면 올리는 진행률(0~1)을 알려 준다. */
  createPost: (form: FormData, onProgress?: (ratio: number) => void) => upload<Post>("/posts", form, onProgress),
  /** base는 화면에 있는 글의 updated_at 그대로. 서버 글이 그사이 바뀌었으면 409. */
  updatePost: (id: number, changes: { title?: string; body?: string; tags?: string[] }, base?: string) =>
    request<Post>(`/posts/${id}`, json("PATCH", { ...changes, base_updated_at: base })),
  regenerate: (id: number, memo?: Partial<Memo>, base?: string) =>
    request<Post>(`/posts/${id}/regenerate`, json("POST", { ...(memo ?? {}), base_updated_at: base })),
  revise: (id: number, instruction: string, target = "", base?: string) =>
    request<Post>(`/posts/${id}/revise`, json("POST", { instruction, target, base_updated_at: base })),
  /** 사진 얼굴 가리기 켜고 끄기. 켜면 서버가 그때 모자이크를 만든다. */
  setPhotoBlur: (id: number, photoId: number, blurFaces: boolean) =>
    request<Photo>(`/posts/${id}/photos/${photoId}`, json("PATCH", { blur_faces: blurFaces })),
  undo: (id: number) => request<Post>(`/posts/${id}/undo`, json("POST")),
  /** 맞춤법·표현 검토: 마지막 결과(없으면 null), 맡기기, 고른 제안 반영. */
  getProofread: (id: number) => request<Proofread | null>(`/posts/${id}/proofread`, { cache: "no-store" }),
  startProofread: (id: number) => request<Proofread>(`/posts/${id}/proofread`, json("POST")),
  applyProofread: (id: number, ids: number[], base?: string) =>
    request<Post>(`/posts/${id}/proofread/apply`, json("POST", { ids, base_updated_at: base })),
  listVersions: (id: number) => request<VersionSummary[]>(`/posts/${id}/versions`, { cache: "no-store" }),
  getVersion: (id: number, vid: number) => request<Version>(`/posts/${id}/versions/${vid}`, { cache: "no-store" }),
  restoreVersion: (id: number, vid: number, base?: string) =>
    request<Post>(`/posts/${id}/versions/${vid}/restore`, json("POST", { base_updated_at: base })),
  approve: (id: number) => request<Post>(`/posts/${id}/approve`, json("POST")),
  unapprove: (id: number) => request<Post>(`/posts/${id}/unapprove`, json("POST")),
  markPublished: (id: number) => request<Post>(`/posts/${id}/published`, json("POST")),
  unpublish: (id: number) => request<Post>(`/posts/${id}/unpublish`, json("POST")),
  cancel: (id: number) => request<Post>(`/posts/${id}/cancel`, json("POST")),
  deletePost: (id: number) => request<void>(`/posts/${id}`, json("DELETE")),
  listReferences: () => request<Reference[]>("/references"),
  createReference: (url: string) => request<Reference>("/references", json("POST", { url })),
  deleteReference: (id: number) => request<void>(`/references/${id}`, json("DELETE")),
  listStyleSamples: () => request<StyleSample[]>("/style-samples"),
  createStyleSample: (sample: { title: string; body: string }) =>
    request<StyleSample>("/style-samples", json("POST", sample)),
  deleteStyleSample: (id: number) => request<void>(`/style-samples/${id}`, json("DELETE")),
};

/* ───────── 인스타 카드뉴스 모음 ───────── */

export type CollectionStatus = "queued" | "generating" | "draft" | "published" | "failed";

export const COLLECTION_STATUS_LABEL: Record<CollectionStatus, string> = {
  queued: "대기 중",
  generating: "작성 중",
  draft: "완성",
  published: "올림 완료",
  failed: "실패",
};

export const isCollectionWorking = (status: CollectionStatus) => status === "queued" || status === "generating";

/** 카드에 들어가는 문구. 가게 이름, 별점, 동네는 여기 없고 그 글에서 가져와 그린다. */
export type CollectionCards = {
  cover: { kicker: string; title: string; subtitle: string };
  /** menu_labels: 메뉴 사진 이름표(메뉴 사진 순서와 짝, 최대 3개). 없으면 서버가 사진별 메모를 쓴다. */
  items: { post_id: number; line: string; menu: string; menu_labels?: string[] }[];
  outro: { line: string; show: boolean };
};

/** 카드 문구 글자 수 기준(넘으면 카드에서 작아지거나 잘릴 수 있다). */
export const CARD_LIMITS = { kicker: 12, title: 16, subtitle: 24, line: 24, menu: 20, outro: 24, menu_label: 12 } as const;

/** 가게마다 고를 수 있는 메뉴 사진 수. */
export const MAX_MENU_PHOTOS = 3;

export type CollectionItem = {
  post_id: number;
  position: number;
  photo_id: number | null; // 카드에 쓸 사진. 비면 그 글의 첫 사진
  extra_photo_ids?: number[]; // 메뉴 사진(최대 3장, 메인과 다른 사진, 고른 순서). 예전 서버면 없음
  store_name: string;
  place: string;
  rating_taste: number;
  store_address: string;
  photos: { id: number; url: string; note?: string }[]; // note: 사진별 메모
};

export type Collection = {
  id: number;
  title: string;
  issue?: number | null; // 회차 번호. 비면 카드에 안 찍힘
  status: CollectionStatus;
  error: string;
  cards: Partial<CollectionCards>; // 문구를 만들기 전에는 {}
  caption: string;
  hashtags: string[];
  card_style: string;
  /** 마지막으로 만든 카드 장수(서버가 셈). 0이면 카드 없음. */
  cards_count?: number;
  /** 카드를 만든 뒤 카드에 그리는 내용이 바뀜(어느 기기에서 고쳤든). true면 올림 완료가 막힌다. */
  cards_stale?: boolean;
  /** false면 서명 없이 예전에 만든 카드라 바뀌었는지 알 수 없음. */
  cards_signed?: boolean;
  cards_rendered_at?: string | null;
  created_at: string;
  updated_at: string;
  items: CollectionItem[];
  /** 계정 기능 이전 서버에는 없다. can_edit가 false면 다른 사람 카드뉴스(보기와 저장·복사만). */
  owner?: Owner | null;
  can_edit?: boolean;
};

export type CardStyle = { id: string; label: string };
export type RenderedCard = { index: number; kind: "cover" | "item" | "outro"; url: string };
export type RenderResult = { cards: RenderedCard[]; style: string; style_label: string };

/** 모음으로 묶을 수 있는 글: 사진이 있고 가게 이름이나 장소가 적혀 있다. */
export const canCollect = (post: Post) => post.photos.length > 0 && Boolean(post.store_name.trim() || post.place.trim());

export const MAX_COLLECTION_ITEMS = 8;

export const isNotFound = (e: unknown) => e instanceof ApiError && e.status === 404;

export const collectionApi = {
  list: (scope?: Scope) => request<Collection[]>(`/collections${scopeQuery(scope)}`, { cache: "no-store" }),
  get: (id: number) => request<Collection>(`/collections/${id}`, { cache: "no-store" }),
  create: (title: string, postIds: number[]) =>
    request<Collection>("/collections", json("POST", { title, post_ids: postIds })),
  /** base는 화면에 있는 모음의 updated_at 그대로. 서버 쪽이 그사이 바뀌었으면 409. items는 새 순서. */
  update: (
    id: number,
    changes: {
      title?: string;
      cards?: CollectionCards;
      caption?: string;
      hashtags?: string[];
      items?: { post_id: number; photo_id: number | null; extra_photo_ids?: number[] }[];
      issue?: number | null;
    },
    base?: string,
  ) => request<Collection>(`/collections/${id}`, json("PATCH", { ...changes, base_updated_at: base })),
  regenerate: (id: number, base?: string) =>
    request<Collection>(`/collections/${id}/regenerate`, json("POST", { base_updated_at: base })),
  cancel: (id: number) => request<Collection>(`/collections/${id}/cancel`, json("POST")),
  /** AI 없이 직접 쓰기: 대기·작성 중·실패 모음을 초안으로(문구가 없으면 빈 문구). */
  manual: (id: number) => request<Collection>(`/collections/${id}/manual`, json("POST")),
  /** 인스타에 올렸다고 표시. 완성 + 카드 1장 이상일 때만(아니면 409). 올린 뒤에는 편집·카드 만들기가 막힌다. */
  publish: (id: number) => request<Collection>(`/collections/${id}/publish`, json("POST")),
  /** 올림 취소: 다시 완성(편집 가능) 상태로. */
  unpublish: (id: number) => request<Collection>(`/collections/${id}/unpublish`, json("POST")),
  remove: (id: number) => request<void>(`/collections/${id}`, json("DELETE")),
  render: (id: number, body: { style: string; previous_style?: string; seed?: number | null }) =>
    request<RenderResult>(`/collections/${id}/render`, json("POST", { previous_style: "", seed: null, ...body })),
  cardUrl: (id: number, index: number, version = "") =>
    `/api/collections/${id}/cards/${index}${version ? `?v=${encodeURIComponent(version)}` : ""}`,
  /** 카드 꾸밈 스타일 목록. 맨 앞은 {id:"random", label:"랜덤"}. 못 읽으면 빈 목록. */
  styles: async (): Promise<CardStyle[]> => {
    try {
      const styles = await request<CardStyle[]>("/cards/styles");
      return Array.isArray(styles) ? styles : [];
    } catch {
      return [];
    }
  },
};

/* ───────── 인스타 브랜드 설정 ───────── */

/** 모든 카드뉴스에 공통으로 들어가는 것. 한 벌만 있다. */
export type InstaBrand = {
  handle: string; // "@이름" 형식. 비면 카드에 안 찍힘
  accent: string; // "#RRGGBB"
  default_style: string; // /api/cards/styles의 id (random 제외)
  next_issue: number; // 다음 모음에 붙을 회차
  fixed_hashtags: string[]; // # 없이
  caption_footer: string;
};

export const BRAND_DEFAULTS: InstaBrand = {
  handle: "",
  accent: "#F5BA28",
  default_style: "magazine",
  next_issue: 1,
  fixed_hashtags: [],
  caption_footer: "",
};

export const brandApi = {
  /** 서버가 아직 브랜드 설정을 모르면(404) null. */
  get: async (): Promise<InstaBrand | null> => {
    try {
      return { ...BRAND_DEFAULTS, ...(await request<InstaBrand>("/insta/brand", { cache: "no-store" })) };
    } catch (e) {
      if (isNotFound(e)) return null;
      throw e;
    }
  },
  save: (brand: InstaBrand) => request<InstaBrand>("/insta/brand", json("PUT", brand)),
};

/** 해시태그 글자("#a #b, c")와 목록(["a","b","c"]) 사이 변환. 모음 화면과 브랜드 설정이 같이 쓴다. */
export const hashtagsToText = (tags: string[]) => tags.map((tag) => `#${tag}`).join(" ");
export const textToHashtags = (text: string) => [
  ...new Set(
    text
      .split(/[\s,#]+/)
      .map((tag) => tag.trim())
      .filter(Boolean),
  ),
];

/* ───────── 체험단 ───────── */

/**
 * new AI 후보 → (planned 예전 '신청 대상', 후보와 같이 다룬다) → applying 신청 진행 중(에이전트 신청 중·결과 확인 전)
 * → applied 신청함 / failed 신청 실패 → selected 선정 / not_selected 미선정 → received 받음 → posted 후기 씀(무신사 후기 또는 블로그 글).
 * skipped 관심 없음(후보에서 뺀 것. 목록 기본값에서 빠지고 다음 고르기에서 제외).
 */
export type TrialStatus =
  | "new"
  | "planned"
  | "applying"
  | "applied"
  | "failed"
  | "selected"
  | "not_selected"
  | "received"
  | "posted"
  | "skipped";

export const TRIAL_STATUS_LABEL: Record<TrialStatus, string> = {
  new: "AI Pick",
  planned: "AI Pick",
  applying: "신청 진행·확인 중",
  applied: "신청완료",
  failed: "신청 실패",
  selected: "선정",
  not_selected: "미선정",
  received: "받음",
  posted: "후기 씀",
  skipped: "관심 없음",
};

/** 에이전트가 신청에 넣을 수 있는 상태(서버 규칙과 같게). */
/**
 * 고르기 결과 한 줄: '신규 N건 중 M건 골랐어요 · 전체 X건 중 Y건'. 첫 기록은 '처음 기록 · 전체 X건 중 Y건 골랐어요'.
 * 신규 수를 세지 않은 예전 고르기는 null(예전 문구를 쓴다).
 */
export function pickSummaryLine(result: TrialPick["result"] | undefined): string | null {
  if (!result || typeof result.added_new !== "number" || typeof result.added !== "number") return null;
  const total = typeof result.scanned === "number" ? `전체 ${result.scanned}건 중 ${result.added}건` : `후보 ${result.added}건`;
  if (result.baseline) return `처음 기록 · ${total} 골랐어요`;
  return `신규 ${result.new ?? 0}건 중 ${result.added_new}건 골랐어요 · ${total}`;
}

export const TRIAL_APPLICABLE: TrialStatus[] = ["new", "planned", "failed"];

/** 신청 마감(apply_end)이 지났는지. 서버 can_apply와 같은 기준(마감 시각 <= 지금). 마감을 모르면 false. */
export function isApplyClosed(t: Pick<Trial, "apply_end">, now: number = Date.now()): boolean {
  if (!t.apply_end) return false;
  const end = Date.parse(t.apply_end);
  return !Number.isNaN(end) && end <= now;
}

/** 체크해서 신청을 맡길 수 있는 후보인지(신청 전 상태이고 마감 전). */
export function canSelectTrial(t: Pick<Trial, "status" | "apply_end">, now: number = Date.now()): boolean {
  return TRIAL_APPLICABLE.includes(t.status) && !isApplyClosed(t, now);
}

export type Trial = {
  id: number;
  source: string; // "musinsa"(무신사 체험단). 예전에 링크로 넣은 것은 "manual"
  source_key: string;
  url: string;
  title: string;
  brand: string;
  image_url: string; // 외부 이미지 주소. 비면 ""
  option_hint: string;
  apply_start: string | null;
  apply_end: string | null;
  announce_at: string | null;
  status: TrialStatus;
  options: string; // 신청할 때 고를 옵션과 우선순위(AI가 제안, 사용자가 고칠 수 있음). 비면 신청할 수 없다
  note: string;
  last_error: string;
  applied_at: string | null;
  post_id: number | null;
  /** 이 후보를 고른 AI 고르기 작업과 고른 이유. 0020 이전 서버에는 없다. */
  pick_id?: number | null;
  pick_reason?: string;
  /**
   * 마지막 신청 결과(에이전트가 보고한 것). 결과가 없거나 예전 서버면 비어 있다.
   * status: applied 신청함 / already 이미 신청 / failed / skipped / blocked / unknown
   * detail: 신청함이면 옵션·동의·패널티 요약, 멈춤이면 이유. session: Aside 세션 id.
   */
  last_result_status?: string | null;
  last_result_detail?: string | null;
  last_result_session?: string | null;
  last_result_at?: string | null;
  created_at: string;
  updated_at: string;
  days_left: number | null; // 마감까지 남은 날. 오늘 마감 0, 지났으면 음수, 모르면 null
  /**
   * 아래는 0022(발표일·결과 확인·선정 이후) 서버부터. 예전 서버에는 없다(undefined).
   * announce_days_left: 발표일까지 남은 날(오늘 0, 지났으면 음수, 모르면 null).
   * received_at: '받음'으로 표시한 때. review_due: 후기 마감(받은 날 + 10일), review_days_left: 후기 마감까지 남은 날.
   * result_checked_at/result_note: 결과 확인(무신사 응모 내역 읽기) 때 본 시각과 문구.
   */
  announce_days_left?: number | null;
  received_at?: string | null;
  review_due?: string | null;
  review_days_left?: number | null;
  result_checked_at?: string | null;
  result_note?: string;
  /** 연결된 블로그 글. */
  post?: { id: number; title: string; status: PostStatus } | null;
  /**
   * 0033부터(docs/tasks/musinsa-trial-review.md). review_due_at: 무신사 당첨 카드에 보인 후기 마감(결과 확인이 채움).
   * 있으면 review_due·review_days_left도 이 날짜 기준. review: 이 체험단에 연결된 무신사 후기(가장 최근 것).
   */
  review_due_at?: string | null;
  review?: { id: number; status: ReviewStatus } | null;
};

/** 체험단 수정(PATCH). received_at은 "YYYY-MM-DD"도 된다. post_id null이면 글 연결을 뗀다. */
export type TrialChanges = {
  title?: string;
  options?: string;
  note?: string;
  status?: TrialStatus;
  received_at?: string | null;
  post_id?: number | null;
};

export type TrialCheckStatus = "queued" | "running" | "done" | "failed" | "cancelled";

/** incremental: 발표 난 것만. sync: 개수가 다른 탭만 차이만큼(차이만 맞추기). full: 세 탭 끝까지(전체 다시 맞추기·처음 가져오기). */
export type TrialCheckMode = "incremental" | "sync" | "full";

/** 결과 확인 작업: Aside가 그 계정의 무신사 체험단 응모 내역을 읽기만 해서 당첨/미당첨을 반영한다. */
export type TrialCheck = {
  id: number;
  status: TrialCheckStatus;
  trigger: "manual" | "daily";
  message: string;
  /** 응모 내역에서 읽은 줄 수 */
  found: number;
  /** 상태를 바꾼 체험단 수 */
  updated: number;
  /** 결과 요약(서버가 주면 쓴다. 없으면 found/updated/message만 보인다). */
  selected?: number;
  not_selected?: number;
  unmatched?: number;
  /** 결과 요약. musinsa_counts(무신사 응모 내역 탭 숫자)·app_counts(앱에서 같은 묶음으로 센 수), "전체" 등. */
  result?: {
    mode?: TrialCheckMode;
    /** sync: 연결기가 실제로 읽은 방식("sync" = 차이만, "full" = 예전 연결기가 세 탭을 다 읽음). */
    read_mode?: "sync" | "full";
    /** sync: 무신사에서 못 본 앱 카드(앱에만 있음, 자동으로 바꾸지 않음). */
    not_seen?: { id: number; history_id: string }[];
    musinsa_counts?: Record<string, number>;
    app_counts?: Record<string, number>;
    /** incremental: 발표일이 지났는데 당첨·종료 탭에서 못 찾은 대상 번호(다음 확인에서 다시 찾음). */
    missing_ids?: number[];
  };
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
};

export type TrialCheckState = {
  /** 마지막 확인 작업(없으면 null). */
  check: TrialCheck | null;
  has_aside_profile: boolean;
  /** 다음 하루 한 번 자동 확인 예정 시각(자동 확인 꺼짐·대상 없음이면 null). */
  next_daily_at: string | null;
  /** 이 계정의 무신사 체험단 기록 수. 0이면 [무신사 신청 내역 가져오기](full)를 보인다. 예전 서버에는 없다. */
  trial_count?: number;
  /** PC 연결기 상태(고르기 상태와 같은 모양, 서버가 주면). */
  enabled?: boolean;
  connected?: boolean;
};

/** 무신사 로그인 상태(service_logins)와 마지막 [다시 로그인했어요] 확인 작업(docs/tasks/login-state.md). */
export type TrialLoginCheckState = {
  state: "ok" | "lost" | "unknown";
  detail: string;
  changed_at: string | null;
  /** 마지막 로그인 확인 작업(trigger "login"). 없으면 null. */
  check: TrialCheck | null;
  connected: boolean;
  has_aside_profile: boolean;
  /** 무신사 보안 확인(사람인지 확인)에 막혀 자동 결과 확인·고르기를 쉬는 중인지. 예전 서버에는 없다. */
  challenge_blocked?: boolean;
  /** 막힘이 시작된 때. */
  challenge_since?: string | null;
};

export const isCheckActive = (check: TrialCheck | null | undefined) =>
  Boolean(check && (check.status === "queued" || check.status === "running"));

export type TrialSettings = {
  /** 에이전트가 신청할 때 필수 동의 대행(기본 꺼짐). */
  apply_consent?: boolean;
  /** 배송 요청사항 선택 칸에서 고를 문구(1~100자, 기본 "문 앞에 놔주세요"). */
  delivery_request?: string;
  /**
   * 옵션 고르는 기준(계정별, 최대 2000자). 있으면 옵션이 빈 후보도 AI가 이 기준으로 옵션을 정해 신청한다.
   * 예전 서버에는 없다(undefined).
   */
  option_criteria?: string;
  /** 하루 한 번 결과 자동 확인(기본 켜짐). 예전 서버에는 없다(undefined). */
  auto_check?: boolean;
  /**
   * 제외 조건(계정별, 최대 1000자). AI 고르기에서 빼고, 쉼표·줄바꿈으로 나눈 낱말이 상품명·브랜드에 있으면 앱이 한 번 더 거른다.
   * 예전 서버에는 없다(undefined).
   */
  exclude_criteria?: string;
  /** 하루 한 번 자동 고르기(매일 체험단 소식, 기본 켜짐). 예전 서버에는 없다(undefined). */
  auto_pick?: boolean;
  /** 자동 고르기 취향 문구(비우면 최근 취향 문구, 최대 2000자). 예전 서버에는 없다(undefined). */
  auto_pick_prompt?: string;
};

/** 매일 체험단 소식의 하루(한국 날짜). */
export type TrialDailyDay = {
  /** YYYY-MM-DD(한국 날짜) */
  date: string;
  /** 그날 처음 본 체험단 수. baseline 날은 '열려 있던 수'. */
  new: number;
  /** 그날 만든 고르기(수동·자동)로 앱에 추가된 후보 수. */
  picked: number;
  /** 그날 고른 후보 중 신규(그 고르기에서 처음 본 것) 수. 센 고르기가 없으면(예전 고르기) null. 예전 서버에는 없다. */
  picked_new?: number | null;
  /** '새로'의 기준: "어제 이후" 또는 "마지막 고르기(M/D) 이후". 앞선 기록이 없으면 "". 예전 서버는 없음. */
  since?: string;
  /** 그날 고르기들이 훑은 체험단 수 최대값(모르면 null). */
  scanned: number | null;
  /** 기록을 처음 시작한 날(새로 올라온 수로 보지 않는다). */
  baseline: boolean;
  /** 그날 본 번호를 기록한 고르기가 있는지. false면 new는 '기록 전'(0이 아님). 예전 서버에는 없다. */
  recorded?: boolean;
  pick_ids: number[];
  status: "done" | "running" | "queued" | "failed" | "none";
  message: string;
};

export type TrialDaily = {
  auto_pick: boolean;
  /** 자동 고르기 취향 문구 출처: 설정 / 최근 문구 / 없음 */
  prompt_source: "setting" | "recent" | "none";
  has_aside_profile: boolean;
  daily_pick_hour: number;
  /** 다음 자동 고르기 시각(지났으면 PC가 켜지는 대로). 자동 고르기를 안 하면 null. */
  next_daily_at: string | null;
  /** next_daily_at이 실패한 자동 고르기를 1시간 뒤 한 번 더 하는 시각인지. 예전 서버에는 없다. */
  next_daily_retry?: boolean;
  /** 무신사 로그인이 풀려 자동 고르기를 멈췄는지(service_logins). 예전 서버에는 없다. */
  login_lost?: boolean;
  /** 무신사 보안 확인에 막혀 자동 고르기를 쉬는 중인지. 예전 서버에는 없다. */
  challenge_blocked?: boolean;
  challenge_since?: string | null;
  no_prompt_message: string;
  today: TrialDailyDay;
  /** 오늘부터 과거로 */
  days: TrialDailyDay[];
};

/** 옵션 고르는 기준이 적혀 있는지. */
export const hasOptionCriteria = (settings: TrialSettings | null | undefined) => Boolean(settings?.option_criteria?.trim());

export type TrialPickStatus = "queued" | "running" | "done" | "failed" | "cancelled";

export type TrialPick = {
  id: number;
  prompt: string;
  max_count: number;
  status: TrialPickStatus;
  /** manual(버튼) / daily(하루 한 번 자동). 예전 서버에는 없다. */
  trigger?: "manual" | "daily";
  message: string;
  result: {
    added?: number; excluded?: number; duplicates?: number; invalid?: number; over?: number; scanned?: number; new?: number;
    /** 추가한 후보 중 이번 고르기에서 처음 본(신규) 수. 예전 고르기·본 번호를 안 보낸 연결기에는 없다. */
    added_new?: number;
    /** 이 계정의 첫 기록(모두 처음 본 것이라 신규 비교가 무의미). */
    baseline?: boolean;
  };
  aside_session: string;
  claimed_at: string | null;
  created_at: string;
  updated_at: string;
};

export type TrialPickState = {
  enabled: boolean;
  connected: boolean;
  pick: TrialPick | null;
  /** 최근에 쓴 취향 문구(앞이 최근, 최대 8개). */
  recent_prompts: string[];
  max_count: number;
};

export const isPickActive = (pick: TrialPick | null | undefined) =>
  Boolean(pick && (pick.status === "queued" || pick.status === "running"));

export const trialApi = {
  agentStatus: () => request<TrialAgentStatus>("/trials/executions", { cache: "no-store" }),
  startAgent: (body: { ids: number[]; request_id: string; delay_min_seconds: number; delay_max_seconds: number; pilot_confirmed: boolean }) =>
    request<TrialExecution>("/trials/executions", json("POST", body)),
  cancelAgent: (id: string) => request<TrialExecution>(`/trials/executions/${id}/cancel`, json("POST", {})),
  /**
   * 멈춘 작업의 남은 상품(pending)과 다시 시도로 고른 항목(retry_ids)으로 새 작업을 만든다.
   * 설정(동의 대행·배송·옵션 기준)은 지금 값, 대기 시간은 예전 작업 값. 확인 필요 작업은 서버가 먼저 닫는다.
   */
  resumeExecution: (jobId: string, body: { request_id: string; retry_ids: number[]; pilot_confirmed: boolean }) =>
    request<TrialExecution>(`/trials/executions/${jobId}/resume`, json("POST", body)),
  /** AI 고르기: Aside가 취향 문구로 후보를 고른다(신청하지 않음). 진행 중이면 409, PC 연결이 없으면 503. */
  startPick: (body: { prompt: string; max_count: number }) => request<TrialPick>("/trials/picks", json("POST", body)),
  pickState: () => request<TrialPickState>("/trials/picks/current", { cache: "no-store" }),
  cancelPick: (id: number) => request<TrialPick>(`/trials/picks/${id}/cancel`, json("POST", {})),
  /** 최근 취향 문구 기록 하나 지우기(문구 그대로). 남은 기록을 돌려준다. 없는 문구여도 200. */
  deleteRecentPrompt: (prompt: string) =>
    request<{ recent_prompts: string[] }>("/trials/picks/recent-prompts", json("DELETE", { prompt })),
  /** statuses를 비우면 관심 없음(skipped)을 뺀 전부. */
  listTrials: (statuses?: TrialStatus[]) =>
    request<Trial[]>(`/trials${statuses?.length ? `?status=${statuses.join(",")}` : ""}`, { cache: "no-store" }),
  updateTrial: (id: number, changes: TrialChanges) => request<Trial>(`/trials/${id}`, json("PATCH", changes)),
  deleteTrial: (id: number) => request<void>(`/trials/${id}`, json("DELETE")),
  /** 후보 목록 비우기: 신청 전 후보(new, planned)를 모두 지운다. 관심 없음과 신청 기록은 남는다. */
  clearTrials: () => request<{ deleted: number; kept: number }>("/trials/clear", json("POST")),
  /** 결과 확인 전(applying) 상품을 사용자가 확인하고 기록: ok면 신청함, 아니면 신청 실패(+이유). */
  markTrialResult: (id: number, ok: boolean, error = "") =>
    request<Trial>(`/trials/${id}/result`, json("POST", ok ? { ok } : { ok, error })),
  getTrialSettings: () => request<TrialSettings>("/trials/settings", { cache: "no-store" }),
  saveTrialSettings: (changes: {
    apply_consent?: boolean;
    delivery_request?: string;
    option_criteria?: string;
    exclude_criteria?: string;
    auto_check?: boolean;
    auto_pick?: boolean;
    auto_pick_prompt?: string;
  }) => request<TrialSettings>("/trials/settings", json("PUT", changes)),
  /** 매일 체험단 소식(최근 days일, 기본 7). */
  daily: (days = 7) => request<TrialDaily>(`/trials/daily?days=${days}`, { cache: "no-store" }),
  /** 결과 확인 시작. 진행 중이거나 Aside 프로필이 없으면 409. */
  /**
   * 결과 확인 시작. incremental(기본): 발표 지난 신청만, 당첨·종료 탭만 읽음(대상이 없으면 409 "발표가 지난 신청이 없어요…").
   * full: 세 탭 끝까지(무신사/앱 개수가 다를 때 전체 다시 맞추기).
   */
  startCheck: (mode: TrialCheckMode = "incremental") =>
    request<TrialCheck>("/trials/checks", json("POST", { mode })),
  checkState: () => request<TrialCheckState>("/trials/checks/current", { cache: "no-store" }),
  cancelCheck: (id: number) => request<TrialCheck>(`/trials/checks/${id}/cancel`, json("POST", {})),
  /** 무신사 로그인 상태와 마지막 로그인 확인 작업. */
  loginCheckState: () => request<TrialLoginCheckState>("/trials/checks/login", { cache: "no-store" }),
  /** [다시 로그인했어요]: Aside가 무신사 로그인만 확인한다(읽기만). 이미 확인 중이면 그 작업. */
  requestLoginCheck: () => request<TrialCheck>("/trials/checks/login", json("POST", {})),
};

export type TrialExecution = {
  id: string;
  status: "queued" | "starting" | "running" | "needs_review" | "completed" | "cancelled" | "preflight_failed";
  cancel_requested: boolean;
  message: string;
  updated_at: string;
  delay_min_seconds: number;
  delay_max_seconds: number;
  /** 작업을 만들 때 설정에서 복사한 값. */
  apply_consent?: boolean;
  delivery_request?: string;
  items: { trial_id: number; title: string; option: string; status: string; detail: string; evidence: string }[];
  /** 아직 신청하지 않은(pending) 항목 수. 예전 서버에는 없다(undefined). */
  remaining?: number;
  /** 다시 시도할 수 있는 항목(결과 미확인·접근 제한·실패). 예전 서버에는 없다(undefined). */
  retryable?: TrialRetryable[];
};
export type TrialRetryable = { trial_id: number; title: string; status: "unknown" | "blocked" | "failed"; detail: string };
/** 남은 상품을 이어서 신청할 수 있는 작업 상태. */
export const RESUMABLE_STATUSES: TrialExecution["status"][] = ["needs_review", "cancelled", "completed", "preflight_failed"];
export type TrialAgentStatus = {
  enabled: boolean;
  /** 웹에서 Aside로 실제 신청(서버 설정 TRIAL_WEB_APPLY). 2026-11-25 무신사 신청이 앱 전용이 돼 기본 false. 예전 서버는 없음 */
  web_apply?: boolean;
  connected: boolean;
  execution: TrialExecution | null;
  max_items: number;
};

/* ───────── 계정 ───────── */

export type SessionUser = {
  id: number;
  username: string;
  display_name: string;
  is_admin: boolean;
  /** 체험단 신청·고르기에 쓸 Aside 브라우저 프로필이 연결됐는지. */
  has_aside_profile: boolean;
  /** 이 계정의 알림 받을 메일(비면 공용 주소). */
  notify_email?: string;
};

/**
 * locked: 로그인이 필요한 서버인지(false면 잠금 해제 개발 모드). setup_required: 계정이 하나도 없어 첫 관리자를 만들어야 함.
 * user: 로그인한 계정(계정 기능 이전 서버에는 없다).
 */
export type Session = { authenticated: boolean; locked?: boolean; setup_required?: boolean; user?: SessionUser | null };

/** 관리자 화면의 사용자 한 명. */
export type AdminUser = {
  id: number;
  username: string;
  display_name: string;
  is_admin: boolean;
  aside_profile: string | null;
  has_aside_profile?: boolean;
  notify_email?: string;
  disabled: boolean;
  created_at: string;
  updated_at: string;
};

/** 아이디 규칙(서버와 같게): 영어 소문자·숫자·밑줄 3~30자. */
export const USERNAME_PATTERN = /^[a-z0-9_]{3,30}$/;
/** 화면에서 먼저 막는 비밀번호 최소 길이. */
export const PASSWORD_MIN = 1; // 길이 제한 없음(빈 값만 막음)

export const userApi = {
  /** 관리자만. 아니면 403. */
  list: () => request<AdminUser[]>("/users", { cache: "no-store" }),
  create: (body: { username: string; display_name: string; password: string; aside_profile?: string | null }) =>
    request<AdminUser>("/users", json("POST", body)),
  /** password를 넣으면 비밀번호 재설정. aside_profile은 ""면 연결 해제(빼면 그대로). */
  update: (
    id: number,
    changes: { display_name?: string; password?: string; aside_profile?: string; disabled?: boolean; notify_email?: string },
  ) => request<AdminUser>(`/users/${id}`, json("PATCH", changes)),
};

export const meApi = {
  /** 내 이름 바꾸기, 또는 비밀번호 바꾸기(현재 비밀번호 확인). */
  update: (changes: { display_name?: string; current_password?: string; new_password?: string; notify_email?: string }) =>
    request<SessionUser>("/me", json("PATCH", changes)),
};

// ---------------------------------------------------------------- 로그인 상태(docs/tasks/login-state.md, 메인 담당)

export type LoginState = "ok" | "lost" | "unknown";
export type ServiceLoginView = {
  service: "musinsa" | "coupang" | "codex";
  label: string;
  global: boolean;
  href: string;
  state: LoginState;
  detail: string;
  pauses: string;
  how: string;
  checked_at: string | null;
  changed_at: string | null;
};

export const loginsApi = {
  list: () => request<{ items: ServiceLoginView[]; lost: string[] }>("/logins", { cache: "no-store" }),
};

// ---------------------------------------------------------------- 앱 화면에서 Codex 다시 로그인(기기 코드, 블로그 담당, 관리자만)

export type CodexLoginStatus = "idle" | "starting" | "waiting" | "done" | "failed" | "cancelled" | "expired";
export type CodexLoginView = {
  status: CodexLoginStatus;
  /** 기다리는 중(waiting)일 때만 들어 있다. */
  url: string;
  code: string;
  expires_at: string | null;
  message: string;
};

export const codexLoginApi = {
  get: () => request<CodexLoginView>("/codex/login", { cache: "no-store" }),
  start: () => request<CodexLoginView>("/codex/login", json("POST", { action: "start" })),
  cancel: () => request<CodexLoginView>("/codex/login", json("POST", { action: "cancel" })),
};

// ---------------------------------------------------------------- 홈 한눈에 보기(docs/tasks/home.md, 메인 담당)

export type HomeStat = { key: string; label: string; value: number | null; href: string | null; note?: string | null };
export type HomeTodo = {
  key: string;
  title: string;
  detail: string;
  href: string;
  action: string;
  due_days: number | null;
  priority: number;
};
export type HomeSummary = { stats: HomeStat[]; todos: HomeTodo[]; updated_at: string | null };
export type HomeArea = "trials" | "blog" | "cards";

export const homeApi = {
  /** 기능별 요약. 아직 그 기능이 요약을 안 만든 서버면 null(카드에 숫자 없이 버튼만 보임). */
  summary: (area: HomeArea) =>
    request<HomeSummary>(`/home/${area}`).catch((e) => {
      if (isNotFound(e)) return null;
      throw e;
    }),
};

// ───────── 상품 후기(docs/tasks/product-reviews.md, 후기 담당) ─────────

export type ReviewStatus =
  | "todo"
  | "draft"
  | "polishing"
  | "polished"
  | "approved"
  | "posting"
  | "posted"
  | "failed"
  | "needs_review";

export const REVIEW_STATUS_LABEL: Record<ReviewStatus, string> = {
  todo: "작성할 상품",
  draft: "작성 중",
  polishing: "첨삭 중",
  polished: "확인 대기",
  approved: "등록 대기",
  posting: "등록 중",
  posted: "등록 완료",
  failed: "실패",
  needs_review: "확인 필요",
};

/** 목록 배지 색: 공용 .badge.<상태> 중 가까운 것을 쓴다. */
export const REVIEW_BADGE: Record<ReviewStatus, string> = {
  todo: "draft",
  draft: "draft",
  polishing: "generating",
  polished: "approved",
  approved: "queued",
  posting: "generating",
  posted: "published",
  failed: "failed",
  needs_review: "failed",
};

export type ReviewPlatform = "coupang" | "musinsa";
export const REVIEW_PLATFORM_LABEL: Record<ReviewPlatform, string> = { coupang: "쿠팡", musinsa: "무신사" };

/** answers: 쇼핑몰 문항 답·빠른 체크. seller는 쿠팡 판매자 만족도(없으면 등록 때 건드리지 않음). */
export type ReviewAnswers = {
  seller?: "up" | "down";
  usage_period?: string;
  checks?: string[];
  size_fit?: string;
  recommend_for?: string;
  deadline?: string; // 쇼핑몰 화면의 리뷰 작성 기한('YYYY-MM-DD' 또는 화면 문구). 가져오기가 채운다
  /** 무신사 체험단 후기: 작성 화면의 만족도 질문(필수, 5단계)과 고른 칸. docs/tasks/musinsa-trial-review.md */
  survey?: ReviewSurveyItem[];
  /** 무신사 체험단 필수 미션 '나만의 팁'(사용자가 적은 것만 본문에 들어감) */
  tip?: string;
};

/** 무신사 만족도 한 줄. step: 1 = 왼쪽 끝(left) ~ 5 = 오른쪽 끝(right), 무신사 화면의 동그라미 순서 그대로. 안 골랐으면 없음 */
export type ReviewSurveyItem = { key: string; question: string; left: string; right: string; step?: number };

export type ReviewPhoto = {
  id: number;
  position: number;
  url: string;
  width: number;
  height: number;
  blur_faces: boolean;
  original_name: string;
};

export type Review = {
  id: number;
  platform: ReviewPlatform;
  kind: "purchase" | "trial";
  trial_id: number | null;
  product_url: string;
  product_name: string;
  option_text: string;
  purchased_at: string | null;
  rating: number | null;
  answers: ReviewAnswers;
  draft: string;
  polished: string;
  final_text: string;
  title: string;
  status: ReviewStatus;
  error: string;
  source_key: string | null;
  review_url: string;
  image_url: string;
  delivered_at: string | null;
  /** 쿠팡 '리뷰 쓸 수 있는 상품' 목록에서 사라진 때(가져오기가 끝까지 읽었을 때만 채움). 다시 보이면 null */
  missing_since?: string | null;
  post_detail: string;
  posted_at: string | null;
  created_at: string;
  updated_at: string;
  photos: ReviewPhoto[];
  /** 첨삭 말투 샘플(상세·첨삭 요청 응답에만): 다른 구매자 리뷰 → 블로그 문체 샘플 → 없음 */
  style_ref?: {
    source: "peers" | "blog" | "none";
    count: number;
    peer_count?: number;
    topics?: string[];
    peer_read_at?: string | null; // 상품 페이지(상품 정보·다른 구매자 리뷰)를 마지막으로 읽은 때(없으면 아직 안 읽음)
    product_info?: string; // 상품 페이지에서 읽은 판매자 설명 요약(없으면 빈 값)
  } | null;
  /** 연결된 체험단(없거나 예전 서버면 null/undefined). review_due: 무신사가 보여 준 후기 마감, 없으면 받은 날 + 10일 */
  trial?: ReviewTrialInfo | null;
};

export type ReviewTrialInfo = {
  id: number;
  title: string;
  status: TrialStatus;
  source: string;
  review_due: string | null;
  review_days_left: number | null;
};

export type ReviewChanges = Partial<
  Pick<Review, "platform" | "kind" | "product_url" | "product_name" | "option_text" | "answers" | "draft" | "final_text" | "title">
> & { purchased_at?: string; rating?: number; clear_rating?: boolean };

export type ReviewSettings = {
  height_cm: number | null;
  weight_kg: number | null;
  usual_size: string;
  /** 쿠팡 리뷰 상품 하루 한 번 자동 가져오기(없으면 예전 서버: 보내지 않는다) */
  auto_sync?: boolean;
  /** 자동 가져오기 시각(한국 시간, 서버가 정함. 화면 안내용) */
  daily_sync_hour?: number;
};

/** 쿠팡 '리뷰 쓸 상품' 가져오기 작업(서버·연결기는 체험단 담당). */
export type ReviewSyncStatus = "queued" | "running" | "done" | "failed" | "cancelled";
export type ReviewSync = {
  id: number;
  platform: ReviewPlatform;
  status: ReviewSyncStatus;
  message: string;
  found: number;
  added: number;
  /** manual(버튼) / daily(하루 한 번 자동) / login_check([다시 로그인했어요] 확인 작업) */
  trigger?: "manual" | "daily" | "login_check";
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
};
export type ReviewSyncState = {
  sync: ReviewSync | null;
  connected?: boolean;
  has_aside_profile?: boolean;
  auto_sync?: boolean;
  daily_sync_hour?: number;
  /** 다음 자동 가져오기 시각(자동을 하지 않는 계정이면 null). 지났으면 PC 연결기가 켜지는 대로 */
  next_daily_at?: string | null;
  /** 쿠팡 로그인 상태(service_logins). lost면 자동 가져오기·등록이 멈춰 있다 */
  coupang_login?: LoginState;
};
export const isSyncActive = (sync: ReviewSync | null | undefined) =>
  !!sync && (sync.status === "queued" || sync.status === "running");

export const REVIEW_TITLE_MAX = 30;
export const REVIEW_TEXT_MIN = 700; // 첨삭 본문 최소 글자 수(공백 포함, 무상 제공 문구 제외)
const REVIEW_TRIAL_NOTICE = "본 후기는 업체로부터 제품을 무상으로 제공받아 솔직하게 작성했습니다.";
export const reviewBodyLength = (text: string) => text.replace(REVIEW_TRIAL_NOTICE, "").trim().length; // 쿠팡 '한줄 요약' 칸 최대 글자 수
export const REVIEW_MAX_PHOTOS = 10;

/** 무신사 체험단 후기(docs/tasks/musinsa-trial-review.md): '어떤 점이 좋았나요?' 칸 200~500자(무상 제공 문구 포함), 한줄 요약 없음 */
export const MUSINSA_TRIAL_TEXT_MIN = 200;
export const MUSINSA_TRIAL_TEXT_MAX = 500;
export const MUSINSA_TRIAL_NOTICE = "체험단으로 제품을 제공받아 작성했어요.";
/** 무신사 체험단 응모 내역 당첨 탭(후기 작성 버튼이 있는 곳). 휴대폰은 앱 주소로 연다(체험단 카드와 같은 방식) */
export const MUSINSA_TRIAL_HISTORY_URL = "https://www.musinsa.com/preuser/history?tab=win";
export const MUSINSA_TRIAL_HISTORY_APP_URL = `musinsaad://web?link=${encodeURIComponent(MUSINSA_TRIAL_HISTORY_URL)}`;
/** 만족도 기본 질문(의류). 서버 MUSINSA_SURVEY_DEFAULT와 같다 */
export const MUSINSA_SURVEY_DEFAULT: ReviewSurveyItem[] = [
  { key: "fit", question: "착용감은 어땠나요?", left: "매우 편함", right: "매우 불편" },
  { key: "quality", question: "상품의 품질이나 마감 상태는 어떤가요?", left: "매우 좋음", right: "매우 나쁨" },
];
export const isMusinsaTrial = (review: Pick<Review, "platform" | "kind">) =>
  review.platform === "musinsa" && review.kind === "trial";
export const REVIEW_MIN_DRAFT = 10;
export const REVIEW_EDITABLE: ReviewStatus[] = ["todo", "draft", "polished", "failed", "needs_review"];
export const REVIEW_POLISHABLE: ReviewStatus[] = ["todo", "draft", "polished", "failed"];
/** 예전 가져오기가 '쿠팡 목록에서 사라짐'으로 실패 처리한 후기(서버 review_agent.VANISHED 문구). */
export const REVIEW_VANISHED = "쿠팡 리뷰 작성 목록에서 사라졌어요(작성 기간이 지났거나 이미 작성됨)";
/** 서버가 사라짐(missing_since)을 표시하는 등록 전 상태(review_agent.MISSING_STATUSES) */
const REVIEW_MISSING_STATUSES: ReviewStatus[] = ["todo", "draft", "polishing", "polished"];
export const REVIEW_MISSING_NOTE = "쿠팡 '리뷰 쓸 수 있는 상품'에서 사라졌어요. 기간이 지났거나 이미 리뷰를 썼을 수 있어요.";
/** 기간 지남: 쿠팡 목록에서 사라진 등록 전 후기(다시 나타나면 서버가 표시를 지운다). */
export const isReviewVanished = (review: Pick<Review, "status" | "error" | "missing_since">) =>
  (!!review.missing_since && REVIEW_MISSING_STATUSES.includes(review.status)) ||
  (review.status === "failed" && review.error.trim() === REVIEW_VANISHED);

/** 작성 기한 표시. 날짜면 D-3·D-day·기간 지남(7일 이내·지남은 urgent), 날짜가 아니면 화면 문구 그대로. */
export function reviewDeadline(deadline: string | undefined, today: Date = new Date()): { text: string; urgent: boolean } | null {
  const value = (deadline ?? "").trim();
  if (!value) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return { text: value, urgent: false };
  const due = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const start = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const days = Math.round((due.getTime() - start.getTime()) / 86400000);
  if (days < 0) return { text: "기간 지남", urgent: true };
  if (days === 0) return { text: "D-day", urgent: true };
  return { text: `D-${days}`, urgent: days <= 7 };
}

export const isReviewWorking = (status: ReviewStatus) => status === "polishing" || status === "posting";

export const reviewApi = {
  list: (statuses?: ReviewStatus[]) =>
    request<Review[]>(`/reviews${statuses?.length ? `?status=${statuses.join(",")}` : ""}`, { cache: "no-store" }),
  get: (id: number) => request<Review>(`/reviews/${id}`, { cache: "no-store" }),
  create: (form: FormData, onProgress?: (ratio: number) => void) => upload<Review>("/reviews", form, onProgress),
  update: (id: number, changes: ReviewChanges) => request<Review>(`/reviews/${id}`, json("PATCH", changes)),
  remove: (id: number) => request<void>(`/reviews/${id}`, { method: "DELETE" }),
  polish: (id: number) => request<Review>(`/reviews/${id}/polish`, { method: "POST" }),
  approve: (id: number, final_text: string, title: string) =>
    request<Review>(`/reviews/${id}/approve`, json("POST", { final_text, title })),
  /** 무신사처럼 앱이 올리지 못하는 쇼핑몰: 사용자가 직접 올린 뒤 등록됨으로 */
  manualPosted: (id: number, final_text: string, title: string) =>
    request<Review>(`/reviews/${id}/manual-posted`, json("POST", { final_text, title })),
  /** 체험단 카드의 [무신사 후기 쓰기]: 그 체험단에 연결된 무신사 후기를 열거나(created false) 새로 만든다(true) */
  fromTrial: (trialId: number) =>
    request<{ review: Review; created: boolean }>(`/reviews/from-trial/${trialId}`, { method: "POST" }),
  cancel: (id: number) => request<Review>(`/reviews/${id}/cancel`, { method: "POST" }),
  resolve: (id: number, posted: boolean) => request<Review>(`/reviews/${id}/resolve`, json("POST", { posted })),
  addPhotos: (id: number, form: FormData, onProgress?: (ratio: number) => void) =>
    upload<Review>(`/reviews/${id}/photos`, form, onProgress),
  removePhoto: (id: number, photoId: number) => request<Review>(`/reviews/${id}/photos/${photoId}`, { method: "DELETE" }),
  reorderPhotos: (id: number, photoIds: number[]) =>
    request<Review>(`/reviews/${id}/photos/order`, json("PUT", { photo_ids: photoIds })),
  setPhotoBlur: (id: number, photoId: number, blur_faces: boolean) =>
    request<Review>(`/reviews/${id}/photos/${photoId}`, json("PATCH", { blur_faces })),
  settings: () => request<ReviewSettings>("/reviews/settings", { cache: "no-store" }),
  saveSettings: (settings: ReviewSettings) => request<ReviewSettings>("/reviews/settings", json("PUT", settings)),
  /** 쿠팡에서 가져오기. 서버에 아직 기능이 없으면 null. */
  currentSync: () =>
    request<ReviewSyncState>("/reviews/syncs/current", { cache: "no-store" }).catch((e) => {
      if (isNotFound(e)) return null;
      throw e;
    }),
  startSync: (platform: ReviewPlatform = "coupang") => request<ReviewSync>("/reviews/syncs", json("POST", { platform })),
  /** [다시 로그인했어요]: 리뷰관리 화면이 로그인 상태로 열리는지 읽기만 하는 짧은 확인 작업 */
  loginCheck: () => request<{ sync: ReviewSync }>("/reviews/syncs/login-check", json("POST")),
  /** [다른 구매자 리뷰 다시 읽기]: 이 후기를 안 읽음으로 돌리고 쿠팡 가져오기를 시작한다. */
  refreshPeers: (id: number) =>
    request<{ review: Review; started: boolean; message: string }>(`/reviews/${id}/peers/refresh`, { method: "POST" }),
  cancelSync: (id: number) => request<ReviewSync>(`/reviews/syncs/${id}/cancel`, { method: "POST" }),
};
