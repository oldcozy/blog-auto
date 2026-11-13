export type Photo = {
  id: number;
  position: number;
  caption: string;
  note: string; // 올릴 때 적은 사진별 한 줄 메모
  width: number;
  height: number;
  url: string;
};

export type PostStatus = "queued" | "generating" | "draft" | "failed" | "approved" | "published";

/** naver: 네이버 감성(가운데 짧은 줄, 이모지, 강조 문장) · plain: 담백하게 · review: 맛집 리뷰형 */
export type DecorStyle = "naver" | "plain" | "review" | `ref:${number}` | "ref:auto";

/** 참고 블로그 글의 구성 뼈대(문장은 저장하지 않음). 컨셉 "ref:<id>"로 고른다. */
export type Reference = {
  id: number;
  url: string;
  title: string;
  skeleton: string;
  created_at: string;
};

export type Post = {
  id: number;
  status: PostStatus;
  place: string;
  impression: string;
  highlights: string;
  direction: string;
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

export type Memo = Pick<Post, "place" | "impression" | "highlights" | "direction"> & Decor;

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
  published: "발행 완료",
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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, init);
  } catch {
    throw new Error("서버에 연결할 수 없습니다.");
  }
  if (!res.ok) {
    if (res.status === 401 && path !== "/login" && typeof window !== "undefined") {
      window.location.replace(loginDestination());
    }
    let detail = `요청 실패 (${res.status})`;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") detail = data.detail;
    } catch {
      // 본문이 JSON이 아니면 기본 메시지를 쓴다
    }
    throw new Error(detail);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: body === undefined ? undefined : { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const api = {
  createCover: (id: number, body: { photo_ids: number[]; title: string; subtitle: string }) =>
    request<{ url: string }>(`/posts/${id}/cover`, json("POST", body)),
  session: () => request<{ authenticated: boolean; locked: boolean }>("/session", { cache: "no-store" }),
  login: (password: string) => request<void>("/login", json("POST", { password })),
  logout: () => request<void>("/logout", json("POST")),
  listPosts: () => request<Post[]>("/posts"),
  getPost: (id: number) => request<Post>(`/posts/${id}`),
  createPost: (form: FormData) => request<Post>("/posts", { method: "POST", body: form }),
  updatePost: (id: number, changes: { title?: string; body?: string; tags?: string[] }) =>
    request<Post>(`/posts/${id}`, json("PATCH", changes)),
  regenerate: (id: number, memo?: Partial<Memo>) =>
    request<Post>(`/posts/${id}/regenerate`, json("POST", memo ?? {})),
  revise: (id: number, instruction: string, target = "") =>
    request<Post>(`/posts/${id}/revise`, json("POST", { instruction, target })),
  undo: (id: number) => request<Post>(`/posts/${id}/undo`, json("POST")),
  approve: (id: number) => request<Post>(`/posts/${id}/approve`, json("POST")),
  unapprove: (id: number) => request<Post>(`/posts/${id}/unapprove`, json("POST")),
  markPublished: (id: number) => request<Post>(`/posts/${id}/published`, json("POST")),
  deletePost: (id: number) => request<void>(`/posts/${id}`, json("DELETE")),
  listReferences: () => request<Reference[]>("/references"),
  createReference: (url: string) => request<Reference>("/references", json("POST", { url })),
  deleteReference: (id: number) => request<void>(`/references/${id}`, json("DELETE")),
  listStyleSamples: () => request<StyleSample[]>("/style-samples"),
  createStyleSample: (sample: { title: string; body: string }) =>
    request<StyleSample>("/style-samples", json("POST", sample)),
  deleteStyleSample: (id: number) => request<void>(`/style-samples/${id}`, json("DELETE")),
};
