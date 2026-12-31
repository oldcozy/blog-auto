// 블로그 글: 타입과 api(블로그 담당).
import { LONG_REQUEST_MS, json, request, scopeQuery, upload } from "./core";
import type { AppStatus, Scope, WorkerStatus } from "./core";
import type { Session } from "./account";
import type { MemoText, Payment } from "../memo";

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
 * ref:<id> 참고 글 하나 · ref:<id>,<id>,... 참고 글 여러 개(2~5개) 중 글마다 하나 · plain: 담백하게(참고 글을 안 고르면, 기본)
 * 예전 글에만 남은 값(새로 고를 수 없음, 2026-12-14): naver 네이버 감성 · review 맛집 리뷰형 · ref:auto 참고 글 돌아가며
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

export type Post = {
  id: number;
  status: PostStatus;
  place: string;
  impression: string;
  highlights: string;
  direction: string;
  extra_request: string; // 기타 요청(선택). AI에게 함께 전하는 자유 요청
  visit: string;
  downside: string;
  parking: string;
  payment: Payment;
  trial_linked?: boolean; // 체험단과 연결된 글(결제는 늘 협찬)
  decor_style: DecorStyle;
  // 가게 정보(선택). 본문의 [가게정보] 자리에 정보 상자로 들어간다
  store_name: string;
  store_address: string;
  store_phone: string;
  store_hours: string;
  store_transit: string;
  store_parking: string;
  title: string;
  body: string;
  tags: string[];
  // 처리 중인 수정 요청(없으면 빈 문자열). target이 비어 있으면 글 전체
  revision_instruction: string;
  revision_target: string;
  blog_url: string; // 네이버 블로그 글 주소(없으면 ""). 클립 설명란에 들어간다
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

/**
 * 글 목록 한 줄(GET /api/posts, 백엔드 PostListOut). 본문 전체 대신 body_preview(앞부분 원문, 블록 경계에서 자름)를 준다.
 * 목록 화면은 이것을 bodyForPaste로 다듬어 앞 140자를 보인다.
 */
export type PostListItem = Pick<
  Post,
  | "id"
  | "status"
  | "place"
  | "decor_style"
  | "store_name"
  | "store_address"
  | "store_phone"
  | "store_hours"
  | "store_transit"
  | "store_parking"
  | "title"
  | "tags"
  | "revision_instruction"
  | "error"
  | "created_at"
  | "updated_at"
  | "photos"
  | "owner"
  | "can_edit"
> & { body_preview: string };

export type Decor = Pick<
  Post,
  | "decor_style"
  | "store_name"
  | "store_address"
  | "store_phone"
  | "store_hours"
  | "store_transit"
  | "store_parking"
>;

export const EMPTY_DECOR: Decor = {
  decor_style: "plain",
  store_name: "",
  store_address: "",
  store_phone: "",
  store_hours: "",
  store_transit: "",
  store_parking: "",
};

/** 글에서 꾸미기 관련 값만 뽑는다. */
export const pickDecor = (post: Post): Decor =>
  Object.fromEntries(Object.keys(EMPTY_DECOR).map((key) => [key, post[key as keyof Decor]])) as Decor;

/** 가게 정보 칸(Decor에서 컨셉을 뺀 것). 글 화면에서 초안이 나온 뒤 따로 저장한다(api.setStore). */
export type StoreFields = Omit<Decor, "decor_style">;

export const STORE_KEYS = [
  "store_name",
  "store_address",
  "store_transit",
  "store_hours",
  "store_phone",
  "store_parking",
] as const satisfies readonly (keyof StoreFields)[];

/** 가게 찾기(네이버 공식 지역검색) 후보 한 곳. */
export type StorePlace = { name: string; category: string; address: string; phone: string; link: string };

/** 플레이스에서 복사한 글자를 규칙으로 나눈 결과(없는 값은 빈 값). */
export type StorePasteParsed = { hours: string; parking: string; transit: string; menus: { name: string; price: string }[] };

/** AI 웹 검색으로 찾은 칸 하나(출처 없는 값은 서버가 버려 found=false). */
export type StoreFoundField = { found: boolean; value: string; source: string; date: string };
export type StoreFoundMenu = { name: string; price: string; source: string; date: string };
/** 가게 정보 AI 찾기(워커 대기열): queued → running → done | failed. result는 done일 때만 값이 있다. */
export type StoreFind = {
  id: number;
  post_id: number | null;
  status: "queued" | "running" | "done" | "failed";
  name: string;
  address: string;
  result: { name?: StoreFoundField; address?: StoreFoundField; phone?: StoreFoundField; map?: StoreFoundField; hours?: StoreFoundField; parking?: StoreFoundField; transit?: StoreFoundField; menus?: StoreFoundMenu[] };
  error: string;
};

/** 글에서 가게 정보 칸만 뽑는다. */
export const pickStore = (post: Pick<Post, keyof StoreFields>): StoreFields =>
  Object.fromEntries(STORE_KEYS.map((key) => [key, post[key]])) as StoreFields;

/** 다시 쓰기에 보내는 메모: 글자 칸(lib/memo.ts) + 꾸미기. */
export type Memo = MemoText & Decor;

export type StyleSample = {
  id: number;
  title: string;
  body: string;
  created_at: string;
};

/** 올린 글 하나가 말투 샘플에 들어 있는지. blocked는 넣을 수 없는 까닭(너무 짧음, 5편 참). */
export type PostStyleSample = { sample_id: number | null; blocked: "" | "short" | "full" };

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
  ) => request<CoverResult>(`/posts/${id}/cover`, json("POST", body), LONG_REQUEST_MS),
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
  listPosts: (scope?: Scope) => request<PostListItem[]>(`/posts${scopeQuery(scope)}`),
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
  undo: (id: number, base?: string) => request<Post>(`/posts/${id}/undo`, json("POST", { base_updated_at: base })),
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
  /** 가게 정보만 저장(AI를 다시 돌리지 않음). 초안·승인·올림 상태에서. base가 다르면 409. */
  setStore: (id: number, store: Partial<StoreFields>, base?: string) =>
    request<Post>(`/posts/${id}/store`, json("PUT", { ...store, base_updated_at: base })),
  /** 화면이 [가게 찾기](네이버 API) 칸을 보일지(키 값은 오지 않고 있음/없음만). */
  storeLookupOptions: () => request<{ naver_enabled: boolean }>("/store-lookup/options"),
  /** 가게 찾기: 네이버 공식 지역검색 후보 최대 5곳. 키가 없으면 503. */
  searchStores: (q: string) => request<StorePlace[]>(`/store-lookup?q=${encodeURIComponent(q)}`),
  /** 영업시간·주차·교통·메뉴·가격을 AI가 웹 검색으로 찾게 맡긴다(수십 초~분, 워커). postId는 글 화면에서만. */
  startStoreFind: (name: string, address: string, postId?: number) =>
    request<StoreFind>("/store-lookup/find", json("POST", { name, address, post_id: postId ?? null })),
  getStoreFind: (id: number) => request<StoreFind>(`/store-lookup/find/${id}`),
  /** 찾은 메뉴 중 체크한 것(번호)을 남긴다. 다음 초안 때 참고 메뉴로 AI에 넘어간다(메모에는 붙지 않음). */
  pickStoreMenus: (id: number, menus: number[]) => request<StoreFind>(`/store-lookup/find/${id}/picked`, json("PUT", { menus })),
  /** 이 글에 묶인 가장 최근 가게 찾기 결과(초안 때 자동으로 찾은 것 포함). 없으면 null. */
  getPostStoreLookup: (id: number) => request<StoreFind | null>(`/posts/${id}/store-lookup`, { cache: "no-store" }),
  /** 새 글 꾸미기 기본값: 내가 지난번에 고른 꾸미기(처음이면 plain). */
  getDecorDefault: () => request<{ decor_style: DecorStyle }>("/decor-default", { cache: "no-store" }),
  /** 붙여 넣은 플레이스 글자를 규칙으로 나눈다(AI 호출 없음). */
  parseStorePaste: (text: string) => request<StorePasteParsed>("/store-lookup/parse", json("POST", { text })),
  setBlogUrl: (id: number, blogUrl: string) => request<Post>(`/posts/${id}/blog-url`, json("PUT", { blog_url: blogUrl })),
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
  getPostStyleSample: (postId: number) => request<PostStyleSample>(`/style-samples/post/${postId}`, { cache: "no-store" }),
  addPostStyleSample: (postId: number) => request<PostStyleSample>(`/style-samples/post/${postId}`, json("POST")),
};
