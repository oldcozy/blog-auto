import type { Clip } from "@/lib/api";
import { MUSE_STATUS_LABEL, museTime } from "@/lib/api/muse";

/**
 * 영상 진행 상태(써봄·뮤즈 같은 자리·같은 말투, 뮤즈 3단계): 대기 · 만드는 중 · 완료 · 실패/취소.
 * 써봄은 영상 만들기 상태, 뮤즈는 이 클립으로 맡긴 가장 최근 요청. 아직 만들기 전이면 null.
 */
export type Progress = { maker: "써봄" | "뮤즈"; label: string; detail: string; badge: string };

export function sseobomProgress(clip: Clip): Progress | null {
  const base = { maker: "써봄" as const };
  if (clip.status === "render_queued") return { ...base, label: "대기", detail: "차례를 기다리고 있어요. 앞의 작업이 끝나면 바로 시작해요.", badge: "queued" };
  if (clip.status === "rendering") return { ...base, label: "만드는 중", detail: "1~2분쯤 걸려요. 다른 화면에 가도 계속 만들어요.", badge: "generating" };
  if (clip.status === "failed" && clip.video_url === "") return { ...base, label: "실패", detail: "", badge: "failed" };
  if (clip.video_url) return { ...base, label: "완료", detail: clip.rendered_at ? `만든 시각 ${museTime(clip.rendered_at)}` : "", badge: "approved" };
  return null;
}

export function museProgress(clip: Clip): Progress | null {
  const request = clip.muse;
  if (!request) return null;
  const base = { maker: "뮤즈" as const, label: MUSE_STATUS_LABEL[request.status] };
  if (request.status === "waiting")
    return { ...base, detail: `맡긴 시각 ${museTime(request.updated_at ?? request.created_at)} · 뮤즈가 아직 안 가져갔어요`, badge: "queued" };
  if (request.status === "taken") return { ...base, detail: `뮤즈가 가져간 시각 ${museTime(request.taken_at)}`, badge: "generating" };
  if (request.status === "done") return { ...base, detail: `받은 시각 ${museTime(request.updated_at)}`, badge: "approved" };
  return { ...base, detail: "맡긴 요청을 취소했어요", badge: "failed" };
}

/** 클립의 만들 곳에 맞는 진행 상태. */
export function clipProgress(clip: Clip): Progress | null {
  return clip.maker === "muse" ? museProgress(clip) : sseobomProgress(clip);
}
