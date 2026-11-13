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

export type Post = {
  id: number;
  status: PostStatus;
  place: string;
  impression: string;
  highlights: string;
  direction: string;
  title: string;
  body: string;
  tags: string[];
  error: string;
  created_at: string;
  updated_at: string;
  photos: Photo[];
};

export type Memo = Pick<Post, "place" | "impression" | "highlights" | "direction">;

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
  approve: (id: number) => request<Post>(`/posts/${id}/approve`, json("POST")),
  unapprove: (id: number) => request<Post>(`/posts/${id}/unapprove`, json("POST")),
  markPublished: (id: number) => request<Post>(`/posts/${id}/published`, json("POST")),
  deletePost: (id: number) => request<void>(`/posts/${id}`, json("DELETE")),
  listStyleSamples: () => request<StyleSample[]>("/style-samples"),
  createStyleSample: (sample: { title: string; body: string }) =>
    request<StyleSample>("/style-samples", json("POST", sample)),
  deleteStyleSample: (id: number) => request<void>(`/style-samples/${id}`, json("DELETE")),
};
