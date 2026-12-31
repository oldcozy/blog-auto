// 유튜브·인스타 연결과 숏폼 올리기(docs/tasks/shortform-upload.md, #226 · instagram-upload.md, #262·#266).
import { json, request } from "./core";

export type YoutubeConnection = {
  state: "none" | "connected" | "lost";
  channel_title: string;
  connected_at: string | null;
  checked_at: string | null;
  /** 지금 연결할 수 없는 까닭(비면 할 수 있다) */
  problem: string;
  app_saved: boolean;
  can_edit_app: boolean;
  client_id: string;
  /** 구글에 적을 돌아올 주소(관리자에게만) */
  redirect_uri: string;
  /** 구글에서 돌아오는 앱 주소. 지금 연 주소와 다르면 그 주소로 열어야 연결된다 */
  public_origin: string;
};

/** 인스타 연결(docs/tasks/instagram-upload.md, #262). channel_title은 @이름, client_id는 메타 앱 ID */
export type InstagramConnection = YoutubeConnection & {
  config_id: string;
  /** 연결이 끝나는 날. 메타가 알려 주지 않으면 null */
  expires_at: string | null;
};

export type UploadStatus = "draft" | "queued" | "uploading" | "processing" | "checking" | "unknown" | "done" | "failed";
export type UploadField = "title" | "description" | "hashtags";
export type UploadProblem = { field: UploadField; message: string };
export type UploadText = Record<UploadField, string> & { synthetic: boolean };
export type UploadPlatform = "youtube" | "instagram";
export type Upload = UploadText & {
  status: UploadStatus;
  version: number;
  /** 인스타에는 title이 없다 */
  limits: { title?: number; description: number; hashtags: number };
  problems: UploadProblem[];
  editable: boolean;
  /** 이 편을 지금 올릴 수 없는 까닭(승인 전, 다시 만드는 중 등) */
  blocked: string;
  connection: { state: YoutubeConnection["state"]; problem: string; channel_title: string; expires_at?: string | null };
  progress: number;
  channel_title: string;
  error: string;
  action: "" | "retry" | "reconnect";
  url: string;
  uploaded_at: string | null;
  /** 올린 곳에서 실제로 읽은 상태. 아직 못 읽었으면 빈 값. public_ai·no_*·earlier는 인스타만 */
  visibility: "" | "public" | "private" | "unlisted" | "rejected" | "missing" | "public_ai" | "no_caption" | "no_ai_label" | "no_both" | "earlier";
  verifying: boolean;
  /** 인스타: 이 계정에 앱으로 처음 올린 편 */
  first?: boolean;
};
export type UploadPreview = {
  seen: string;
  channel_title: string;
  title: string;
  description: string;
  hashtags: string[];
  synthetic: boolean;
  video_seconds: number;
};

export const youtubeApi = {
  get: () => request<YoutubeConnection>("/social/youtube"),
  saveApp: (client_id: string, client_secret: string) =>
    request<YoutubeConnection>("/social/youtube/app", json("PUT", { client_id, client_secret })),
  /** 구글 화면 주소. 받으면 그 주소로 옮겨 간다 */
  connect: () => request<{ url: string }>("/social/youtube/connect", json("POST")),
  disconnect: () => request<YoutubeConnection & { revoked: boolean }>("/social/youtube", { method: "DELETE" }),
};

export const instagramApi = {
  get: () => request<InstagramConnection>("/social/instagram"),
  saveApp: (client_id: string, client_secret: string, config_id: string) =>
    request<InstagramConnection>("/social/instagram/app", json("PUT", { client_id, client_secret, config_id })),
  /** 페이스북 화면 주소. 받으면 그 주소로 옮겨 간다 */
  connect: () => request<{ url: string }>("/social/instagram/connect", json("POST")),
  disconnect: () => request<InstagramConnection & { revoked: boolean }>("/social/instagram", { method: "DELETE" }),
};

function uploadsTo(platform: UploadPlatform) {
  const at = (id: number, action = "") => `/shortforms/${id}/uploads/${platform}${action}`;
  return {
    get: (id: number) => request<Upload>(at(id)),
    save: (id: number, version: number, text: UploadText) => request<Upload>(at(id), json("PUT", { version, ...text })),
    preview: (id: number) => request<UploadPreview>(at(id, "/preview")),
    start: (id: number, seen: string) => request<Upload>(at(id, "/start"), json("POST", { seen })),
    check: (id: number) => request<Upload>(at(id, "/check"), json("POST")),
  };
}

export const uploadApi = { youtube: uploadsTo("youtube"), instagram: uploadsTo("instagram") };

/** 줄에 섰거나 보내거나 확인하는 중: 다시 읽는다 */
export const uploadMoving = (u: Upload) => ["queued", "uploading", "processing", "checking"].includes(u.status) || u.verifying;

// 아래는 서버 app/social/uploads.py(tag_list·full_text·problems·instagram_problems)와 같은 규칙이다. 막는 것은 서버이고, 여기서는 적는 동안 바로 보여 준다.
export function tagList(raw: string): string[] {
  const seen = new Set<string>();
  return raw.split(/[\s,#]+/).flatMap((word) => {
    const key = word.toLowerCase();
    if (!word || seen.has(key)) return [];
    seen.add(key);
    return [`#${word}`];
  });
}

export const fullText = (text: UploadText) => [text.description.trim(), tagList(text.hashtags).join(" ")].filter(Boolean).join("\n\n");

export const tagCount = (text: UploadText) => (fullText(text).match(/(?:^|\s)#[^\s#]+/g) ?? []).length;

export function uploadProblems(text: UploadText, limits: Upload["limits"]): UploadProblem[] {
  const found: UploadProblem[] = [];
  const add = (field: UploadField, message: string) => found.push({ field, message });
  if (!text.title.trim()) add("title", "제목을 적어 주세요.");
  const title = text.title.trim().length - (limits.title ?? 0);
  if (title > 0) add("title", `제목을 ${title}자 줄여 주세요.`);
  if (/[<>]/.test(text.title)) add("title", "제목에는 < >를 쓸 수 없어요.");
  const body = fullText(text).length - limits.description;
  if (body > 0) add("description", `해시태그까지 더해 ${body.toLocaleString("ko-KR")}자 줄여 주세요.`);
  if (/[<>]/.test(text.description)) add("description", "설명에는 < >를 쓸 수 없어요.");
  const tags = tagCount(text) - limits.hashtags;
  if (tags > 0)
    add("hashtags", `해시태그를 ${tags}개 줄여 주세요. 설명에 적은 것까지 ${limits.hashtags}개를 넘으면 유튜브가 모두 무시해요.`);
  if (/[<>]/.test(text.hashtags)) add("hashtags", "해시태그에는 < >를 쓸 수 없어요.");
  return found;
}

export const instagramTagCount = (text: UploadText) => (fullText(text).match(/#[^\s#]/g) ?? []).length;

const MENTIONS_MAX = 20;

export function instagramProblems(text: UploadText, limits: Upload["limits"]): UploadProblem[] {
  const found: UploadProblem[] = [];
  const whole = fullText(text);
  const body = whole.length - limits.description;
  if (body > 0) found.push({ field: "description", message: `해시태그까지 더해 ${body.toLocaleString("ko-KR")}자 줄여 주세요.` });
  const names = (whole.match(/@[A-Za-z0-9_.]/g) ?? []).length - MENTIONS_MAX;
  if (names > 0)
    found.push({ field: "description", message: `@로 부르는 이름을 ${names}개 줄여 주세요. ${MENTIONS_MAX}개까지 쓸 수 있어요.` });
  const tags = instagramTagCount(text) - limits.hashtags;
  if (tags > 0)
    found.push({ field: "hashtags", message: `해시태그를 ${tags}개 줄여 주세요. 설명에 적은 것까지 ${limits.hashtags}개까지 쓸 수 있어요.` });
  return found;
}

export const whenLabel = (iso: string) =>
  new Date(iso).toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

export const dayLabel = (iso: string) => new Date(iso).toLocaleDateString("ko-KR", { month: "long", day: "numeric" });
